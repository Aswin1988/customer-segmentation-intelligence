# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-23 (M8 Release Readiness — Draft)

### Added
- **M8 Release Readiness & Deployment:**
  - Approved **MIT License** (`LICENSE`, `Copyright (c) 2026 Aswini Kumar Palo`), referenced in `pyproject.toml` and `CITATION.cff`.
  - Owner-approved bounded 100-customer synthetic deployment fixture packaged under `deployment/demo-bundle/` (`67` files, `3.70 MiB`, SHA-256 verified) with automatic discovery on clean checkouts and `CSI_DASHBOARD_CONFIG` override support.
  - `uv.lock` documented as the primary dependency lock (natively supported and prioritized by Streamlit Community Cloud); `requirements.txt` exported from `uv.lock` for alternative pip-only environments.
  - `src`-layout import fallback in `app/streamlit_app.py` for hosted environments that install only `requirements.txt`.
  - Release documentation: `docs/M8_DEPLOYMENT.md`, `deployment/README.md`, `CITATION.cff`, `CHANGELOG.md`, and comprehensive `README.md` with architecture diagram, mathematical methods, full benchmark summary, and screenshots.
  - M8 deployment, fixture-integrity, and hardening regression suite (`tests/test_m8.py`).
- **M7 Interactive Dashboard (previously merged):**
  - Ten read-only Streamlit views over verified, checksummed M1–M6 bundles (`Executive Overview`, `Data Explorer and Quality`, `RFM Segmentation`, `Machine Learning Segmentation`, `Model Evaluation`, `Customer Migration`, `Marketing Intelligence`, `Experiment Planner`, `Customer Explorer`, `Methodology and Documentation`).
  - Standalone bounded 100-customer demo builder (`customer_segmentation.dashboard_demo`).
  - Benchmark script (`scripts/benchmark_dashboard.py`) and authentic headless Chrome screenshots under `docs/assets/`.
  - Empty-snapshot/cutoff guards in `quality()` and `rfm()` plus deterministic CSV reader/file-handle cleanup (`tests/test_m7.py`).
- **M0–M6 Analytical Pipeline (previously merged):**
  - M0: Project scaffold, `ExperimentConfig`, CLI, and CI matrix.
  - M1 / M1.1: Deterministic synthetic customer, transaction, status-history, digital-event, campaign, and identity-link generator and validator (schema `2.0`).
  - M2: Exclusive UTC point-in-time feature snapshots, exact integer-paise journal reconciliation, and frozen-cutpoint RFM segmentation.
  - M3: Train-only preprocessing pipeline and six clustering benchmarks (K-Means, MiniBatch K-Means, GMM, Agglomerative Ward, DBSCAN, HDBSCAN) with discovery and chronological holdout evaluation.
  - M4: Seed/bootstrap/subsample stability (ARI/NMI/Hungarian-aligned Jaccard), temporal cohort drift (PSI/JS/centroid shift), feature ablation, and Pareto screening.
  - M5: Verified replay, model eligibility gating, behavioral segment profiles, opportunity audiences, and `ExperimentDesign` / `Scenario` planning.
  - M6: Monthly 90- and 180-day rolling features, frozen rolling GMM/RFM calibration, cumulative GMM replay, reconciled transition matrices, integer-paise revenue bridges, and descriptive warning signals.

### Changed
- Bumped package version from `0.1.0` to `1.0.0` across `pyproject.toml`, `src/customer_segmentation/__init__.py`, `uv.lock`, and `tests/test_cli.py`.
- Replaced read-then-hash manifest loading in `dashboard/data.py` with single-read byte parsing and hashing (`manifest_file`) and single-pass SHA-256 + CSV header verification (`verify_file`).
- Propagated `ReportError` directly on concurrent manifest changes instead of masking it.
- Hardened dashboard error display (`public_error`) to redact absolute filesystem paths and hide internal `OSError`/`KeyError`/`ValueError`/`TypeError` details.
- Clarified the sidebar synthetic-data notice and missing-bundle deployment guidance in `dashboard/app.py`.
- Removed a local Windows account name reference from `docs/M7_INTERACTIVE_DASHBOARD.md`.

### Known Pending Items Before Public Release
- Confirm GitHub Actions CI passes on all four matrix targets (`ubuntu-latest` & `windows-latest` × Python `3.12`, `3.13`) after push.
