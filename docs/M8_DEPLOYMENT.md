# M8 deployment and release readiness

Release target: **`v1.0.0`** on branch `feature/m8-release-deployment`.
All data is synthetic. Do **not** commit credentials, employer data, PII, or unapproved
generated datasets.

## Streamlit Community Cloud architecture

| Setting | Value |
| --- | --- |
| Main file path | `app/streamlit_app.py` |
| Python version | `3.12` (matches `.python-version`) |
| Primary dependency lock | **`uv.lock`** (natively supported by Streamlit Community Cloud, which prioritizes `uv.lock` over `requirements.txt`) |
| Alternative pip-only lock | `requirements.txt` (retained for Docker / PaaS / pip-only environments without `uv`) |
| Streamlit config | `.streamlit/config.toml` (light theme, headless, `fileWatcherType = "none"`, `gatherUsageStats = false`) |
| Package importability | `app/streamlit_app.py` includes a conditional `src/` `sys.path` fallback if `customer_segmentation` is not installed as a wheel/editable package |
| Default catalog | Automatically discovers `deployment/demo-bundle/{raw,m2,m3,m4,m5,m6}` on a clean checkout; falls back to `reports/dashboard-demo` if absent; overridden by `CSI_DASHBOARD_CONFIG` |

### Dependency locks: `uv.lock` (primary) and `requirements.txt` (alternative)

Streamlit Community Cloud natively detects `uv.lock` and prioritizes it over
`requirements.txt`. Keep `uv.lock` as the single source of truth for Python `3.12` and
`3.13`. `requirements.txt` is retained only for alternative pip-only hosts (for example,
container builds or platforms without `uv`).

Whenever dependencies or versions change in `pyproject.toml`, run:

```console
uv lock
uv export --locked --no-dev --no-emit-project --format requirements-txt --no-hashes -o requirements.txt
uv lock --check
```

`tests/test_m8.py` asserts that every core runtime dependency in `requirements.txt`
(`numpy`, `pandas`, `plotly`, `scikit-learn`, `scipy`, `streamlit`, `threadpoolctl`)
matches its exact pinned version in `uv.lock`.

## Hosted demo data packaging (Option B approved & implemented)

Full 20,000-customer synthetic exports, intermediate outputs, local reports, and virtual
environments remain strictly Git-ignored (`data/raw/*`, `data/processed/*`,
`data/synthetic/*`, `reports/*`, `.venv/`).

Per owner approval (**Option B**), only the bounded, deterministic **100-customer**
synthetic demo fixture is packaged under `deployment/demo-bundle/` (**67 files**,
**3,882,829 bytes / 3.70 MiB**, pure LF bytes with zero `\r\n`). It was generated via:

```console
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --locked python -m customer_segmentation.dashboard_demo --output-dir deployment/demo-bundle
```

- Automatically discovered by `dashboard.app.catalog()` on a clean checkout — no separate
  demo-generation command or startup training is needed.
- `CSI_DASHBOARD_CONFIG` continues to override the catalog for custom/local 20,000-customer
  or private verified report directories.
- Every bundle (`raw`, `m2`, `m3`, `m4`, `m5`, `m6`) is verified on load via SHA-256
  checksums, byte sizes, CSV headers, and cross-bundle lineage checks.
- Fixture audit passed: exactly `100` synthetic customers, `200,031,065` paise
  (`₹2,000,310.65`) matched across M2/M5/M6, `41` manifest table entries verified,
  `0` files over 500 KiB, `0` PII/emails/credentials, `0` local filesystem paths, `0`
  account-name references.

*Alternative for Docker / private containers:* you may still rebuild a separate demo
artifact at image-build time and point `CSI_DASHBOARD_CONFIG` to it.

## Application hardening

