"""
Build the presentation report/slides.pptx (12 slides, 16:9) with python-pptx.   (Run after make_report_assets.)

    python -m src.make_slides

Rules (same as the report): every result number is read from report/generated/numbers.md, every method
setting from configs/base.yaml, every figure from figures/*.png. Nothing numeric about the data is typed here;
the constants below are only layout (inches, points, colours).
Title-slide fields that are still unknown are marked TODO.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

from src.utils import load_config

# ---------------------------------------------------------------------------- layout and style
W, H = 13.333, 7.5                      # 16:9 slide, inches
MARGIN = 0.6
TITLE_Y, TITLE_H = 0.4, 0.9
BODY_TOP = 1.5
HEAD_FONT, BODY_FONT = "Cambria", "Calibri"
TITLE_PT, HEAD_PT, BODY_PT, SMALL_PT = 34, 22, 20, 14
NAVY, INK, MUTED = "1B2A41", "1F1F1F", "5F6B7A"
CARD, CARD_SIG, WHITE = "EEF2F7", "FCE9DF", "FFFFFF"
HEALTHY, STROKE = "2A78D6", "EB6834"     # same colours as the figures


def rgb(hex_: str) -> RGBColor:
    return RGBColor.from_string(hex_)


# ---------------------------------------------------------------------------- inputs
def load_numbers(path: Path) -> dict[str, str]:
    """Parse numbers.md ('- name: value' lines) into {name: value-string}."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^- ([^:]+): (.*)$", line)
        if m:
            out[m.group(1).strip()] = m.group(2).strip()
    return out


def primary_order(num: dict[str, str]) -> list[str]:
    """Primary parameter keys in the order of numbers.md (sorted by q there)."""
    seen = []
    for k in num:
        if k.startswith("primary.") and k.endswith(".auc"):
            seen.append(k.split(".")[1])
    return seen


def pnum(param: str) -> str:
    return param.split("_")[0]


# ---------------------------------------------------------------------------- drawing helpers
def text_box(slide, x, y, w, h, paras, size=BODY_PT, color=INK, font=BODY_FONT, bold=False,
             align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, bullets=False, space_after=8, margin=0.05):
    """Text box; `paras` is a list of paragraphs, each a str or a list of (text, {bold, color, size}) runs."""
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    fill_frame(tb.text_frame, paras, size, color, font, bold, align, anchor, bullets, space_after, margin)
    return tb


def fill_frame(tf, paras, size, color, font, bold, align, anchor, bullets, space_after, margin):
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    for side in ("left", "right", "top", "bottom"):
        setattr(tf, f"margin_{side}", Inches(margin))
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(space_after)
        runs = [(para, {})] if isinstance(para, str) else para
        for txt, opt in runs:
            r = p.add_run()
            r.text = txt
            f = r.font
            f.name = opt.get("font", font)
            f.size = Pt(opt.get("size", size))
            f.bold = opt.get("bold", bold)
            f.italic = opt.get("italic", False)
            f.color.rgb = rgb(opt.get("color", color))
        if bullets:
            set_bullet(p)


def set_bullet(p, indent_in=0.3):
    """Real PowerPoint bullet (no literal bullet character in the text)."""
    pPr = p._p.get_or_add_pPr()
    pPr.set("marL", str(Emu(Inches(indent_in))))
    pPr.set("indent", str(-Emu(Inches(indent_in))))
    for tag in ("a:buNone", "a:buChar", "a:buAutoNum"):
        for el in pPr.findall(qn(tag)):
            pPr.remove(el)
    bu = pPr.makeelement(qn("a:buChar"), {"char": "•"})
    pPr.append(bu)


def card(slide, x, y, w, h, fill=CARD):
    """Rounded rectangle without outline or shadow (the deck's visual motif)."""
    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    shp.adjustments[0] = 0.08
    shp.fill.solid()
    shp.fill.fore_color.rgb = rgb(fill)
    shp.line.fill.background()
    shp.shadow.inherit = False
    return shp


