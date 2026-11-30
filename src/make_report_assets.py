"""
Build every table and figure for the report and slides FROM results/ ONLY.   (Run last.)

    python -m src.make_report_assets
    python -m src.make_report_assets --tag fake

Writes (each figure as PDF for LaTeX and 300 dpi PNG for slides):
    figures/fig1_parameters_by_group.{pdf,png}  2 x 5 small multiples: each subject as a dot, healthy vs stroke
    figures/fig2_effect_forest.{pdf,png}        AUC with 95 % CI per parameter, FDR-significant filled
    figures/fig3_correlation.{pdf,png}          Spearman heatmaps (all subjects, within healthy, within stroke)
    figures/fig4_reliability.{pdf,png}          split-half ICC per parameter, healthy and stroke
    figures/fig5_composite_roc.{pdf,png}        ROC of the leave-one-out composite score (+ P10 alone)
    report/generated/table1_definitions.{md,tex}       parameter name, unit, expected direction (from config)
    report/generated/table2_group_comparison.{md,tex}  primary table (+ exploratory row, labelled)
    report/generated/table3_reliability.{md,tex}
    report/generated/numbers.md                        every number of summary.json as "name: value" lines

Rules: read numbers only from results/*.csv|json and the config; never type a number by hand.
Style: healthy = #2a78d6 (blue), stroke = #eb6834 (orange), validated colour-blind safe; group identity is
also given by x position / labels / legend, never colour alone; titles state what is shown; axis units.
"""
from __future__ import annotations

import argparse
import json
import textwrap
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from sklearn.metrics import roc_curve  # noqa: E402

from src.utils import load_config, results_dir, set_seed  # noqa: E402

HEALTHY_COLOR = "#2a78d6"
STROKE_COLOR = "#eb6834"
INK, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e4e4e1"
GROUPS = (("healthy", "Healthy", HEALTHY_COLOR), ("stroke", "Stroke", STROKE_COLOR))
# diverging map for correlations: cool / neutral grey / warm, deliberately NOT the group colours
CORR_CMAP = LinearSegmentedColormap.from_list("corr", ["#3a5a8c", "#f1f1ef", "#a8432f"])

plt.rcParams.update({
    "font.size": 8, "axes.titlesize": 8.5, "axes.labelsize": 8, "xtick.labelsize": 7.5, "ytick.labelsize": 7.5,
    "legend.fontsize": 7.5, "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED,
    "ytick.color": MUTED, "text.color": INK, "axes.spines.top": False, "axes.spines.right": False,
    "axes.titleweight": "bold", "pdf.fonttype": 42, "savefig.bbox": "tight", "savefig.dpi": 300,
})


# ---------------------------------------------------------------------------- helpers
def short_name(param: str, cfg: dict) -> str:
    """'P10_synergy_vaf1' -> 'P10 One-synergy VAF' (name from the config)."""
    return f"{param.split('_')[0]} {cfg['parameters'][param]['name']}"


def fmt_p(p: float) -> str:
    """p / q value as text: '<0.001' or 3 decimals."""
    if not np.isfinite(p):
        return "n/a"
    return "<0.001" if p < 0.001 else (f"{p:.2g}" if p < 0.01 else f"{p:.3f}")


