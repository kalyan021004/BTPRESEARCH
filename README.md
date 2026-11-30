# MVC-free statistical EMG parameters: healthy vs post-stroke reaching

**BTP project, IIIT Sri City.** Output: BTP report and presentation.

## What this project does

We design and test **10 statistical parameters** that describe *how* muscles are activated during
reaching. Then we check which of them clearly separate **post-stroke patients** from **healthy people**.

Every parameter is **MVC-free**: it is calculated from the reaching EMG alone, without the maximum
voluntary contraction (MVC) test. We need this because our earlier analysis of the same data found
that the MVC "maximum" is unreliable after stroke. During ordinary reaching, muscle activity went
above it in 33 % of patient muscle values, but only 6 % of healthy ones.

| # | Parameter | Plain meaning | Expected in stroke |
|---|---|---|---|
| P1 | Activation fragmentation | bursts per muscle per reach (jerky vs smooth) | higher |
| P2 | Repetition consistency | how alike the 5 repeats of a reach are | lower |
| P3 | Movement duration | how long each reach takes | higher |
| P4 | Median frequency | "pitch" of the EMG | either |
| P5 | Amplitude kurtosis | how peaked the EMG distribution is (motor-unit recruitment) | either |
| P6 | Sample entropy | complexity / irregularity of the EMG | lower |
| P7 | Intermuscular beta coherence | shared 15-30 Hz drive between muscles | either |
| P8 | Agonist-antagonist correlation | opposing muscles rising together (co-activation) | higher |
| P9 | Direction tuning depth | how much a muscle adapts to reach direction | lower |
| P10 | One-synergy VAF | how much one "muscle team" explains everything | higher |

For each parameter we report:
- **Group difference:** Mann-Whitney test, Cliff's delta, AUC, each with a 95 % CI, plus FDR correction.
- **Reliability:** split-half ICC within each subject.
- **Redundancy:** correlation with the other parameters.

Finally, a **leave-one-subject-out composite** score combines the 3 strongest parameters.

## Data

Israely, Leisman & Carmeli (2019), *EMG datasets from hand-reaching movements for multiple directions of
healthy and post-stroke individuals*, Mendeley Data, DOI 10.17632/f4hh43nd78.2 (CC BY 4.0).

- 12 healthy people and 10 stroke patients (stroke folders 7-9 are missing from the published data).
- 8 muscles, 1925.926 Hz, 9 reach directions × 5 reaches. Some patients did only directions 1-6.

Put the unzipped folder here (this path is **not** pushed to GitHub):

```
data/raw/EMG_Reaching_Healthy_Stroke/
    Health_reaching/1 ... 12/
    Stroke_reaching/1 ... 13/
```

## Setup and run (Windows PowerShell or Linux)

```bash
pip install -r requirements.txt
```

### Rerun the whole analysis on the real data

Run the commands in this order from the project folder. Each step reads only what the previous steps wrote
to `results/`. Times are on a normal laptop.

```bash
# 1. Fixed subject list + check that every file loads and has 5 reaches          (~1 min)
python -m src.dataset --check

# 2. All 10 parameters for every subject -> results/parameters_*.csv              (~8 min)
python -m src.extract

# 3. Robustness reruns (Stage 5) -> results/ablations/<name>/                       (~8 min each)
python -m src.extract --ablation threshold_low     # reach detection at 20 % instead of 25 %
python -m src.extract --ablation threshold_high    # reach detection at 30 %
python -m src.extract --ablation no_rectify        # P7 coherence without rectification
python -m src.extract --exclude                    # without the 5 flagged files -> exclude_flagged/

# 4. Group comparison for each robustness run                                        (~20 s each)
python -m src.evaluate --tag threshold_low
python -m src.evaluate --tag threshold_high
python -m src.evaluate --tag no_rectify
python -m src.evaluate --tag exclude_flagged

# 5. Robustness table: does the list of significant parameters change? -> results/robustness.csv
python -m src.evaluate --robustness

# 6. Main statistics -> results/ (group comparisons, reliability, correlation,     (~3 min)
#    leave-one-subject-out composite with 2000 permutations, P6 sensitivity, summary.json)
#    Run this AFTER step 5, because summary.json also reads robustness.csv.
python -m src.evaluate

# 7. Figures (PDF + PNG) -> figures/; tables (md + tex) + numbers.md -> report/generated/   (~20 s)
python -m src.make_report_assets

# 8. Slides (12, 16:9) -> report/slides.pptx, numbers from numbers.md, figures from figures/*.png
python -m src.make_slides
```

Notes:
- `ConvergenceWarning` messages from scikit-learn NMF during step 2 and 3 are expected and harmless:
  the one-synergy VAF equals the exact rank-1 optimum (checked; see PROGRESS.md). Add `-W ignore` after
  `python` to hide them.
- Everything is deterministic (seed in `configs/base.yaml`): a rerun gives the same files.
- Every setting is in `configs/base.yaml`; the 5 excluded files are under `sensitivity.exclude_trials`.

### Without the real data (development)

The fake data has the same file format; outputs go to `results/ablations/fake*/` (not pushed).

```bash
python scripts/make_fake_data.py
python -m src.dataset --data data/fake/EMG_Reaching_Healthy_Stroke --check --tag fake
python -m src.extract --data data/fake/EMG_Reaching_Healthy_Stroke --tag fake
python -m src.evaluate --tag fake
```

## Folder structure

```
configs/base.yaml          every setting and threshold (single source of truth)
src/dataset.py             reading the Delsys files, cleaning, finding the reaches  [done, tested]
src/parameters.py          the 10 parameters (+ 1 exploratory: centred VAF)        [done]
src/extract.py             runs the parameters for every subject -> results/        [done]
src/evaluate.py            statistics, reliability, composite score, summary.json   [done]
src/make_report_assets.py  tables + figures from results/ only                       [done]
src/make_slides.py         presentation report/slides.pptx (python-pptx)             [done]
src/utils.py               config, seeds, saving                                     [done]
scripts/make_fake_data.py  fake data in the real file format                         [done]
results/                   every number, as CSV / JSON (pushed to GitHub)
results/ablations/<name>/  robustness reruns (fake* folders are not pushed)
figures/                   PNG figures (pushed)
report/outline.md          report + slide plan; report/generated/ holds the auto-made tables
```

## Status

See `PROGRESS.md`.
