# Progress

Deadline: BTP report and presentation in **2 days**.
Plan: Day 1 = stages 1-4 (on fake data in the cloud, then real data on the PC). Day 2 = stages 5-7.

## 1. Setup
- [x] Repo pushed to GitHub; `pip install -r requirements.txt` works
- [x] Fake data generated (`python scripts/make_fake_data.py`)

## 2. Data
- [x] Real data placed in `data/raw/EMG_Reaching_Healthy_Stroke` (on the PC)
- [x] `python -m src.dataset --check` on real data: 12 healthy, 10 stroke; note every `[check]` line here
  - Result (2026-11-24): healthy 12, stroke 10; targets done by every subject: [1, 2, 3, 4, 5, 6].
    189 files load; fs = 1925.926 Hz in all; cropped length 55.0-55.2 s; H_1 Target 1 = 5 movements.
  - 184 / 189 files give 5 movements; 5 files give 6 (all stroke, all within targets 1-6):
    ```
    [check] S_12 Target 3: 6 movements
    [check] S_12 Target 5: 6 movements
    [check] S_13 Target 2: 6 movements
    [check] S_13 Target 3: 6 movements
    [check] S_13 Target 4: 6 movements
    ```
  - Decision: thresholds not changed (no tuning); robustness is shown by the `threshold_low/high` ablations.
    Full per-file table in `results/data_check.csv`.
- [x] `results/subjects.csv` committed (fixed subject order = leave-one-out folds): H_1-H_12, then S_1-S_6, S_10-S_13

## 3. Baseline parameters (simple, timing-based)
- [x] P3 movement duration (worked example)
- [x] P1 fragmentation
  - Low-pass order added to config (`lowpass_order: 4`, as the docstring already said). Check: 1 / 2 / 1-with-noise bursts -> 1 / 2 / 1 peaks; fake data 8 rows per trial, n = 5, no NaN.
- [x] P2 repetition consistency
  - Flat (zero-variance) curves are dropped before r and `n` counts the curves used. Check: identical / alternating / noise -> 1.00 / 0.19 / 0.00; 1 movement -> NaN. Fake: r about 0.73-0.76, no NaN.
- [x] P8 agonist-antagonist correlation
  - Movements where either envelope is flat are skipped (n counts the ones used). Check: same shape -> r = 1, mirror -> -1, flat -> NaN. Fake: r about 0.73-0.75 for both pairs (the fake generator has no co-activation effect).
- [x] P9 direction tuning depth
  - a_t = mean envelope over all movement samples of target t; n = number of targets. Check: equal / 1,2,3 / 1,1,4 levels -> 0 / 1.0 / 1.5; 1 target -> NaN. Fake: healthy about 1.1, stroke about 0.5 (the built-in fake effect).

## 4. Main parameters (signal statistics and coordination)
- [x] P4 median frequency
  - PSDs are averaged over movements and weighted by Welch segment count; band from `signal.bandpass_hz`; resolution 3.8 Hz. Check: 100 Hz sine -> 101.6, white noise -> 233 (theory 235), 60-140 Hz band -> 101.6. Fake: about 146 Hz, no NaN.
- [x] P5 kurtosis
  - Shared helper `active_windows()` (P5 + P6) selects the windows. Check: Gaussian -> -0.05, Laplace -> 2.6 (theory 3; the estimator is biased low on 193-sample windows), uniform -> -1.18. Fake: about -0.1, 20-42 windows per trial, no NaN.
- [x] P6 sample entropy (check: white noise about 2.2, sine about 0)
  - Vectorised `sample_entropy()` (N - m templates, <= r, Chebyshev) on raw EMG as specified. Check: identical to a naive loop (2.26931); white noise -> 2.20, 10 Hz sine -> 0.08. Runtime about 3 s per trial at most, about 90 s for the whole fake set, so the speed fallback is not needed. Fake: about 0.97 (band-passed EMG is more regular than white noise), no NaN.