def save(fig, out: Path, name: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    fig.savefig(out / f"{name}.pdf", metadata={"CreationDate": None})   # no timestamp: reruns are identical
    fig.savefig(out / f"{name}.png")
    plt.close(fig)
    print(f"  saved {out / name}.pdf/.png")


def primary_order(cfg: dict) -> list[str]:
    """Primary parameters in config order P1 ... P10."""
    return list(cfg["parameters"])


# ---------------------------------------------------------------------------- figures
def fig1_parameters_by_group(res: Path, cfg: dict, rng, out: Path) -> None:
    """Every subject as a dot per group, median as a bar; title marks FDR significance."""
    df = pd.read_csv(res / "parameters_subject.csv")
    gc = pd.read_csv(res / "group_comparison.csv").set_index("parameter")
    params = primary_order(cfg)
    fig, axes = plt.subplots(2, 5, figsize=(7.2, 4.6))
    n = {g: int((df.group == g).sum()) for g, _, _ in GROUPS}
    for ax, par in zip(axes.flat, params):
        for x, (g, label, col) in enumerate(GROUPS):
            v = df.loc[df.group == g, par].dropna().to_numpy()
            jit = rng.uniform(-0.12, 0.12, len(v))
            ax.scatter(x + jit, v, s=16, color=col, edgecolor="white", linewidth=0.6, zorder=3)
            if len(v):
                ax.hlines(np.median(v), x - 0.28, x + 0.28, color=INK, linewidth=1.6, zorder=4)
        r = gc.loc[par]
        star = " *" if r["significant"] else ""
        ax.set_title(textwrap.fill(f"{short_name(par, cfg)}{star}", 22), loc="left", fontsize=7.3)
        ax.set_xlabel(f"AUC {r['auc']:.2f}, q {fmt_p(r['q_bh'])}", fontsize=6.8, color=MUTED)
        ax.set_xticks([0, 1], [lab for _, lab, _ in GROUPS])
        ax.set_xlim(-0.55, 1.55)
        ax.set_ylabel(cfg["parameters"][par]["unit"], fontsize=7)
        ax.grid(axis="y", color=GRID, linewidth=0.6)
        ax.set_axisbelow(True)
    fig.suptitle(f"The 10 MVC-free parameters, one dot per subject (healthy n = {n['healthy']}, "
                 f"stroke n = {n['stroke']}; bar = median; * = FDR-significant)",
                 x=0.01, ha="left", fontsize=8.5, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.96), h_pad=1.2, w_pad=0.5)
    save(fig, out, "fig1_parameters_by_group")


def fig2_effect_forest(res: Path, cfg: dict, out: Path) -> None:
    """AUC with bootstrap CI per primary parameter, sorted by separation; filled = q < alpha."""
    gc = pd.read_csv(res / "group_comparison.csv")              # already sorted by separation
    alpha = cfg["stats"]["alpha"]
    fig, ax = plt.subplots(figsize=(6.0, 3.6))
    y = np.arange(len(gc))[::-1]
    for yi, r in zip(y, gc.itertuples()):
        ax.hlines(yi, r.auc_ci_low, r.auc_ci_high, color=INK, linewidth=1.4)
        ax.scatter(r.auc, yi, s=46, zorder=3, color=INK if r.significant else "white", edgecolor=INK, linewidth=1.4)
        ax.text(1.03, yi, f"q {fmt_p(r.q_bh)}", va="center", fontsize=7, color=INK if r.significant else MUTED,
                transform=ax.get_yaxis_transform())
    ax.axvline(0.5, color=MUTED, linewidth=0.9, linestyle="--")
    ax.set_yticks(y, [short_name(p, cfg) for p in gc["parameter"]])
    ax.set_xlim(-0.02, 1.02)
    ax.set_xlabel("← lower in stroke        AUC = P(stroke > healthy), 95 % bootstrap CI        "
                  "higher in stroke →")
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    h1 = ax.scatter([], [], s=46, color=INK, label=f"significant (FDR q < {alpha})")
    h2 = ax.scatter([], [], s=46, color="white", edgecolor=INK, linewidth=1.4, label="not significant")
    ax.legend(handles=[h1, h2], loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, frameon=False)
    ax.set_title("Group separation per parameter (0.5 = no difference)", loc="left", pad=22)
    save(fig, out, "fig2_effect_forest")