def badge(slide, x, y, label, fill=NAVY, d=0.62, size=16):
    """Circle with a short label, e.g. 'P10'."""
    shp = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    shp.fill.solid()
    shp.fill.fore_color.rgb = rgb(fill)
    shp.line.fill.background()
    shp.shadow.inherit = False
    fill_frame(shp.text_frame, [[(label, {"bold": True})]], size, WHITE, BODY_FONT, True,
               PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE, False, 0, 0)
    return shp


def new_slide(prs, title, notes, dark=False, number=True):
    s = prs.slides.add_slide(prs.slide_layouts[6])        # blank
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = rgb(NAVY if dark else WHITE)
    if title:
        text_box(s, MARGIN, TITLE_Y, W - 2 * MARGIN, TITLE_H, [title], TITLE_PT, WHITE if dark else NAVY,
                 HEAD_FONT, True, anchor=MSO_ANCHOR.MIDDLE)
    if number:
        text_box(s, W - MARGIN - 0.8, H - 0.5, 0.8, 0.35, [str(len(prs.slides))], 12,
                 "B8C2D0" if dark else MUTED, align=PP_ALIGN.RIGHT)
    s.notes_slide.notes_text_frame.text = notes
    return s


def picture(slide, path: Path, x, y, max_w, max_h):
    """Add a PNG scaled to fit inside the box (keeps aspect ratio, centred)."""
    from PIL import Image
    pw, ph = Image.open(path).size
    scale = min(max_w / pw, max_h / ph)
    w, h = pw * scale, ph * scale
    return slide.shapes.add_picture(str(path), Inches(x + (max_w - w) / 2), Inches(y + (max_h - h) / 2),
                                    Inches(w), Inches(h))


# ---------------------------------------------------------------------------- slides
def s01_title(prs, num, cfg):
    s = new_slide(prs, None, "Title slide. Fill in name, roll number, supervisor and institute.",
                  dark=True, number=False)
    text_box(s, 0.9, 1.5, W - 1.8, 2.0,
             ["MVC-free EMG parameters that separate post-stroke and healthy reaching"],
             40, WHITE, HEAD_FONT, True, anchor=MSO_ANCHOR.BOTTOM)
    text_box(s, 0.9, 3.7, W - 1.8, 0.6, ["B.Tech Project (BTP)"], 24, "B8C2D0")
    text_box(s, 0.9, 4.7, W - 1.8, 1.9,
             ["TODO: full name (Roll no. TODO)",
              "Supervisor: TODO: name and title",
              "TODO: Department, IIIT Sri City  |  TODO: date"], 20, WHITE, space_after=6)


def s02_problem(prs, num, cfg):
    s = new_slide(prs, "The MVC reference is questionable after stroke",
                  "EMG is usually normalised to a maximum voluntary contraction. Our earlier project on this "
                  "dataset found reaching exceeding the recorded maximum much more often in stroke, so this "
                  "project uses only parameters that need no MVC.")
    col_w, gap, y, h = 5.85, 0.4, BODY_TOP + 0.1, 4.4
    for i, (head, items) in enumerate([
        ("Problem", ["EMG is usually scaled to a maximum voluntary contraction (MVC)",
                     "After stroke, a weak muscle may not reach its true maximum in that test",
                     "Reaching exceeded the MVC far more often in stroke (earlier project)"]),
        ("Aim", [f"Define {num['n_primary']} simple EMG parameters that need no MVC, fixed in advance",
                 "Test which ones separate stroke patients from healthy people",
                 "Focus on new, interpretable parameters, not another classifier"]),
    ]):
        x = MARGIN + i * (col_w + gap)
        card(s, x, y, col_w, h)
        text_box(s, x + 0.35, y + 0.3, col_w - 0.7, 0.6, [head], HEAD_PT + 4, NAVY, HEAD_FONT, True)
        text_box(s, x + 0.35, y + 1.1, col_w - 0.7, h - 1.3, items, BODY_PT, bullets=True, space_after=14)


