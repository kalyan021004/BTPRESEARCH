"""
Stage "evaluate": statistics on the subject-level parameters.   (Run after src.extract.)

    python -m src.evaluate                 # reads results/parameters_subject.csv etc.
    python -m src.evaluate --tag fake

The SUBJECT is the unit of analysis (12 healthy vs 10 stroke). Never treat movements, windows or
targets as independent samples.

Writes (results/ or results/ablations/<tag>/):
    group_comparison.csv             primary table: one row per parameter
    group_comparison_exploratory.csv exploratory parameters (centred VAF), not in FDR family
    sensitivity_p6.csv               stage 5 P6 check (all-targets cells only; not in FDR family)
    robustness.csv                   (--robustness) significant list per ablation / sensitivity run
    group_comparison_per_muscle.csv  secondary: one row per parameter x muscle/pair       
    reliability.csv                  split-half ICC per parameter and group               
    correlation.csv                  Spearman matrix between primary parameters           
    composite.json, composite_scores.csv, composite_selection.csv                         
    summary.json                     the key numbers the report quotes                    
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu, norm, spearmanr

from src.utils import load_config, results_dir, save_csv, save_json, set_seed


# ---------------------------------------------------------------------------- statistics helpers
def cliffs_delta(h: np.ndarray, s: np.ndarray) -> float:
    """delta = P(stroke > healthy) - P(stroke < healthy), over all pairs. Range -1..1."""
    h, s = _finite(h), _finite(s)
    if not len(h) or not len(s):
        return np.nan
    return float(np.sign(s[:, None] - h[None, :]).mean())


def auc_stroke_higher(h: np.ndarray, s: np.ndarray) -> float:
    """AUC = P(stroke > healthy) + 0.5 * P(tie)  ( = (delta + 1) / 2 ).
    0.5 = no separation. Values < 0.5 mean stroke is LOWER; also report max(AUC, 1 - AUC) as
    'separation' so parameters that go down in stroke are ranked fairly."""
    d = cliffs_delta(h, s)
    return (d + 1) / 2


def hedges_g(h: np.ndarray, s: np.ndarray) -> float:
    """(mean_s - mean_h) / pooled SD * (1 - 3 / (4 (n_h + n_s) - 9))."""
    h, s = _finite(h), _finite(s)
    nh, ns = len(h), len(s)
    if nh < 2 or ns < 2:
        return np.nan
    sp = np.sqrt(((nh - 1) * h.var(ddof=1) + (ns - 1) * s.var(ddof=1)) / (nh + ns - 2))
    return float((s.mean() - h.mean()) / sp * (1 - 3 / (4 * (nh + ns) - 9))) if sp > 0 else np.nan


def bootstrap_ci(h, s, stat, rng, n_boot, level) -> tuple[float, float]:
    """resample subjects WITH replacement WITHIN each group; 2.5 / 97.5 percentiles of stat."""
    h, s = _finite(h), _finite(s)
    if not len(h) or not len(s):
        return np.nan, np.nan
    vals = np.array([stat(rng.choice(h, len(h)), rng.choice(s, len(s))) for _ in range(n_boot)])
    tail = 100 * (1 - level) / 2
    return tuple(float(v) for v in np.nanpercentile(vals, [tail, 100 - tail]))


def bh_fdr(p: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg q-values (keep NaN where p is NaN)."""
    p = np.asarray(p, dtype=float)
    q = np.full_like(p, np.nan)
    ok = np.flatnonzero(np.isfinite(p))
    if not len(ok):
        return q
    order = ok[np.argsort(p[ok])]
    m = len(ok)
    adj = p[order] * m / np.arange(1, m + 1)
    q[order] = np.minimum(np.minimum.accumulate(adj[::-1])[::-1], 1.0)
    return q


def icc_3_1(Y: np.ndarray) -> float:
    """ICC(3,1) two-way mixed, consistency, single measure. Y: subjects x 2 halves.
    ICC = (MS_rows - MS_error) / (MS_rows + (k - 1) MS_error)."""
    Y = np.asarray(Y, dtype=float)
    Y = Y[np.isfinite(Y).all(axis=1)]
    n, k = Y.shape
    if n < 3:
        return np.nan
    grand = Y.mean()
    ss_rows = k * np.sum((Y.mean(axis=1) - grand) ** 2)
    ss_cols = n * np.sum((Y.mean(axis=0) - grand) ** 2)
    ss_err = np.sum((Y - grand) ** 2) - ss_rows - ss_cols
    ms_rows, ms_err = ss_rows / (n - 1), ss_err / ((n - 1) * (k - 1))
    den = ms_rows + (k - 1) * ms_err
    return float((ms_rows - ms_err) / den) if den > 0 else np.nan