def fig3_correlation(res: Path, cfg: dict, out: Path) -> None:
    """Spearman rho between primary parameters: all subjects and within each group (lower triangles)."""
    c = pd.read_csv(res / "correlation.csv")
    params = primary_order(cfg)
    labels = [p.split("_")[0] for p in params]
    strong = cfg["stats"]["strong_correlation"]
    fig, axes = plt.subplots(1, 3, figsize=(7.2, 2.75), layout="constrained")
    for ax, (scope, title) in zip(axes, (("all", "All subjects"), ("healthy", "Within healthy"),
                                         ("stroke", "Within stroke"))):
        d = c[c.scope == scope]
        n = int(d["n"].max())
        M = np.full((len(params), len(params)), np.nan)
        for r in d.itertuples():
            i, j = params.index(r.param_a), params.index(r.param_b)
            M[max(i, j), min(i, j)] = r.rho
        M = M[1:, :-1]                                   # lower triangle without the empty row / column
        im = ax.imshow(M, cmap=CORR_CMAP, vmin=-1, vmax=1)
        for i in range(M.shape[0]):
            for j in range(i + 1):
                v = M[i, j]
                txt = f"{v:+.2f}".replace("+0.", ".").replace("-0.", "-.").replace("+1.00", "1").replace("-1.00", "-1")
                ax.text(j, i, "0" if abs(v) < 0.005 else txt, ha="center", va="center", fontsize=4.9,
                        color="white" if abs(v) >= strong else INK, fontweight="bold" if abs(v) >= strong else "normal")
        ax.set_xticks(range(len(params) - 1), labels[:-1], rotation=90)
        ax.set_yticks(range(len(params) - 1), labels[1:])
        ax.set_title(f"{title} (n = {n})", loc="left")
        for s in ax.spines.values():
            s.set_visible(False)
        ax.tick_params(length=0)
    cb = fig.colorbar(im, ax=axes, shrink=0.85, pad=0.01)
    cb.set_label("Spearman rho")
    cb.outline.set_visible(False)
    fig.suptitle(f"Correlation between parameters (bold white = |rho| >= {strong})",
                 x=0.01, ha="left", fontsize=9, fontweight="bold")
    save(fig, out, "fig3_correlation")


def fig4_reliability(res: Path, cfg: dict, out: Path) -> None:
    """Split-half ICC(3,1) per parameter, one bar per group, rating thresholds as reference lines."""
    rel = pd.read_csv(res / "reliability.csv")
    params = primary_order(cfg)
    fig, ax = plt.subplots(figsize=(6.0, 4.0))
    y = np.arange(len(params))[::-1].astype(float)
    h = 0.36
    for k, (g, label, col) in enumerate(GROUPS):
        v = rel[rel.group == g].set_index("parameter").reindex(params)
        ax.barh(y + (0.5 - k) * (h + 0.04), v["icc_3_1"].clip(lower=0), height=h, color=col,
                label=f"{label} (n={int(v['n'].max())})", zorder=3)
    for t, name in zip(cfg["stats"]["icc_ratings"], ("moderate", "good", "excellent")):
        ax.axvline(t, color=MUTED, linewidth=0.8, linestyle=":", zorder=4)
        ax.text(t, 1.0, f"{name}\n≥ {t}", transform=ax.get_xaxis_transform(), ha="center", va="bottom",
                fontsize=6.5, color=MUTED)
    ax.set_yticks(y, [short_name(p, cfg) for p in params])
    ax.set_xlim(0, 1.0)
    ax.set_xlabel("ICC(3,1), split-half: targets 1, 3, 5 vs 2, 4, 6")
    ax.legend(loc="upper left", bbox_to_anchor=(0, -0.12), ncol=2, frameon=False)
    ax.set_title("Within-subject reliability of each parameter", loc="left", pad=24)
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    save(fig, out, "fig4_reliability")