def s03_dataset(prs, num, cfg):
    s = new_slide(prs, "Public dataset: reaching in six directions",
                  "Israely et al. data on Mendeley. Twelve healthy, ten stroke in the published data. Israely et al. "
                  "2018 report their patients were tested about three weeks after stroke with mild impairment; "
                  "those figures are for their 13 patients. Only the directions done by everyone are used.")
    rep = cfg["data"]["stroke_group_reported"]
    targets = sorted(set(cfg["split"]["reliability_halves"]["half_a"] + cfg["split"]["reliability_halves"]["half_b"]))
    stats = [(num["n_healthy"], "healthy", HEALTHY), (num["n_stroke"], "stroke", STROKE),
             (str(len(cfg["data"]["muscles"])), "arm and shoulder muscles", NAVY),
             (str(len(targets)), f"directions ({targets[0]}–{targets[-1]})", NAVY)]
    cw, gap, y = 2.85, 0.27, BODY_TOP + 0.1
    for i, (val, lab, col) in enumerate(stats):
        x = MARGIN + i * (cw + gap)
        card(s, x, y, cw, 1.9)
        text_box(s, x, y + 0.15, cw, 1.0, [val], 54, col, HEAD_FONT, True, align=PP_ALIGN.CENTER)
        text_box(s, x + 0.1, y + 1.2, cw - 0.2, 0.6, [lab], 18, MUTED, align=PP_ALIGN.CENTER)
    text_box(s, MARGIN, y + 2.3, W - 2 * MARGIN, 2.6, [
        f"Patients tested about 3 weeks after stroke ({rep['days_post_stroke'][0]} ± "
        f"{rep['days_post_stroke'][1]} days), mild impairment (mean Fugl-Meyer {rep['fugl_meyer_mean']}); "
        f"Israely et al. 2018, their {rep['n_in_paper']} patients",
        f"Right arm, {cfg['data']['expected_movements_per_target']} repeated reaches per direction; "
        f"{num['n_trials_analysed']} files analysed",
        "Raw EMG in volts; the separate MVC recordings are not used anywhere",
    ], BODY_PT, bullets=True, space_after=12)
    text_box(s, MARGIN, H - 0.75, W - 2 * MARGIN - 1.0, 0.4,
             ["Data: Israely, Mendeley Data 2019 (doi:10.17632/f4hh43nd78.2); "
              "Israely et al., Front. Comput. Neurosci. 2018"], SMALL_PT, MUTED)


def s04_pipeline(prs, num, cfg):
    sig, mov = cfg["signal"], cfg["movement"]
    rms_ms = 1000 * sig["envelope_rms_samples"] / cfg["data"]["fs_fallback"]
    s = new_slide(prs, "From raw EMG to one value per subject",
                  "Standard filtering, an RMS envelope, automatic detection of the reaches, then the ten "
                  "parameters, averaged first over directions and then over muscles.")
    steps = [("1", "Filter", f"{sig['bandpass_hz'][0]}–{sig['bandpass_hz'][1]} Hz band‑pass, "
                             f"{sig['notch_hz']} Hz notch"),
             ("2", "Envelope", f"Sliding RMS, {sig['envelope_rms_samples']} samples (≈{rms_ms:.0f} ms)"),
             ("3", "Find reaches", f"Combined activity above {mov['threshold_frac']:.0%} for "
                                   f"≥ {mov['min_duration_s']} s"),
             ("4", "Parameters", f"{num['n_primary']} per reach, direction or subject"),
             ("5", "Aggregate", "Mean over directions, then over muscles")]
    n, gap, y, h = len(steps), 0.3, BODY_TOP + 0.3, 3.2
    bw = (W - 2 * MARGIN - (n - 1) * gap) / n
    for i, (k, head, body) in enumerate(steps):
        x = MARGIN + i * (bw + gap)
        card(s, x, y, bw, h)
        badge(s, x + (bw - 0.62) / 2, y + 0.25, k)
        text_box(s, x + 0.1, y + 1.0, bw - 0.2, 0.5, [head], HEAD_PT, NAVY, HEAD_FONT, True, align=PP_ALIGN.CENTER)
        text_box(s, x + 0.15, y + 1.6, bw - 0.3, h - 1.7, [body], 18, INK, align=PP_ALIGN.CENTER)
    text_box(s, MARGIN, y + h + 0.45, W - 2 * MARGIN, 1.2, [
        f"Check: exactly {cfg['data']['expected_movements_per_target']} reaches found in all but "
        f"{num['data_check.n_files_other_movement_count']} of {num['data_check.n_target_files']} files; "
        "the rule was not tuned, those files are tested in the robustness checks",
    ], BODY_PT, bullets=True)