# ---------------------------------------------------------------------------- analyses
def group_comparison(df: pd.DataFrame, cfg: dict, rng) -> pd.DataFrame:
    """For each primary parameter column:
    n_h, n_s, median + IQR per group, Mann-Whitney U two-sided p, Cliff's delta [95 % CI],
    Hedges g, AUC [95 % CI], separation = max(AUC, 1-AUC), BH q across the PRIMARY parameters,
    expected direction (from config), observed direction, 'as_expected' (bool; two-sided ones -> NA).
    Sort by separation, descending."""
    rows = [compare_groups(df.loc[df.group == "healthy", c].to_numpy(float),
                           df.loc[df.group == "stroke", c].to_numpy(float), cfg, rng) | {"parameter": c}
            for c in primary_columns(df)]
    out = pd.DataFrame(rows)
    out["q_bh"] = bh_fdr(out["p"].to_numpy())
    out["significant"] = out["q_bh"] < cfg["stats"]["alpha"]
    out["expected"] = [cfg["parameters"][c]["expected"] for c in out["parameter"]]
    out["observed"] = np.where(out["cliffs_delta"] > 0, "higher in stroke",
                               np.where(out["cliffs_delta"] < 0, "lower in stroke", "no difference"))
    out["as_expected"] = [pd.NA if e.startswith("two-sided") else (e == o)
                          for e, o in zip(out["expected"], out["observed"])]
    first = ["parameter", "n_h", "n_s", "p", "q_bh", "significant", "auc", "auc_ci_low", "auc_ci_high",
             "separation", "cliffs_delta", "delta_ci_low", "delta_ci_high", "hedges_g"]
    out = out[first + [c for c in out.columns if c not in first]]
    return out.sort_values("separation", ascending=False, ignore_index=True)


def compare_groups(h: np.ndarray, s: np.ndarray, cfg: dict, rng) -> dict:
    """All group statistics for one variable (one value per subject). p = two-sided Mann-Whitney U."""
    st = cfg["stats"]
    h, s = _finite(h), _finite(s)
    out = {"n_h": len(h), "n_s": len(s)}
    for g, x in (("healthy", h), ("stroke", s)):
        q1, md, q3 = np.percentile(x, [25, 50, 75]) if len(x) else (np.nan,) * 3
        out |= {f"median_{g}": md, f"q1_{g}": q1, f"q3_{g}": q3}
    out["p"] = float(mannwhitneyu(s, h, alternative="two-sided").pvalue) if len(h) and len(s) else np.nan
    out["cliffs_delta"] = cliffs_delta(h, s)
    out["delta_ci_low"], out["delta_ci_high"] = bootstrap_ci(h, s, cliffs_delta, rng, st["n_boot"], st["ci_level"])
    out["auc"] = (out["cliffs_delta"] + 1) / 2
    out["auc_ci_low"], out["auc_ci_high"] = (out["delta_ci_low"] + 1) / 2, (out["delta_ci_high"] + 1) / 2
    out["separation"] = max(out["auc"], 1 - out["auc"])
    out["hedges_g"] = hedges_g(h, s)
    return out


def primary_columns(df: pd.DataFrame) -> list[str]:
    """The primary parameter columns (P1 ... P10) present in a subject-level table."""
    return [c for c in df.columns if c[:1] == "P" and c.split("_")[0][1:].isdigit()]


def _finite(x) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    return x[np.isfinite(x)]


