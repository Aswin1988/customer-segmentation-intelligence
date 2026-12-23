# M7 interactive dashboard

A read-only Streamlit application (`app/streamlit_app.py`) over verified, manifest-backed
synthetic bundles from M1–M6. The dashboard never regenerates data or reruns the analytical
pipeline on startup or user interaction.

All data is fictional. Do not connect real customer PII, employer data, or credentials.

## Quick start and launch commands

Requires Python 3.12 or 3.13 and `uv`. Run from the repository root:

```console
uv sync --locked
uv run --locked python -m customer_segmentation.dashboard_demo
uv run --locked streamlit run app/streamlit_app.py
```

The demo builder writes a bounded 100-customer M1–M6 bundle to `reports/dashboard-demo`
(override with `--output-dir`). It refuses to overwrite an existing directory or symlink.

To point the dashboard at custom verified report directories, set `CSI_DASHBOARD_CONFIG` to
a JSON file mapping display names to bundle directories (relative paths resolve against the
JSON file's parent directory):

```json
{
  "Local verified bundle": {
    "raw": "data/synthetic/m1",
    "m2": "data/processed/m2",
    "m3": "reports/m3",
    "m4": "reports/m4",
    "m5": "reports/m5",
    "m6": "reports/m6"
  }
}
```

## Architecture

```mermaid
flowchart LR
    Bundles["Verified M1-M6 CSV/JSON Bundles + manifest.json"] --> Data["dashboard/data.py (checksum, schema & lineage checks)"]
    Data --> Analytics["dashboard/analytics.py (integer-paise reconciliation & rollups)"]
    Analytics --> Customer["dashboard/customer_pages.py"]
    Analytics --> Models["dashboard/model_pages.py"]
    Analytics --> Marketing["dashboard/marketing_pages.py"]
    M5Design["M5 marketing_design.py (ExperimentDesign, Scenario)"] --> Marketing
    Customer --> App["dashboard/app.py + app/streamlit_app.py"]
    Models --> App
    Marketing --> App
    UI["dashboard/ui.py (theme, charts, INR formatting)"] --> Customer
    UI --> Models
    UI --> Marketing
```

| Module | Responsibility |
| --- | --- |
| `app/streamlit_app.py` | Documented Streamlit entry point calling `dashboard.app.main()` |
| `.streamlit/config.toml` | Light theme, headless server, `fileWatcherType = "none"`, telemetry disabled |
| `src/customer_segmentation/dashboard_demo.py` | Explicit standalone 100-customer M1–M6 demo builder |
| `src/customer_segmentation/dashboard/app.py` | Navigation, dataset catalog (`CSI_DASHBOARD_CONFIG` or defaults), error handling |
| `src/customer_segmentation/dashboard/data.py` | Manifest validation, SHA-256 & byte-size checks, header validation, lineage checks, cached chunked/projected CSV reads |
| `src/customer_segmentation/dashboard/analytics.py` | Exact integer-paise totals, snapshot & revenue-bridge reconciliation, calibration-cutoff filtering, cached RFM rollups |
| `src/customer_segmentation/dashboard/ui.py` | Styling, KPI tiles, Plotly helpers, integer-paise `₹` formatting, eligibility table |
| `src/customer_segmentation/dashboard/customer_pages.py` | Executive Overview, Data Explorer and Quality, RFM Segmentation, Customer Explorer |
| `src/customer_segmentation/dashboard/model_pages.py` | Machine Learning Segmentation, Model Evaluation, Customer Migration |
| `src/customer_segmentation/dashboard/marketing_pages.py` | Marketing Intelligence, Experiment Planner (calls M5 `ExperimentDesign` and `Scenario` directly) |
| `scripts/benchmark_dashboard.py` | Reproducible single-process `AppTest` page-render and peak working-set benchmark |

## Dashboard pages

| # | Page | Bundles used | Key controls & safeguards |
| --- | --- | --- | --- |
| 1 | Executive Overview | M2 (optional Raw, M5) | Historical UTC cutoff; acquisition & recognized-revenue trends; RFM segment balance reconciliation; retrospective M5 eligibility label |
| 2 | Data Explorer and Quality | M2, Raw (optional M6) | Cutoff missingness table; journal vs cumulative scope note; resolved vs anonymous event-time coverage; paginated, column-projected raw sample |
| 3 | RFM Segmentation | M2 (optional M6) | Cumulative, 90-day, and 180-day rolling RFM definitions; calibration-restricted cutoffs; segment filter; undefined-metric captions; complete-window exposure count |
| 4 | Machine Learning Segmentation | M3 | Stage, representation, cutoff (`train_cutoff <= evaluation_cutoff`), run selector; deterministic PCA sample; `noise` (`-1`) and `unassigned` (`-2`) labels mapped after joins; GMM posterior histogram |
| 5 | Model Evaluation | M4 (optional M5) | Candidate comparison; bootstrap/seed ARI box plots; temporal/drift cohort tabs; feature ablation; Pareto vs M5 eligibility screen |
| 6 | Customer Migration | M6 | 90-day, 180-day, and cumulative replay scopes; model version & post-calibration cutoff; `absent` vs `unassigned` definitions; complete vs partial window counts; transition heatmap, probability matrix, Sankey; reconciled integer-paise revenue bridge; descriptive warning signals |
| 7 | Marketing Intelligence | M5 | Single-model selector (prevents duplicate revenue aggregation across models); retrospective cutoff note; audience-overlap warning; behavioral evidence vs benchmark; proposed tests |
| 8 | Experiment Planner | Optional M5 | M5 reported opportunity or hypothetical audience; direct reuse of M5 `ExperimentDesign` and `Scenario`; engagement-endpoint & discount-optimization proxy notices; break-even & ROI sensitivity table |
| 9 | Customer Explorer | M2, M3, M6 (optional Raw) | Exact synthetic ID lookup; cumulative & rolling histories; post-calibration assignments; descriptive warning signals; opt-in M3 exploratory assignments toggle |
| 10 | Methodology and Documentation | None | Architecture summary, metric definitions, interpretation limits, reproduction commands, repository link |

## Integrity, lineage, and edge-case safeguards

- **Provenance and tampering detection:** `open_bundle()` validates `schema_version` (`raw` `2.0`, `m2` `1.0` + `m2-rfm-v1`, `m3` `1.0`, `m4` `m4-v1`, `m5` `m5-v1`, `m6` `m6-v1`). `verify_file()` checks byte size, SHA-256 digest, exact CSV header tuple, and file stat stability before caching.
- **Cross-bundle lineage:** `verify_lineage()` enforces matching M2/Raw manifests, M3/M4/M5 feature & M2 manifest SHA-256 digests, M5-to-M4 digest when ML eligibility is present, M6 raw fingerprints, M6 cumulative replay fingerprints, and matching M2/M6 snapshot customer counts and integer-paise balances.
- **Exact financial arithmetic:** Monetary columns in `INTEGER_MONEY` load as nullable `Int64`. Totals use Python arbitrary-precision `int` summation and integer `divmod` currency formatting (`rupees()`). Revenue bridges assert `settled - refunded == net` and `opening + net - removed == closing` in exact paise.
- **Historical & classification hygiene:** Cutoffs restrict rows strictly prior to or at calibration boundaries where applicable. `absent` (outside population), `unassigned` (eligible without cluster), and `noise` (density-based exclusion) remain distinct. Undefined metrics render cleanly as empty/caption states rather than errors or fabricated zeros.
- **Caching and bounded reads:** CSV access uses chunked, column-projected reads (`CHUNK_ROWS = 20_000`) cached via `@st.cache_data` keyed on `(path, stat_stamp, sha256, columns, where, offset, limit, sample)`.
- **No duplicate revenue or causal claims:** Marketing Intelligence scopes charts and tables to one selected model at a time and warns that opportunity audiences can overlap. Contact exposures and hypothetical lift scenarios carry explicit non-causal disclaimers.

## Screenshots

Authentic screenshots captured from the live local Streamlit server via Playwright headless
Chrome against a freshly generated 100-customer demo bundle (`1440x1000` desktop,
`390x844` mobile):

| View | Screenshot |
| --- | --- |
| Executive Overview (desktop) | ![Executive Overview](assets/m7-executive-overview.png) |
| Executive Overview (mobile) | ![Mobile Executive Overview](assets/m7-mobile-overview.png) |
| RFM Segmentation | ![RFM Segmentation](assets/m7-rfm-segmentation.png) |
| Machine Learning Segmentation | ![Machine Learning Segmentation](assets/m7-ml-segmentation.png) |
| Model Evaluation | ![Model Evaluation](assets/m7-model-evaluation.png) |
| Customer Migration | ![Customer Migration](assets/m7-customer-migration.png) |
| Marketing Intelligence | ![Marketing Intelligence](assets/m7-marketing-intelligence.png) |
| Experiment Planner | ![Experiment Planner](assets/m7-experiment-planner.png) |

## Validation matrix

Automated suite: `uv run --locked python -m unittest discover -s tests -v` (**64 tests**:
55 baseline M0–M6 + 9 M7 tests in `tests/test_m7.py`).

| Platform | Python | Result | Notes |
| --- | --- | --- | --- |
| Windows 11 | 3.12.12 | Passed (64/64, 23.1s) | Re-verified after final reliability fixes via `.venv` with `uv run --locked` |
| Windows 11 | 3.13.15 | Passed (62/62, 86.1s) | Verified prior to the final 2 reliability fixes via clean isolated `uv sync --locked --python 3.13` venv |
| Ubuntu 24.04.5 LTS (`CSI-M7-Ubuntu` WSL) | 3.12 / 3.13 | Not verified locally | Initial check showed system `python3.12.3` only (no `pip`, `uv`, or `python3.13`); subsequent WSL invocations failed with `Wsl/Service/E_UNEXPECTED` and `CreateInstance/0x80072746`. No WSL distro was installed or reconfigured. |
| GitHub Actions CI (`.github/workflows/ci.yml`) | ubuntu-latest & windows-latest × 3.12 & 3.13 | Configured | Matrix runs `uv lock --check`, `uv sync --locked`, full unittest suite, CLI smoke test, and fixture generate/validate |

Lock and formatting checks: `uv lock --check` passed (`Resolved 41 packages`) and
`git diff --check` exited `0`.

## Performance benchmarks

### Methodology

- **Demo preparation time:** Wall-clock time of `python -m customer_segmentation.dashboard_demo --output-dir <dir>` with `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1` (builds M1–M6 for 100 synthetic customers end-to-end, separate from dashboard startup).
- **Dashboard cold server startup:** Wall-clock time from spawning `streamlit run app/streamlit_app.py --server.address 127.0.0.1 --server.port 8507` until `GET /_stcore/health` returns HTTP `200`.
- **First verified artifact load & page-render times:** Measured in a single process using `scripts/benchmark_dashboard.py` methodology (`streamlit.testing.v1.AppTest`, `time.perf_counter()`). `first_seconds` captures the first execution of each page (including bundle checksum/header verification for uncached files); `cached_seconds` is the median of 3 subsequent reruns. Browser rendering/WebSocket latency is excluded.
- **Peak working set memory:** Windows `GetProcessMemoryInfo().PeakWorkingSetSize` (`MiB`) at completion of all 10 pages in one process.

### Summary measurements

| Metric | Fresh 100-customer demo (Windows Py 3.12) | Fresh 20,000-customer full (Windows Py 3.12) | Prior 100-customer demo (`reports/m7-benchmark-demo.json`) | Prior 20,000-customer full (`reports/m7-benchmark-full.json`) |
| --- | ---: | ---: | ---: | ---: |
| Demo preparation (M1–M6) | 22.497 s | — | — | — |
| Full pipeline build (M1–M6, 20k) | — | 628.41 s (raw 27.58, M2 136.55, M3 264.04, M4 82.32, M5 12.81, M6 105.11) | — | — |
| Cold server startup to `/_stcore/health` | 3.169 s | — | — | — |
| First verified load (Executive Overview) | 7.037 s | 4.402 s | 4.213 s | 3.944 s |
| Peak working set memory | 221.61 MiB | 263.10 MiB | 216.09 MiB | 263.82 MiB |

### Per-page render times (seconds)

| Page | Demo first (fresh) | Demo cached median (fresh) | Full 20k first (fresh) | Full 20k cached median (fresh) | Full 20k first (prior) | Full 20k cached median (prior) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Executive Overview | 7.037 | 0.360 | 4.402 | 0.206 | 3.944 | 0.337 |
| Data Explorer and Quality | 0.094 | 0.048 | 1.078 | 0.037 | 2.526 | 0.075 |
| RFM Segmentation | 0.689 | 0.597 | 0.686 | 0.243 | 1.641 | 0.696 |
| Machine Learning Segmentation | 0.472 | 0.386 | 2.634 | 0.208 | 4.672 | 0.443 |
| Model Evaluation | 0.546 | 0.487 | 0.222 | 0.187 | 0.553 | 0.548 |
| Customer Migration | 0.459 | 0.327 | 0.247 | 0.126 | 0.577 | 0.368 |
| Marketing Intelligence | 0.178 | 0.159 | 0.094 | 0.084 | 0.231 | 0.208 |
| Experiment Planner | 0.132 | 0.121 | 0.062 | 0.053 | 0.254 | 0.255 |
| Customer Explorer | 0.289 | 0.210 | 2.225 | 0.158 | 7.924 | 0.449 |
| Methodology and Documentation | 0.009 | 0.008 | 0.006 | 0.005 | 0.015 | 0.017 |

### Full 20,000-customer reconciliation highlights

- Executive Overview (`2026-01-01`): 20,000 eligible customers, `₹409,284,699.75` (`40,928,469,975` paise, exact match to M5/M6 manifests), 15,382 purchasers, 59.4% resolved engagement.
- Data Explorer and Quality: reconciliation `Matched`; 610,067 resolved events and 362,263 anonymous events before cutoff.
- Customer Migration (90-day, 180-day, and cumulative replay): 20,000 customers, 0 unassigned, 473 new entrants, opening `₹351,604,973.25` + net movement `₹57,679,726.50` = closing `₹409,284,699.75`.
- Marketing Intelligence (single-model scoped): `rfm` 20,000 / 20,000; `exposure/kmeans/k4` 20,000 / 20,000; `exposure/gmm/k3` 20,000 / 18,973 targetable; overlap warning shown.
- Experiment Planner: 2,213 per arm (4,426 total) required; default M5 opportunity audience 1,732 (`Insufficient audience`).

## Fixes applied during final validation

- `src/customer_segmentation/dashboard/ui.py`: Reduced desktop KPI metric font clamp from `1.82rem` to `1.55rem` (with `overflow-wrap: anywhere; white-space: normal`) so `Insufficient audience` renders without ellipsis truncation on Experiment Planner; increased mobile `@media(max-width:700px)` `.block-container` top padding from `1.25rem` to `3.75rem` so the mobile `Executive Overview` banner clears Streamlit's fixed top toolbar. Re-verified with updated browser screenshots.
- `src/customer_segmentation/dashboard/customer_pages.py`: Guarded empty `snapshots` / post-calibration `cutoffs` (and cutoffs missing from `m6.manifest["snapshots"]`) in `quality()`, cumulative `rfm()`, and rolling `rfm()` so each renders a clear `st.info(...)` empty-state message instead of passing `cutoff_utc=None` or raising `KeyError`. In `quality()`, the raw source sample browser remains accessible when M2 has no snapshots.
- `src/customer_segmentation/dashboard/data.py`: Opened CSV files explicitly via `with Path(path).open("r", encoding="utf-8", newline="") as handle:` around `with pd.read_csv(handle, ...) as reader:` in `csv_chunks()`, and wrapped `csv_chunks(...)` in `contextlib.closing(...)` inside `_digital_coverage()` (matching `read_csv()`), ensuring file handles and iterators close deterministically on normal completion, early exit, and exceptions. (The earlier `ResourceWarning` logged in `reports/m7-tests-first.log` originated prior to `closing()` being added to `read_csv()`.)
- `tests/test_m7.py`: Added `LoaderTests.test_csv_chunks_close_handles_on_completion_early_exit_and_error` and `EmptyStateTests.test_quality_and_rfm_handle_empty_snapshots_and_cutoffs` (bringing the suite to 64 tests).

## Known limitations and environment notes

- **Ubuntu WSL local run:** `CSI-M7-Ubuntu` initially responded with Ubuntu 24.04.5 LTS and `/usr/bin/python3.12` (no `pip`, `uv`, or `python3.13`), then encountered `Wsl/Service/E_UNEXPECTED` and `CreateInstance/0x80072746` on subsequent calls. Ubuntu validation therefore relies on GitHub Actions CI once pushed.
- **Cross-user Windows directory ACLs:** Existing local directories created previously by `TemporaryDirectory(...).rename(...)` under `CodexSandboxUsers` (`reports/dashboard-demo`, `data/synthetic/m11-final-full`, etc.) deny read access to the interactive Windows user account (`ashwin_palo\aswin`). Fresh verification bundles were generated separately without modifying those ACLs.
- **No audience overlap export:** M5 bundles report per-opportunity eligible counts without customer-level membership lists, so cross-opportunity overlap cannot be quantified in the dashboard.
- **Cumulative replay on small demos:** On the 100-customer demo, cumulative GMM replay classifies all 100 customers as `unassigned` (surfaced explicitly in Customer Migration rather than hidden).
- **Non-causal scope:** All data is synthetic. Contact exposures, warnings, and experiment ROI scenarios are descriptive or assumption-driven hypotheses.

## Deployment prerequisites

- Do **not** publish or deploy publicly before M8 (license decision, CI green across all 4 matrix targets, privacy/secret audit, owner approval).
- Keep synthetic datasets and generated reports Git-ignored (`data/raw/*`, `data/processed/*`, `data/synthetic/*`, `reports/*`).
- Serve behind private authentication if hosted beyond `127.0.0.1`; `.streamlit/config.toml` already disables usage stats and file watching.
- Set `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1` alongside `CSI_DASHBOARD_CONFIG` when hosting pre-verified report directories.