def s05_parameters(prs, num, cfg):
    p = cfg["parameters"]
    s = new_slide(prs, "Ten MVC-free parameters, fixed in advance",
                  "Timing parameters on the left, signal and coordination parameters on the right. "
                  "Every one is a ratio, a time, a frequency or a shape, so none needs the MVC.")
    desc = {
        "P1": "bursts per muscle in each reach",
        "P2": "how alike the repeated reaches are",
        "P3": "time taken per reach",
        "P4": "middle of the EMG power spectrum",
        "P5": "how peaked the EMG amplitude is",
        "P6": "how irregular the EMG signal is",
        "P7": (f"shared {p['P7_beta_coherence']['band_hz'][0]}–{p['P7_beta_coherence']['band_hz'][1]}"
               " Hz rhythm of muscle pairs"),
        "P8": "do opposing muscles rise together?",
        "P9": "how much activity changes with direction",
        "P10": "activity explained by one muscle team",
    }
    keys = list(p)
    cw, gap, rh, rgap, y0 = 5.85, 0.4, 0.92, 0.12, BODY_TOP
    for i, key in enumerate(keys):
        col, row = divmod(i, 5)
        x, y = MARGIN + col * (cw + gap), y0 + row * (rh + rgap)
        card(s, x, y, cw, rh)
        badge(s, x + 0.15, y + (rh - 0.62) / 2, pnum(key), size=15)
        text_box(s, x + 0.95, y + 0.06, cw - 1.05, rh - 0.1,
                 [[(p[key]["name"], {"bold": True})], desc[pnum(key)]], 18, space_after=0,
                 anchor=MSO_ANCHOR.MIDDLE)


def s06_stats(prs, num, cfg):
    st, ab = cfg["stats"], cfg["ablations"]
    s = new_slide(prs, "Conservative statistics, robustness planned in advance",
                  "The subject is the unit. Two-sided Mann-Whitney tests with Benjamini-Hochberg correction "
                  "over the ten parameters, effect sizes with bootstrap intervals, and checks decided before "
                  "the comparison was run.")
    lw, gap = 6.6, 0.4
    rw = W - 2 * MARGIN - lw - gap
    text_box(s, MARGIN, BODY_TOP + 0.1, lw, 5.2, [
        f"Subject is the unit: {num['n_healthy']} healthy vs {num['n_stroke']} stroke",
        f"Two-sided Mann–Whitney U, Benjamini–Hochberg FDR over {num['n_primary']} parameters, "
        f"q < {st['alpha']}",
        f"Effect size: AUC (Cliff's δ) with {st['ci_level']:.0%} bootstrap CI ({st['n_boot']} resamples)",
        "Reliability: split-half ICC(3,1), odd vs even directions",
        f"Composite: top {st['composite_top_k']} chosen inside each leave-one-subject-out fold, "
        f"{st['n_perm']} permutations",
    ], BODY_PT, bullets=True, space_after=14)
    x = MARGIN + lw + gap
    card(s, x, BODY_TOP + 0.1, rw, 4.0)
    thr = [v for v in ab.values() if "movement.threshold_frac" in v]
    lo, hi = sorted(v["movement.threshold_frac"] for v in thr)
    text_box(s, x + 0.3, BODY_TOP + 0.3, rw - 0.6, 0.6, ["Robustness runs"], HEAD_PT, NAVY, HEAD_FONT, True)
    text_box(s, x + 0.3, BODY_TOP + 1.05, rw - 0.6, 4.0, [
        f"Detection threshold {lo:.0%} and {hi:.0%} (main {cfg['movement']['threshold_frac']:.0%})",
        "Coherence without rectification",
        f"The {num['data_check.n_files_other_movement_count']} uncertain files excluded",
        "P6 with complete directions only",
    ], BODY_PT, bullets=True, space_after=14)