def reliability(split: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """From parameters_split_half.csv: for each parameter and group, ICC(3,1) between half a and
    half b across subjects, SEM = SD * sqrt(1 - ICC), MDC95 = 1.96 * sqrt(2) * SEM, rating
    (<0.5 poor, 0.5-0.75 moderate, 0.75-0.9 good, >0.9 excellent)."""
    st = cfg["stats"]
    z = norm.ppf(0.5 + st["ci_level"] / 2)                  # 1.96 for 95 %
    names = ["poor", "moderate", "good", "excellent"]
    rows = []
    for c in primary_columns(split):
        for g in ("healthy", "stroke"):
            w = split[split.group == g].pivot(index="subject", columns="half", values=c)
            Y = w[["a", "b"]].to_numpy(float)
            ok = np.isfinite(Y).all(axis=1)
            icc = icc_3_1(Y)
            sd = np.std(Y[ok], ddof=1) if ok.sum() > 1 else np.nan
            sem = sd * np.sqrt(max(1 - icc, 0)) if np.isfinite(icc) else np.nan
            rating = names[int(np.searchsorted(st["icc_ratings"], icc, side="right"))] if np.isfinite(icc) else "n/a"
            rows.append({"parameter": c, "group": g, "n": int(ok.sum()), "icc_3_1": icc, "sd": sd,
                         "sem": sem, "mdc": z * np.sqrt(2) * sem, "rating": rating})
    return pd.DataFrame(rows)


def composite_loso(df: pd.DataFrame, cfg: dict, rng) -> dict:
    """Leave-one-subject-out composite score, in the fixed order of subjects.csv:
    for each left-out subject:
      1. on the TRAINING subjects only, rank parameters by Mann-Whitney p (ties: |delta|), take top k
         (cfg stats.composite_top_k);
      2. z-score the left-out subject vs the training HEALTHY mean / SD of each chosen parameter,
         multiply by the sign of the training difference (so + always means 'more stroke-like');
      3. composite = mean of those signed z.
    Report: AUC of composite with bootstrap CI, permutation p (shuffle labels, repeat the WHOLE
    procedure n_perm times), and how often each parameter was selected (selection stability).
    Selection MUST happen inside the fold - selecting on all data first would inflate the AUC."""
    st = cfg["stats"]
    cols = primary_columns(df)
    X = df[cols].to_numpy(float)
    y = (df["group"] == "stroke").to_numpy()
    scores, chosen = _loso_scores(X, y, st["composite_top_k"])
    auc = auc_stroke_higher(scores[~y], scores[y])
    lo, hi = bootstrap_ci(scores[~y], scores[y], auc_stroke_higher, rng, st["n_boot"], st["ci_level"])
    perm = []
    for _ in range(st["n_perm"]):                     # repeat the WHOLE procedure with shuffled labels
        yp = rng.permutation(y)
        sp, _sel = _loso_scores(X, yp, st["composite_top_k"])
        perm.append(auc_stroke_higher(sp[~yp], sp[yp]))
    p_perm = (1 + np.sum(np.array(perm) >= auc)) / (len(perm) + 1)
    sel = pd.Series([cols[j] for top in chosen for j in top]).value_counts()
    selection = pd.DataFrame({"parameter": cols, "times_selected": [int(sel.get(c, 0)) for c in cols]})
    selection["fraction_of_folds"] = selection["times_selected"] / len(y)
    return {"auc": auc, "auc_ci_low": lo, "auc_ci_high": hi, "p_perm": float(p_perm), "n_perm": int(st["n_perm"]),
            "top_k": int(st["composite_top_k"]), "n_h": int((~y).sum()), "n_s": int(y.sum()),
            "scores": pd.DataFrame({"subject": df["subject"], "group": df["group"], "composite": scores,
                                    "selected": [";".join(cols[j] for j in top) for top in chosen]}),
            "selection": selection.sort_values("times_selected", ascending=False, ignore_index=True)}


def _loso_scores(X: np.ndarray, y: np.ndarray, k: int) -> tuple[np.ndarray, list]:
    """Composite score of each left-out subject (unit: mean signed z vs training healthy) and the k
    parameter indices chosen in each fold. Selection uses the training subjects of that fold only."""
    scores, chosen = np.full(len(y), np.nan), []
    for i in range(len(y)):
        tr = np.arange(len(y)) != i
        H, S = X[tr & ~y], X[tr & y]
        p = mannwhitneyu(S, H, alternative="two-sided", axis=0, nan_policy="omit").pvalue   # all parameters at once
        p = np.where(np.isfinite(p), p, np.inf)
        d = np.array([abs(cliffs_delta(H[:, j], S[:, j])) for j in range(X.shape[1])])
        top = list(np.lexsort((-d, p))[:k])                       # sort by p, ties by larger |delta|
        z = []
        for j in top:
            h, s = _finite(X[tr & ~y, j]), _finite(X[tr & y, j])
            sign = np.sign(cliffs_delta(h, s)) or 1.0
            sd = h.std(ddof=1) if len(h) > 1 else np.nan
            z.append(sign * (X[i, j] - h.mean()) / sd if sd > 0 else np.nan)
        z = np.array(z, dtype=float)
        scores[i] = np.nanmean(z) if np.isfinite(z).any() else np.nan
        chosen.append(top)
    return scores, chosen


def per_muscle_comparison(pm: pd.DataFrame, cfg: dict, rng) -> pd.DataFrame:
    """SECONDARY table: one row per parameter x muscle/pair; BH across ALL its rows (own FDR family)."""
    rows = []
    for (par, mus), d in pm.groupby(["parameter", "muscle"], sort=False):
        rows.append({"parameter": par, "muscle": mus} | compare_groups(
            d.loc[d.group == "healthy", "value"].to_numpy(float),
            d.loc[d.group == "stroke", "value"].to_numpy(float), cfg, rng))
    out = pd.DataFrame(rows)
    expl = out["parameter"].str.startswith("exploratory")
    out["q_bh_secondary"] = np.nan
    out.loc[~expl, "q_bh_secondary"] = bh_fdr(out.loc[~expl, "p"].to_numpy())
    out["label"] = np.where(expl, "exploratory (not in FDR family)", "secondary")
    return out


def correlation_table(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Spearman rho between primary parameters, long format: scope = all subjects / healthy / stroke.
    Pooled 'all' correlations are inflated by the group difference itself; within-group rho shows whether
    two parameters share information beyond healthy-vs-stroke."""
    cols, rows = primary_columns(df), []
    for scope, d in (("all", df), ("healthy", df[df.group == "healthy"]), ("stroke", df[df.group == "stroke"])):
        for i, a in enumerate(cols):
            for b in cols[i + 1:]:
                ok = d[[a, b]].dropna()
                r, p = spearmanr(ok[a], ok[b]) if len(ok) > 2 else (np.nan, np.nan)
                rows.append({"scope": scope, "param_a": a, "param_b": b, "n": len(ok), "rho": float(r), "p": float(p),
                             "strong": bool(np.isfinite(r) and abs(r) >= cfg["stats"]["strong_correlation"])})
    return pd.DataFrame(rows)


def exploratory_comparison(df: pd.DataFrame, cfg: dict, rng) -> pd.DataFrame:
    """Group comparison for EXPLORATORY columns (no P-number). Unadjusted p, NOT in the FDR family."""
    cols = [c for c in df.columns if c.startswith("exploratory")]
    rows = [{"parameter": c, "label": "exploratory (not in FDR family)"} | compare_groups(
        df.loc[df.group == "healthy", c].to_numpy(float), df.loc[df.group == "stroke", c].to_numpy(float), cfg, rng)
        for c in cols]
    return pd.DataFrame(rows)


def make_summary(res, cfg: dict) -> dict:
    """Every number the report text quotes, read back from the saved result files."""
    import json
    g = pd.read_csv(res / "group_comparison.csv")
    sig = g[g["significant"]]
    best = g.iloc[0]
    out = {"n_healthy": int(best["n_h"]), "n_stroke": int(best["n_s"]), "n_primary": len(g),
           "alpha": cfg["stats"]["alpha"], "n_significant": len(sig), "significant": list(sig["parameter"]),
           "best_parameter": best["parameter"], "best_auc": best["auc"],
           "best_auc_ci": [best["auc_ci_low"], best["auc_ci_high"]], "best_separation": best["separation"],
           "primary": {r.parameter: {"auc": r.auc, "auc_ci": [r.auc_ci_low, r.auc_ci_high], "p": r.p, "q": r.q_bh,
                                     "cliffs_delta": r.cliffs_delta, "median_healthy": r.median_healthy,
                                     "median_stroke": r.median_stroke, "observed": r.observed}
                       for r in g.itertuples()}}
    f = res / "group_comparison_exploratory.csv"
    if f.exists():
        e = pd.read_csv(f)
        out["exploratory"] = {r.parameter: {"auc": r.auc, "auc_ci": [r.auc_ci_low, r.auc_ci_high], "p_unadjusted": r.p,
                                            "median_healthy": r.median_healthy, "median_stroke": r.median_stroke}
                              for r in e.itertuples()}
    f = res / "reliability.csv"
    if f.exists():
        rel = pd.read_csv(f)
        out["reliability"] = {f"{r.parameter}|{r.group}": {"icc": r.icc_3_1, "rating": r.rating, "mdc": r.mdc}
                              for r in rel.itertuples()}
    f = res / "correlation.csv"
    if f.exists():
        c = pd.read_csv(f)
        sp = set(sig["parameter"])
        among = c[c.param_a.isin(sp) & c.param_b.isin(sp)]
        out["correlation_significant_params"] = {f"{r.param_a}|{r.param_b}|{r.scope}": r.rho for r in among.itertuples()}
        out["n_strong_pairs_all"] = int(c[(c.scope == "all") & c.strong].shape[0])
    f = res / "composite.json"
    if f.exists():
        out["composite"] = json.loads(f.read_text(encoding="utf-8"))
        s = pd.read_csv(res / "composite_selection.csv")
        out["composite_selection"] = dict(zip(s["parameter"], s["fraction_of_folds"]))
    f = res / "robustness.csv"
    if f.exists():
        r = pd.read_csv(f)
        out["robustness_runs"] = sorted(r["run"].unique())
        out["robustness_same_list_all_runs"] = bool(r["same_significant_list_as_main"].all())
        out["robustness_auc_max_change"] = float(
            (r.pivot(index="parameter", columns="run", values="auc").sub(
                r[r.run == "main"].set_index("parameter")["auc"], axis=0)).abs().max().max())
    f = res / "sensitivity_p6.csv"
    if f.exists():
        p6 = pd.read_csv(f).set_index("row")
        out["p6_sensitivity"] = {
            "missing_healthy": [int(p6.loc["missing_healthy", "targets_missing"]), int(p6.loc["missing_healthy", "targets_total"])],
            "missing_stroke": [int(p6.loc["missing_stroke", "targets_missing"]), int(p6.loc["missing_stroke", "targets_total"])],
            "full_targets_auc": float(p6.loc["full_targets_only", "auc"]),
            "full_targets_p": float(p6.loc["full_targets_only", "p"])}
    f = res / "data_check.csv"
    if f.exists():
        dc = pd.read_csv(f)
        extra = dc[dc["n_movements"] != cfg["data"]["expected_movements_per_target"]]
        out["data_check"] = {"n_target_files": len(dc), "n_files_other_movement_count": len(extra),
                             "files_other_movement_count": [f"{r.subject} T{r.target}" for r in extra.itertuples()]}
    long = pd.read_csv(res / "parameters_long.csv")
    out["n_trials_analysed"] = int((long["parameter"] == "P3_movement_duration").sum())
    f = res / "group_comparison_per_muscle.csv"
    if f.exists():
        pm = pd.read_csv(f)
        sec = pm[pm["label"] == "secondary"]
        hit = sec[sec["q_bh_secondary"] < cfg["stats"]["alpha"]]
        out["per_muscle"] = {"n_rows": len(sec), "n_significant": len(hit),
                             "significant": [f"{r.parameter}|{r.muscle}" for r in hit.itertuples()]}
    f = res / "correlation.csv"
    if f.exists():
        c = pd.read_csv(f)
        p13 = c[(c.param_a == "P1_fragmentation") & (c.param_b == "P3_movement_duration")]
        out["rho_P1_P3"] = dict(zip(p13["scope"], p13["rho"]))
    subj = pd.read_csv(res / "parameters_subject.csv")
    if "exploratory_vaf1_centred" in subj:
        out["rho_vaf_uncentred_centred"] = {
            scope: float(d[["P10_synergy_vaf1", "exploratory_vaf1_centred"]].corr("spearman").iloc[0, 1])
            for scope, d in (("all", subj), ("healthy", subj[subj.group == "healthy"]),
                             ("stroke", subj[subj.group == "stroke"]))}
    return out


def p6_sensitivity(res, cfg: dict, rng) -> pd.DataFrame:
    """Stage 5 P6 check (planned before any group comparison; NOT in the FDR family).
    Rows 'missing_<group>': subject x muscle P6 cells with < all targets, and targets missing in total.
    Row 'full_targets_only': P6 recomputed per subject from cells with all targets only, compared by group."""
    long = pd.read_csv(res / "parameters_long.csv")
    n_full = long.loc[long["target"].astype(str) != "ALL", "target"].nunique()
    pm = pd.read_csv(res / "parameters_subject_muscle.csv").query("parameter == 'P6_sample_entropy'")
    rows = []
    for g, d in pm.groupby("group"):
        rows.append({"row": f"missing_{g}", "subjects": d["subject"].nunique(),
                     "subjects_affected": d.loc[d["n_targets"] < n_full, "subject"].nunique(),
                     "cells": len(d), "cells_incomplete": int((d["n_targets"] < n_full).sum()),
                     "targets_missing": int((n_full - d["n_targets"]).sum()),
                     "targets_total": int(len(d) * n_full)})
    full = pm[pm["n_targets"] == n_full]
    subj = full.groupby(["subject", "group"])["value"].mean().reset_index()
    cmp = compare_groups(subj.loc[subj.group == "healthy", "value"].to_numpy(float),
                         subj.loc[subj.group == "stroke", "value"].to_numpy(float), cfg, rng)
    cmp |= {"row": "full_targets_only", "muscles_per_subject_median": float(full.groupby("subject").size().median())}
    out = pd.DataFrame(rows + [cmp])
    out["note"] = "sensitivity check, not in FDR family"
    return out


def robustness_table(cfg: dict) -> pd.DataFrame:
    """Stage 5: one row per run (main + every real-data folder in results/ablations/ with a
    group_comparison.csv) x parameter: AUC [CI], q, significant. Fake-data folders are skipped."""
    base = results_dir(cfg)
    runs = [("main", base)] + [(d.name, d) for d in sorted((base / "ablations").glob("*"))
                               if d.is_dir() and not d.name.startswith("fake")]
    rows = []
    for name, d in runs:
        f = d / "group_comparison.csv"
        if f.exists():
            g = pd.read_csv(f)[["parameter", "n_h", "n_s", "auc", "auc_ci_low", "auc_ci_high", "q_bh", "significant"]]
            rows.append(g.assign(run=name))
    out = pd.concat(rows, ignore_index=True)
    main_sig = set(out.loc[(out.run == "main") & out.significant, "parameter"])
    sig = out[out.significant].groupby("run")["parameter"].apply(set)
    out["same_significant_list_as_main"] = out["run"].map(lambda r: sig.get(r, set()) == main_sig)
    return out[["run", *[c for c in out.columns if c != "run"]]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="configs/base.yaml")
    ap.add_argument("--tag", help="results/ablations/<tag>/ (e.g. fake, threshold_low, exclude_flagged)")
    ap.add_argument("--robustness", action="store_true",
                    help="only build results/robustness.csv from the existing group_comparison.csv files")
    a = ap.parse_args()
    cfg = load_config(a.config)
    rng = set_seed(cfg["seed"])
    if a.robustness:
        save_csv(robustness_table(cfg), results_dir(cfg) / "robustness.csv")
        return
    res = results_dir(cfg, a.tag)

    df = pd.read_csv(res / "parameters_subject.csv")
    save_csv(group_comparison(df, cfg, rng), res / "group_comparison.csv")
    save_csv(p6_sensitivity(res, cfg, rng), res / "sensitivity_p6.csv")

    save_csv(exploratory_comparison(df, cfg, rng), res / "group_comparison_exploratory.csv")
    if a.tag and a.tag.startswith(("threshold", "no_rectify", "exclude")):
        return                                   # robustness runs only need the primary comparison
    pm = pd.read_csv(res / "parameters_subject_muscle.csv")
    save_csv(per_muscle_comparison(pm, cfg, rng), res / "group_comparison_per_muscle.csv")
    save_csv(reliability(pd.read_csv(res / "parameters_split_half.csv"), cfg), res / "reliability.csv")
    save_csv(correlation_table(df, cfg), res / "correlation.csv")
    comp = composite_loso(df, cfg, rng)
    save_csv(comp.pop("scores"), res / "composite_scores.csv")
    save_csv(comp.pop("selection"), res / "composite_selection.csv")
    save_json(comp, res / "composite.json")
    save_json(make_summary(res, cfg), res / "summary.json")

if __name__ == "__main__":
    main()