- **Single-read manifest hashing (`dashboard/data.py`):** `manifest_file()` reads raw bytes
  once (`file.read_bytes()`), parses UTF-8 JSON, computes `hashlib.sha256(raw_bytes)`, and
  re-checks `signature(file) == stamp`. The digest always describes the exact bytes that
  were parsed, eliminating the read-then-hash race. `ReportError` is re-raised directly
  rather than masked as `"Invalid manifest"`.
- **Single-pass CSV verification (`dashboard/data.py`):** `verify_file()` computes SHA-256
  and checks the CSV header row in one streaming binary pass (`_hash_and_header()`),
  checking file size and post-read stat stability.
- **Deterministic handle cleanup (`dashboard/data.py`):** `csv_chunks()` owns its file
  handle via `Path.open(...)` around `pd.read_csv(handle, ...)`, and both `read_csv()` and
  `_digital_coverage()` wrap chunk iteration in `contextlib.closing(...)`.
- **Path-redacted public errors (`dashboard/app.py` & `data.py`):** `public_error()`
  redacts Windows and POSIX absolute paths in `ReportError` messages and returns a safe
  generic message for unexpected `OSError`, `KeyError`, `ValueError`, or `TypeError`
  exceptions. `csv_chunks()` omits raw `OSError` strings from `ReportError`.
- **Explicit notices & telemetry:** The sidebar displays a clear fictional synthetic-data
  and non-causal disclaimer; `.streamlit/config.toml` sets `gatherUsageStats = false`,
  `headless = true`, and `fileWatcherType = "none"`.
- **No startup recomputation:** Neither the 100-customer demo nor the 20,000-customer
  pipeline runs automatically on startup or page interaction.

## Clean-checkout deployment validation

Simulated in an isolated temporary directory containing only the tracked files, M8 release
files, and `deployment/demo-bundle/` (zero `data/*` bundles, zero `reports/*`, no
`CSI_DASHBOARD_CONFIG`, **no demo-generation command executed**, fresh Python `3.12.12`
venv):

| Check / Metric | Measured result |
| --- | ---: |
| Cold Streamlit server startup to `/_stcore/health` (HTTP `200`) | `1.742 s` |
| Packaged demo bundle size (`67` files, `raw`+`m2`–`m6`, LF byte-exact) | `3,882,829 bytes` (`3.70 MiB`) |
| First verified load (`Executive Overview`, single-pass hashing) | `1.666 s` |
| Peak working set memory (all 10 pages + interactive checks) | `226.45 MiB` |
| Page render times (cached median across 3 reruns) | `0.005 s`–`0.190 s` |

Interactive checks verified in the clean checkout:
- All 10 pages rendered with zero errors and zero exceptions.
- Executive Overview (`2026-01-01`): `100` eligible, `₹2,000,310.65`, `79` purchasers, `65.0%` resolved engagement.
- Customer Migration (`Cumulative replay`): `100` population, `100` unassigned, opening `₹1,734,531.80` + net `₹265,778.85` = closing `₹2,000,310.65`.
- Customer Explorer missing ID (`NO_SUCH_CUSTOMER`): clean empty-state message.
- Experiment Planner: `2,213` per arm / `4,426` total (`4` available, `Insufficient audience`).

## Security and release audit findings

- **Secrets / tokens / credentials / emails:** 0 findings across all tracked text files.
- **Local paths / usernames:** 0 remaining findings (local Windows account name removed from `docs/M7_INTERACTIVE_DASHBOARD.md`).
- **Committed venvs / large datasets / reports:** 0 findings; all tracked files > 100 KiB are the 7 desktop PNG screenshots (`167–197 KiB` each) and `uv.lock` (`132 KiB`).
- **Internal Markdown links:** 25 checked, 0 broken.
- **CI matrix (`.github/workflows/ci.yml`):** Covers `ubuntu-latest` and `windows-latest` × Python `3.12` and `3.13` with `fail-fast: false` (`uv lock --check`, `uv sync --locked`, full unittest suite, CLI smoke test, fixture generate/validate).

## Cross-platform line-ending fix (PR #8 Ubuntu CI)