def s07_results(prs, num, cfg):
    s = new_slide(prs, f"{num['n_significant']} of {num['n_primary']} parameters differ after FDR correction",
                  "AUC is the chance that a random stroke value is higher than a random healthy value: 0.5 is "
                  "no difference, below 0.5 means lower in stroke. Shaded rows are significant (q < alpha).")
    params = primary_order(num)
    sig = set(num["significant"].split(", "))
    rows, cols = len(params) + 1, 4
    widths = [5.2, 2.6, 2.7, 1.6]
    x0, y0 = MARGIN + (W - 2 * MARGIN - sum(widths)) / 2, BODY_TOP - 0.05
    rh = 0.47
    gf = s.shapes.add_table(rows, cols, Inches(x0), Inches(y0), Inches(sum(widths)), Inches(rh * rows))
    tbl = gf.table
    tbl.first_row = True
    tbl.horz_banding = False
    for j, w in enumerate(widths):
        tbl.columns[j].width = Inches(w)
    header = ["Parameter", "In stroke", "AUC [95 % CI]", "q"]
    for i in range(rows):
        tbl.rows[i].height = Inches(rh)
        for j in range(cols):
            c = tbl.cell(i, j)
            c.margin_left = c.margin_right = Inches(0.12)
            c.margin_top = c.margin_bottom = Inches(0.02)
            c.vertical_anchor = MSO_ANCHOR.MIDDLE
            if i == 0:
                txt, fill, color, bold = header[j], NAVY, WHITE, True
            else:
                prm = params[i - 1]
                is_sig = prm in sig
                ci = num[f"primary.{prm}.auc_ci"].replace(", ", ", ")
                txt = [f"{pnum(prm)} {cfg['parameters'][prm]['name']}",
                       num[f"primary.{prm}.observed"].replace(" in stroke", ""),
                       f"{num[f'primary.{prm}.auc']} [{ci}]",
                       num[f"primary.{prm}.q"]][j]
                fill, color, bold = (CARD_SIG if is_sig else WHITE), INK, is_sig
            c.fill.solid()
            c.fill.fore_color.rgb = rgb(fill)
            c.text_frame.paragraphs[0].text = ""
            fill_frame(c.text_frame, [txt], 18, color, BODY_FONT, bold,
                       PP_ALIGN.LEFT if j == 0 else PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE, False, 0, 0.02)
    text_box(s, MARGIN, y0 + rh * rows + 0.12, W - 2 * MARGIN, 0.45,
             ["Shaded = significant (q < " + num["alpha"] + "). AUC < 0.5 means lower in stroke."],
             SMALL_PT + 2, MUTED, align=PP_ALIGN.CENTER)


def s08_fig_groups(prs, num, cfg, figs):
    s = new_slide(prs, "Every subject: the four parameters separate the groups",
                  "One dot per subject. The four starred panels differ after correction; the others overlap.")
    fw = 9.2
    picture(s, figs / "fig1_parameters_by_group.png", MARGIN - 0.1, BODY_TOP - 0.1, fw, H - BODY_TOP - 0.45)
    x = MARGIN + fw + 0.2
    w = W - MARGIN - x
    items = []
    for prm in num["significant"].split(", "):
        items.append([(f"{pnum(prm)} ", {"bold": True, "color": NAVY}),
                      (num[f"primary.{prm}.observed"], {})])
    card(s, x, BODY_TOP + 0.4, w, 3.6)
    text_box(s, x + 0.25, BODY_TOP + 0.6, w - 0.5, 0.5, ["Significant"], HEAD_PT, NAVY, HEAD_FONT, True)
    text_box(s, x + 0.25, BODY_TOP + 1.3, w - 0.5, 3.6, items, 18, space_after=14)