- [x] P7 intermuscular beta coherence
  - Spectra are summed over movements (weighted by Welch segment count) and coherence is computed once per pair; 28 pairs, n = segments pooled. Check (unrectified): identical -> 1.00, shared beta -> 0.90, independent -> 0.008 (below the 1/K bias of 0.014); rectified identical -> 1.00. Fake: about 0.005 (independent channels).
- [x] P10 one-synergy VAF
  - `nmf_max_iter: 1000` moved to config (value as in docstring). Check: rank-1 data -> 1.00, two disjoint teams -> 0.50, independent (100 Hz) -> 0.83 = SVD rank-1 bound. sklearn warns "max_iter reached", but VAF equals the SVD rank-1 optimum to 5 decimals on all fake subjects, so the warning is harmless. Fake: healthy 0.86, stroke 0.92.
- [x] `to_subject_level()` + split-half tables in `src/extract.py`
  - Writes parameters_subject.csv, parameters_subject_muscle.csv and parameters_split_half.csv. NaN targets are skipped in the means (count in `n_targets`). P7/P9/P10 are recomputed per half from that half's trials. Check: matches a hand recomputation from parameters_long.csv (diff 2e-16); half a = targets 1,3,5; P9 half b equals a direct call on targets 2,4,6. Fake: 8 x 10 table, no NaN.
- [x] Full extract on real data; `results/parameters_*.csv` committed
  - Real run (2026-11-24): 437 s; [check] lines are the same 5 files (S_12 T3/T5, S_13 T2/T3/T4).
    NaN in parameters_long.csv: none except P6 (62 of 1056 trial x muscle rows, n = 0: no 0.25 s window
    reached 50 % of the envelope max; 17 of 22 subjects, mostly BIC 21 / PEC 16 / TRAP 13). Not tuned.
    Subject and split-half tables have no NaN; 32 subject x muscle P6 means use < 6 targets (min 1); see `n_targets`.
    P5 windows per trial 1-135 (median 26). P10: max_iter 5000 gives the same VAF as 1000 for H_1
    (0.68848730, = SVD rank-1 bound), so the 66 ConvergenceWarnings are harmless.

## 5. Ablations (robustness)
- [x] `--ablation threshold_low` and `threshold_high` (movement detection)
  - 2026-11-30. [check] at 0.20: 7 files (new: H_2 T1, H_9 T1, S_6 T2, S_12 T1 = 8 movements; S_12 T5 no longer flagged).
    At 0.30: 3 files (S_12 T3/T5, S_13 T3). Same significant list as main in both runs (results/robustness.csv).
- [x] `--ablation no_rectify` (coherence without rectification)
  - P7 is still not significant without rectification (q 0.22 vs 0.35); the significant list is unchanged.
- [x] Sensitivity check excluding the 5 flagged files (S_12 T3/T5, S_13 T2/T3/T4)
  - New `python -m src.extract --exclude` (list in config `sensitivity.exclude_trials`) skips the trials before
    computing, so P7/P9/P10 are recomputed. Same significant list as main.
- [x] P6 sensitivity check: report missing P6 targets per group, then redo the P6 comparison using only
      subject x muscle cells with all 6 targets (`n_targets` = 6). The primary P6 rule is unchanged. Planned 2026-11-24,
      before any group comparison.
  - results/sensitivity_p6.csv: missing targets are similar in both groups (healthy 36 of 576, stroke 26 of 480).
    All-6-targets cells only: still not significant (AUC 0.56), the same conclusion as primary P6.
- [x] Short table: does the list of significant parameters change?
  - `python -m src.evaluate --robustness` -> results/robustness.csv. No: all 5 runs give the same list.

## 6. Evaluation
- [x] Group comparison (primary table, FDR) and per-muscle secondary table
  - group_comparison.csv (primary, BH over the 10), group_comparison_per_muscle.csv (80 rows, its own BH
    family), group_comparison_exploratory.csv (centred VAF, unadjusted, not in any FDR family).