def fig5_composite_roc(res: Path, cfg: dict, out: Path) -> None:
    """ROC of the leave-one-subject-out composite; best single parameter for comparison."""
    sc = pd.read_csv(res / "composite_scores.csv")
    comp = json.loads((res / "composite.json").read_text(encoding="utf-8"))
    df = pd.read_csv(res / "parameters_subject.csv")
    best = pd.read_csv(res / "group_comparison.csv").iloc[0]
    y = (sc["group"] == "stroke").to_numpy()
    fig, ax = plt.subplots(figsize=(3.6, 3.5))
    ax.plot([0, 1], [0, 1], color=MUTED, linewidth=0.8, linestyle="--", label="chance (AUC 0.5)")
    sign = 1 if best["auc"] >= 0.5 else -1
    fb, tb, _ = roc_curve(df["group"] == "stroke", sign * df[best["parameter"]])
    ax.plot(fb, tb, color=MUTED, linewidth=1.4,
            label=f"{short_name(best['parameter'], cfg)} alone\n(pre-specified, no selection) AUC {best['separation']:.2f}")
    fc, tc, _ = roc_curve(y, sc["composite"])
    ax.plot(fc, tc, color=INK, linewidth=2.0,
            label=(f"Composite (top {comp['top_k']}, leave-one-out)\nAUC {comp['auc']:.2f} "
                   f"[{comp['auc_ci_low']:.2f}, {comp['auc_ci_high']:.2f}], perm. p {fmt_p(comp['p_perm'])}"))
    ax.set_xlim(-0.02, 1.02)
    ax.set_ylim(-0.02, 1.02)
    ax.set_aspect("equal")
    ax.set_xlabel("False positive rate (healthy called stroke)")
    ax.set_ylabel("True positive rate (stroke detected)")
    ax.legend(loc="lower right", frameon=False, fontsize=6.5)
    ax.grid(color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.set_title("Composite score ROC", loc="left")
    save(fig, out, "fig5_composite_roc")


# ---------------------------------------------------------------------------- tables
def write_table(df: pd.DataFrame, out: Path, name: str, caption: str) -> None:
    """Same table as Markdown (report drafting) and LaTeX tabular (report)."""
    out.mkdir(parents=True, exist_ok=True)
    md = [f"**{caption}**", "", "| " + " | ".join(df.columns) + " |", "|" + "---|" * len(df.columns)]
    md += ["| " + " | ".join(str(v) for v in row) + " |" for row in df.itertuples(index=False)]
    (out / f"{name}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    esc = lambda t: str(t).replace("_", r"\_").replace("%", r"\%").replace("&", r"\&").replace("<", r"$<$").replace("#", r"\#")
    tex = [r"\begin{table}[htbp]", r"\centering", r"\small", rf"\caption{{{esc(caption)}}}",
           rf"\label{{tab:{name}}}", r"\resizebox{\textwidth}{!}{\begin{tabular}{" + "l" * len(df.columns) + "}",
           r"\hline", " & ".join(esc(c) for c in df.columns) + r" \\", r"\hline"]
    tex += [" & ".join(esc(v) for v in row) + r" \\" for row in df.itertuples(index=False)]
    tex += [r"\hline", r"\end{tabular}}", r"\end{table}"]
    (out / f"{name}.tex").write_text("\n".join(tex) + "\n", encoding="utf-8")
    print(f"  saved {out / name}.md/.tex")


def table1_definitions(cfg: dict, out: Path) -> None:
    rows = [{"#": p.split("_")[0], "Parameter": v["name"], "Unit": v["unit"], "Expected in stroke": v["expected"]}
            for p, v in cfg["parameters"].items()]
    write_table(pd.DataFrame(rows), out, "table1_definitions", "The 10 pre-specified MVC-free parameters")


def table2_group_comparison(res: Path, cfg: dict, out: Path) -> None:
    gc = pd.read_csv(res / "group_comparison.csv")
    ex = res / "group_comparison_exploratory.csv"
    gc = pd.concat([gc, pd.read_csv(ex)], ignore_index=True) if ex.exists() else gc

    def row(r):
        explo = str(r.parameter).startswith("exploratory")
        return {"Parameter": "Centred 1-synergy VAF (exploratory)" if explo else short_name(r.parameter, cfg),
                "Healthy median [IQR]": f"{r.median_healthy:#.3g} [{r.q1_healthy:#.3g}, {r.q3_healthy:#.3g}]",
                "Stroke median [IQR]": f"{r.median_stroke:#.3g} [{r.q1_stroke:#.3g}, {r.q3_stroke:#.3g}]",
                "AUC [95% CI]": f"{r.auc:.2f} [{r.auc_ci_low:.2f}, {r.auc_ci_high:.2f}]",
                "Cliff's delta [95% CI]": f"{r.cliffs_delta:.2f} [{r.delta_ci_low:.2f}, {r.delta_ci_high:.2f}]",
                "p": fmt_p(r.p), "q (FDR)": "not in FDR family" if explo else fmt_p(r.q_bh),
                "Significant": "-" if explo else ("yes" if r.significant else "no")}
    write_table(pd.DataFrame([row(r) for r in gc.itertuples()]), out, "table2_group_comparison",
                "Healthy vs stroke, sorted by separation (Mann-Whitney U, BH-FDR over the 10 primary parameters)")


def table3_reliability(res: Path, cfg: dict, out: Path) -> None:
    rel = pd.read_csv(res / "reliability.csv")
    rows = []
    for p in primary_order(cfg):
        d = rel[rel.parameter == p].set_index("group")
        rows.append({"Parameter": short_name(p, cfg), "Unit": cfg["parameters"][p]["unit"]}
                    | {f"ICC {g}": f"{d.loc[g, 'icc_3_1']:.2f} ({d.loc[g, 'rating']})" for g in ("healthy", "stroke")}
                    | {f"MDC95 {g}": f"{d.loc[g, 'mdc']:#.3g}" for g in ("healthy", "stroke")})
    write_table(pd.DataFrame(rows), out, "table3_reliability",
                "Split-half reliability, ICC(3,1) with rating and minimal detectable change")


def numbers_md(res: Path, out: Path) -> None:
    """Flatten summary.json into 'name: value' lines (the only place the report takes numbers from)."""
    summ = json.loads((res / "summary.json").read_text(encoding="utf-8"))
    lines = ["# Key numbers (generated from results/summary.json - do not edit by hand)", ""]

    def fmt(key: str, v) -> str:
        if isinstance(v, bool) or v is None:
            return str(v)
        if isinstance(v, int):
            return str(v)
        if isinstance(v, float):
            last = key.split(".")[-1]
            if last.startswith(("p", "q")) and len(last) <= 12:
                return fmt_p(v)
            return f"{v:.3f}" if abs(v) < 1000 else f"{v:.0f}"
        if isinstance(v, list):
            return ", ".join(fmt(key, x) for x in v)
        return str(v)

    def walk(prefix: str, v) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                walk(f"{prefix}.{k}" if prefix else k, x)
        else:
            lines.append(f"- {prefix}: {fmt(prefix, v)}")

    walk("", summ)
    out.mkdir(parents=True, exist_ok=True)
    (out / "numbers.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"  saved {out / 'numbers.md'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="configs/base.yaml")
    ap.add_argument("--tag")
    a = ap.parse_args()
    cfg = load_config(a.config)
    rng = set_seed(cfg["seed"])
    res = results_dir(cfg, a.tag)
    figs = Path(cfg["paths"]["figures"]) / (a.tag or "")
    tabs = Path(cfg["paths"]["report_generated"]) / (a.tag or "")

    fig1_parameters_by_group(res, cfg, rng, figs)
    fig2_effect_forest(res, cfg, figs)
    fig3_correlation(res, cfg, figs)
    fig4_reliability(res, cfg, figs)
    fig5_composite_roc(res, cfg, figs)
    table1_definitions(cfg, tabs)
    table2_group_comparison(res, cfg, tabs)
    table3_reliability(res, cfg, tabs)
    numbers_md(res, tabs)


if __name__ == "__main__":
    main()