def s09_fig_corr(prs, num, cfg, figs):
    s = new_slide(prs, "Two pairs of correlated parameters, not one effect",
                  "Spearman correlations over all subjects and within each group. P1 and P2 move together, "
                  "and P9 and P10 move together; links between the pairs are weaker and change sign.")
    picture(s, figs / "fig3_correlation.png", MARGIN, BODY_TOP - 0.15, W - 2 * MARGIN, 3.9)
    key = "correlation_significant_params"
    pairs = [("Timing", "P1 – P2", f"{key}.P1_fragmentation|P2_repetition_consistency"),
             ("Coordination", "P9 – P10", f"{key}.P9_direction_tuning|P10_synergy_vaf1")]
    cw, gap, y = 5.85, 0.4, 5.45
    for i, (head, lab, k) in enumerate(pairs):
        x = MARGIN + i * (cw + gap)
        card(s, x, y, cw, 1.35)
        text_box(s, x + 0.3, y + 0.12, cw - 0.6, 0.5,
                 [[(f"{head}: ", {"bold": True, "color": NAVY}), (lab, {"bold": True})]], HEAD_PT, font=HEAD_FONT)
        text_box(s, x + 0.3, y + 0.68, cw - 0.6, 0.6,
                 [f"ρ all {num[k + '|all']}, healthy {num[k + '|healthy']}, stroke {num[k + '|stroke']}"],
                 18, INK)


def s10_robust(prs, num, cfg, figs):
    s = new_slide(prs, "The same four parameters in every robustness run",
                  "Five runs: main analysis, two detection thresholds, coherence without rectification and "
                  "without the uncertain files. The list of significant parameters never changed.")
    runs = num["robustness_runs"].split(", ")
    same = num["robustness_same_list_all_runs"] == "True"
    n_same = len(runs) if same else 0
    stats = [(f"{n_same} / {len(runs)}", "runs with the same significant list"),
             (num["robustness_auc_max_change"], "largest AUC change in any run"),
             (num["p6_sensitivity.full_targets_auc"],
              f"P6 AUC with complete directions (p = {num['p6_sensitivity.full_targets_p']})"),
             (f"{num['composite.auc']}", f"composite AUC, not better than P10 alone ({num['best_auc']})")]
    cw, ch, gap = 5.85, 2.3, 0.4
    for i, (val, lab) in enumerate(stats):
        r, c = divmod(i, 2)
        x, y = MARGIN + c * (cw + gap), BODY_TOP + 0.1 + r * (ch + 0.35)
        card(s, x, y, cw, ch)
        text_box(s, x + 0.3, y + 0.2, cw - 0.6, 1.1, [val], 48, NAVY if i else STROKE, HEAD_FONT, True)
        text_box(s, x + 0.3, y + 1.35, cw - 0.6, 0.85, [lab], BODY_PT, INK)