- **Root cause:** On Windows, `segmentation.write_json()` and `write_pca_chart()` used
  `Path.write_text(..., encoding="utf-8")` without `newline="\n"`, writing CRLF bytes
  (`\r\n`). When committed without `.gitattributes`, Git normalized `m4/manifest.json` from
  CRLF to LF in the object store, shifting its SHA-256 on Ubuntu from `f3fb4a7e...` to
  `890c7d29...` and triggering `ReportError: M5 ML eligibility requires its exact M4 manifest.`
- **Fix:**
  1. Added `.gitattributes` marking `deployment/demo-bundle/** -text` so Git stores and
     checks out the fixture byte-for-byte on every OS.
  2. Updated `write_json()` and `write_pca_chart()` in
     `src/customer_segmentation/segmentation.py` to write deterministic UTF-8 LF bytes via
     `write_bytes(...)`, matching `generator.py`, `pipeline.py`, and `migration_charts.py`.
  3. Regenerated the entire 100-customer bundle cleanly in staging and verified all 41
     manifest table entries, cross-bundle lineage, exact `100` customers, `200,031,065`
     paise balance, zero `\r` bytes across all 67 files, and byte-exact staged Git blobs
     (`m4/manifest.json` SHA-256: `1d64209e710867de9bdebc11d64090f3ff781f07616f58c13a3b5859618866a7`).
  4. Added `fail-fast: false` to `.github/workflows/ci.yml` and added regression test
     `test_byte_exact_git_artifact_contract_and_lf_writers` in `tests/test_m8.py`.
  5. Verified via an isolated `git write-tree` + `git archive` export (full 75-test suite).
- **License:** **MIT License** added in [LICENSE](../LICENSE) (`Copyright (c) 2026 Aswini Kumar Palo`) and referenced in `pyproject.toml` and `CITATION.cff`.
- **Repository visibility:** Unchanged.

## Local / private deployment commands

```console
git clone https://github.com/Aswin1988/customer-segmentation-intelligence.git
cd customer-segmentation-intelligence
uv sync --locked
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --locked streamlit run app/streamlit_app.py
```

The packaged 100-customer fixture at `deployment/demo-bundle/` loads automatically with no
extra setup. To rebuild a separate local demo under `reports/dashboard-demo/`, run
`uv run --locked python -m customer_segmentation.dashboard_demo` and configure
`CSI_DASHBOARD_CONFIG` if pointing at alternate verified directories.

For pip-only containers without `uv`, install via `pip install --no-cache-dir -r requirements.txt .`,
set `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1`, and place authentication/TLS in front
of port `8501`.

## Release notes draft (`v1.0.0`)

> **Customer Segmentation Intelligence v1.0.0** delivers the complete M0–M8 synthetic
> customer analytics framework, packaged 100-customer demo fixture, and hardened read-only
> Streamlit dashboard under the MIT License.
>
> - Deterministic temporal synthetic data generator and validator (schema `2.0`).
> - Point-in-time feature engineering, exact integer-paise journal accounting, and RFM rules.
> - Six clustering benchmarks (M3), resampling/temporal/drift evaluation (M4), eligibility-gated
>   marketing profiles and experiment planner (M5), and rolling 90/180-day migration bridges (M6).
> - Ten-view read-only Streamlit dashboard (M7) with single-read manifest hashing,
>   single-pass CSV checksum/header verification, path-redacted error handling, and packaged
>   100-customer synthetic demo (`deployment/demo-bundle/`, `3.70 MiB`) for zero-training
>   clean-checkout launch (M8).
> - Primary lock via `uv.lock` (natively prioritized by Streamlit Community Cloud);
>   `requirements.txt` exported for pip-only environments.
> - Verified across clean-checkout simulation and automated tests.
>
> **Note:** All datasets are fictional. Confirm green CI across all four matrix targets before
> tagging, publishing, or deploying publicly.