- [x] Split-half reliability (ICC, MDC)
  - reliability.csv: ICC(3,1) per group, SEM, MDC (z from ci_level); ratings from config `icc_ratings`.
    Caveat for the report: halves are different directions (1,3,5 vs 2,4,6), so this is consistency
    across directions, not test-retest; P9 uses only 3 directions per half.
- [x] Correlation between parameters (redundancy)
  - correlation.csv: Spearman for all subjects and within each group (pooled rho is inflated by the group
    difference). |rho| >= config `strong_correlation` (0.7) flagged.
- [x] Leave-one-subject-out composite score (AUC, CI, permutation p, selection stability)
  - composite.json / composite_scores.csv / composite_selection.csv. Selection inside each fold; the
    per-fold Mann-Whitney is vectorised over parameters (same ranking, 6x faster). Checked: a planted
    marker is chosen in 22/22 folds; pure noise gives a non-significant permutation p.
- [x] `summary.json` with every number the report quotes
  - Built from the saved CSV/JSON files (primary, exploratory, reliability, correlations, composite,
    robustness, P6 sensitivity). Run `python -m src.evaluate --robustness` before `python -m src.evaluate`.

## 7. Report and presentation
- [x] `src/make_report_assets.py`: figures 1-5, tables 1-3, numbers.md
  - Figures as PDF (LaTeX) + 300 dpi PNG (slides), each checked by eye; no figure/table numbers inside the
    images or captions (LaTeX numbers them). Tables as .md and .tex (`\resizebox` needs graphicx).
    numbers.md = every value of summary.json. Not test-compiled: no LaTeX on this PC.
- [ ] BTP report written from `report/outline.md` (numbers only from report/generated/)
  - DRAFT complete (2026-11-30): report/main.tex + references.bib, all 7 sections + abstract. Open before
    ticking: 2 \cite{TODO} for the earlier project report (Introduction; see the TODO list at the top of main.tex);
    title page fields are TODO; first compile (no LaTeX on this PC; structural check clean).
    24 references in the .bib, metadata checked in Crossref/DataCite; sentences reworded to what the
    abstracts show (Langhorne 2009 confirmed by user; Grosse 2002 to be checked by user).
    Hermens 2000 cited in Data for SENIAM placement (stated in Israely 2018 Methods). Open TODOs listed at top of main.tex.