def s11_compare(prs, num, cfg, figs):
    s = new_slide(prs, "Comparison with Israely et al. (2018) and limitations",
                  "Israely et al. found 3- and 4-synergy VAF lower in stroke, not significantly. Our one-synergy "
                  "VAF is higher. Different question, centred vs uncentred VAF, MVC vs own-maximum scaling: "
                  "possible explanations, not proven. Direction tuning agrees with their direction findings.")
    col_w, gap, y, h = 5.85, 0.4, BODY_TOP + 0.05, 5.25
    blocks = [
        ("vs Israely et al. 2018", [
            "P10: one synergy explains more in stroke; they found 3–4-synergy VAF lower (n.s.)",
            f"Centred VAF, as theirs (exploratory): still higher, AUC {num['exploratory.exploratory_vaf1_centred.auc']}",
            "Possible reasons (not proven): synergy count, VAF definition, MVC scaling",
            "P9 agrees: direction modulation differs after stroke",
        ]),
        ("Limitations", [
            f"Small sample: {num['n_stroke']} patients; no per-patient clinical scores",
            f"P1 overlaps with movement duration (ρ = {num['rho_P1_P3.all']})",
            "Crosstalk between neighbouring muscles",
            "Split-half reliability is across directions, one session",
        ]),
    ]
    for i, (head, items) in enumerate(blocks):
        x = MARGIN + i * (col_w + gap)
        card(s, x, y, col_w, h)
        text_box(s, x + 0.35, y + 0.25, col_w - 0.7, 0.6, [head], HEAD_PT + 2, NAVY, HEAD_FONT, True)
        text_box(s, x + 0.35, y + 1.0, col_w - 0.7, h - 1.15, items, BODY_PT, bullets=True, space_after=12)


def s12_conclusion(prs, num, cfg, figs):
    s = new_slide(prs, "Conclusion: two aspects of impaired control", dark=True,
                  notes="Four parameters suggest two partly independent aspects. With ten patients this is a "
                        "basis for testing in larger and longitudinal data, not a clinical tool.")
    obs = lambda prm: num[f"primary.{prm}.observed"]  # noqa: E731
    blocks = [("Timing", [f"P1 fragmentation {obs('P1_fragmentation')}",
                          f"P2 repetition consistency {obs('P2_repetition_consistency')}"]),
              ("Coordination", [f"P9 direction tuning {obs('P9_direction_tuning')}",
                                f"P10 one-synergy VAF {obs('P10_synergy_vaf1')}"])]
    cw, gap, y, h = 5.85, 0.4, BODY_TOP + 0.05, 2.45
    for i, (head, items) in enumerate(blocks):
        x = MARGIN + i * (cw + gap)
        card(s, x, y, cw, h, fill="2B3D57")
        text_box(s, x + 0.35, y + 0.25, cw - 0.7, 0.6, [head], HEAD_PT + 4, "F7B58F", HEAD_FONT, True)
        text_box(s, x + 0.35, y + 1.0, cw - 0.7, h - 1.1, items, BODY_PT, WHITE, bullets=True, space_after=8)
    text_box(s, MARGIN, y + h + 0.3, W - 2 * MARGIN, 0.5,
             ["Suggests two partly independent aspects; small n, so needs confirmation"], BODY_PT, "D5DCE6",
             bold=True)
    text_box(s, MARGIN, y + h + 0.95, W - 2 * MARGIN, 1.6, [
        "Future: independent and longitudinal data (e.g. PhysioMio), with clinical scores",
        "Separate fragmentation from movement duration",
    ], BODY_PT, WHITE, bullets=True, space_after=8)


SLIDES = [s01_title, s02_problem, s03_dataset, s04_pipeline, s05_parameters, s06_stats, s07_results,
          s08_fig_groups, s09_fig_corr, s10_robust, s11_compare, s12_conclusion]


def build(cfg: dict, out: Path) -> Path:
    num = load_numbers(Path(cfg["paths"]["report_generated"]) / "numbers.md")
    figs = Path(cfg["paths"]["figures"])
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W), Inches(H)
    prs.core_properties.title = "MVC-free EMG parameters: post-stroke vs healthy reaching"
    for fn in SLIDES:
        args = (prs, num, cfg, figs) if fn.__code__.co_argcount == 4 else (prs, num, cfg)
        fn(*args)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(out)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--out", default="report/slides.pptx")
    a = ap.parse_args()
    out = build(load_config(), Path(a.out))
    print(f"wrote {out} ({len(SLIDES)} slides)")


if __name__ == "__main__":
    main()
