"""
Stage "evaluate": statistics on the subject-level parameters.   (Run after src.extract.)

    python -m src.evaluate                 # reads results/parameters_subject.csv etc.
    python -m src.evaluate --tag fake

The SUBJECT is the unit of analysis (12 healthy vs 10 stroke). Never treat movements, windows or
targets as independent samples.

Writes (results/ or results/ablations/<tag>/):
    group_comparison.csv             primary table: one row per parameter
    sensitivity_p6.csv               stage 5 P6 check (all-targets cells only; not in FDR family)
    robustness.csv                   (--robustness) significant list per ablation / sensitivity run
    group_comparison_per_muscle.csv  secondary: one row per parameter x muscle/pair       [TODO]
    reliability.csv                  split-half ICC per parameter and group               [TODO]
    correlation.csv                  Spearman matrix between primary parameters           [TODO]
    composite.json, composite_scores.csv, composite_selection.csv                         [TODO]
    summary.json                     the key numbers the report quotes                    [TODO]
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

from src.utils import load_config, results_dir, save_csv, save_json, set_seed


# ---------------------------------------------------------------------------- statistics helpers
def cliffs_delta(h: np.ndarray, s: np.ndarray) -> float:
    """TODO: delta = P(stroke > healthy) - P(stroke < healthy), over all pairs. Range -1..1."""
    h, s = _finite(h), _finite(s)
    if not len(h) or not len(s):
        return np.nan
    return float(np.sign(s[:, None] - h[None, :]).mean())


def auc_stroke_higher(h: np.ndarray, s: np.ndarray) -> float:
    """TODO: AUC = P(stroke > healthy) + 0.5 * P(tie)  ( = (delta + 1) / 2 ).
    0.5 = no separation. Values < 0.5 mean stroke is LOWER; also report max(AUC, 1 - AUC) as
    'separation' so parameters that go down in stroke are ranked fairly."""
    d = cliffs_delta(h, s)
    return (d + 1) / 2


def hedges_g(h: np.ndarray, s: np.ndarray) -> float:
    """TODO: (mean_s - mean_h) / pooled SD * (1 - 3 / (4 (n_h + n_s) - 9))."""
    h, s = _finite(h), _finite(s)
    nh, ns = len(h), len(s)
    if nh < 2 or ns < 2:
        return np.nan
    sp = np.sqrt(((nh - 1) * h.var(ddof=1) + (ns - 1) * s.var(ddof=1)) / (nh + ns - 2))
    return float((s.mean() - h.mean()) / sp * (1 - 3 / (4 * (nh + ns) - 9))) if sp > 0 else np.nan


def bootstrap_ci(h, s, stat, rng, n_boot, level) -> tuple[float, float]:
    """TODO: resample subjects WITH replacement WITHIN each group; 2.5 / 97.5 percentiles of stat."""
    h, s = _finite(h), _finite(s)
    if not len(h) or not len(s):
        return np.nan, np.nan
    vals = np.array([stat(rng.choice(h, len(h)), rng.choice(s, len(s))) for _ in range(n_boot)])
    tail = 100 * (1 - level) / 2
    return tuple(float(v) for v in np.nanpercentile(vals, [tail, 100 - tail]))


def bh_fdr(p: np.ndarray) -> np.ndarray:
    """TODO: Benjamini-Hochberg q-values (keep NaN where p is NaN)."""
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
    """TODO: ICC(3,1) two-way mixed, consistency, single measure. Y: subjects x 2 halves.
    ICC = (MS_rows - MS_error) / (MS_rows + (k - 1) MS_error)."""
    raise NotImplementedError


# ---------------------------------------------------------------------------- analyses
def group_comparison(df: pd.DataFrame, cfg: dict, rng) -> pd.DataFrame:
    """TODO. For each primary parameter column:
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
    """TODO. From parameters_split_half.csv: for each parameter and group, ICC(3,1) between half a and
    half b across subjects, SEM = SD * sqrt(1 - ICC), MDC95 = 1.96 * sqrt(2) * SEM, rating
    (<0.5 poor, 0.5-0.75 moderate, 0.75-0.9 good, >0.9 excellent)."""
    raise NotImplementedError


def composite_loso(df: pd.DataFrame, cfg: dict, rng) -> dict:
    """TODO. Leave-one-subject-out composite score, in the fixed order of subjects.csv:
    for each left-out subject:
      1. on the TRAINING subjects only, rank parameters by Mann-Whitney p (ties: |delta|), take top k
         (cfg stats.composite_top_k);
      2. z-score the left-out subject vs the training HEALTHY mean / SD of each chosen parameter,
         multiply by the sign of the training difference (so + always means 'more stroke-like');
      3. composite = mean of those signed z.
    Report: AUC of composite with bootstrap CI, permutation p (shuffle labels, repeat the WHOLE
    procedure n_perm times), and how often each parameter was selected (selection stability).
    Selection MUST happen inside the fold - selecting on all data first would inflate the AUC."""
    raise NotImplementedError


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

    # TODO (stage 6, not yet implemented):
    # secondary per-muscle table from parameters_subject_muscle.csv (BH across ALL its rows)
    # save_csv(reliability(pd.read_csv(res / "parameters_split_half.csv"), cfg), res / "reliability.csv")
    # Spearman correlation between primary parameters (all subjects) -> correlation.csv
    # save_json(composite_loso(df, cfg, rng), res / "composite.json") (+ scores / selection CSVs)
    # summary.json: n per group, number of parameters with q < alpha, best parameter + its AUC,
    #               composite AUC [CI] and permutation p - everything the report text quotes.


if __name__ == "__main__":
    main()