- [x] Slides (about 10) from the same figures
  - src/make_slides.py -> report/slides.pptx, 12 slides, python-pptx (user's choice; only slide dependency).
    Numbers parsed from numbers.md, settings from config, PNG figures. Rendered through PowerPoint and checked
    by eye: no overlap or cut-off; body text >= 18 pt (source line 14 pt, slide numbers 12 pt).
    Title slide fields TODO. 33 % vs 6 % MVC finding stated without numbers (not in numbers.md).
- [x] Limitations section: n = 22, no clinical scores, ages not reported, crosstalk,
      split reaches in flagged files may partly reflect real fragmentation
  - In report/main.tex section 6, plus: mild impairment, reliability design, P1-duration overlap,
    P6 missing windows, exploratory centred VAF, directions 1-6 only.

## Findings for the report (interpretation, 2026-11-30)
Numbers here are for orientation only. In the report and slides, quote them from report/generated/numbers.md
or the tables (sources: results/summary.json, group_comparison*.csv, correlation.csv).

### F1. P10 VAF is uncentred; how it differs from Israely et al. 2018
- **Our P10 (primary):** uncentred VAF, 1 - SSE / sum(E^2). One synergy; envelopes normalised per muscle to their
  own maximum. Pre-specified.
- **Israely et al. 2018 (eq. 2):** centred VAF, 1 - ||V - WH||^2 / ||V - V_mean||^2, with each muscle's mean
  subtracted. They used MVC-normalised EMG and chose 4 synergies. Their VAF at 3 and 4 synergies was lower in
  stroke, but the difference was not significant (MANOVA p < 0.1 against their alpha of 0.05).
- **Why the directions do not contradict each other:**
  1. VAF with 1 synergy measures how dominant one shared muscle pattern is. VAF with 3-4 synergies measures
     the leftover after 3-4 patterns. Stroke can have both a more dominant single pattern (less independent
     muscle control, "merging") and more irregular leftover activity. The leftover fits P1 (more fragmented)
     and P2 (less repeatable).
  2. The centred denominator ignores the constant activation level, so it gives lower values.
  3. MVC normalisation is unreliable after stroke (earlier finding); we use each muscle's own maximum.
  4. Their group difference was a non-significant trend.
- **Centred-VAF check (exploratory, not in the FDR family; results/group_comparison_exploratory.csv):**
  - Still higher in stroke, but weaker: healthy median about 0.32 vs stroke about 0.40, AUC about 0.77
    [0.53-0.95], unadjusted p about 0.04.
  - Primary uncentred P10: AUC about 0.96 [0.86-1.00], q about 0.003.
  - Centring does not change the direction. Uncentred and centred VAF agree within stroke (rho about 0.72),
    not within healthy (rho about 0).
- **Before citing:** check Clark et al. 2010 and Cheung et al. 2012 (merging of synergies after stroke).

### F2. P1, P2, P9 and P10 are about two markers, not four (results/correlation.csv)
- Pooled correlations are inflated by the group difference, so judge redundancy by within-group Spearman
  rho, shown as all / healthy / stroke:
  - P1-P2: -0.84 / -0.84 / -0.44
  - P9-P10: -0.86 / -0.57 / -0.77
  - P2-P10: -0.76 / -0.64 / -0.31
  - P1-P10: 0.68 / 0.78 / -0.15
  - P1-P9: -0.50 / -0.57 / 0.24
  - P2-P9: 0.62 / 0.58 / -0.04
- **Timing cluster, P1 + P2:** activation is fragmented and less repeatable across reaches. P1 also
  correlates about 0.90 with duration (P3), so part of P1 reflects slower reaches.
- **Coordination cluster, P9 + P10:** less direction-specific tuning, and more activity explained by one
  shared muscle pattern.
- **Between the clusters:** links are weaker and inconsistent across groups. With n = 10 stroke subjects,
  within-group correlations are uncertain.
- **The composite confirms the redundancy:**
  - It picks P2, P10 and P9 in almost every fold; P1 is picked in 2 of 22 folds because P2 carries its information.
  - Composite AUC is about 0.93 [0.80-1.00] with permutation p about 0.0015. That is not better than P10 alone.
- **Report wording:** "two partly independent aspects of impaired control (temporal regularity and
  muscle coordination), each measured by two correlated parameters".

## Decisions log
- MVC files are not used: the MVC was unreliable after stroke (33 % vs 6 % exceedance, earlier analysis).
- Only directions 1-6 are used (done by every subject).
- No train/val/test split (22 subjects): group statistics on all subjects; the composite uses leave-one-subject-out.
- Movement detection rule kept unchanged (2026-11-24). 5 of 189 files flagged with 6 movements, all
  stroke (S_12, S_13); inspected in figures/check/ (diagnostic plots, not committed).
  3 are reaches split by a short dip (S_13 T3, S_13 T4, S_12 T5); 2 are extra non-reach activations
  (S_13 T2, S_12 T3). Main results use all files; a sensitivity check excludes these 5 files (stage 5).
  Limitation: split reaches may partly reflect real fragmentation, not only a detection error.
- If P6 is too slow on real data, keep SampEn on the raw EMG but use a vectorised implementation and/or fewer 0.25 s windows per movement; the measure itself is not changed. Decided before seeing results (2026-11-24).
- P10 VAF is UNCENTRED (1 - SSE / sum E^2, as pre-specified). Israely et al. 2018 eq. 2 uses a CENTRED
  denominator (muscle mean subtracted). Added the centred VAF of the same 1-synergy NMF fit as an
  EXPLORATORY row (`exploratory_vaf1_centred`), outside the FDR family (2026-11-30). Primary values unchanged
  (bit-identical rerun).
