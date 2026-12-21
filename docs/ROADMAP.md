# Roadmap and acceptance gates

| Milestone | Deliverable | Acceptance gate |
| --- | --- | --- |
| M0 | Scaffold, package, configuration, CI | Clean install or documented offline test, reproducible CLI, passing tests |
| M1 | Synthetic customers, transactions, events, campaigns | Deterministic output; schema, timestamp, PK/FK checks; manifest and row counts; edge cases |
| M2 | Point-in-time features and rule-based RFM | No future leakage; zero-purchase customers preserved; revenue reconciliation; tests |
| M3 | ML models and preprocessing | Reproducible train-only transforms, deterministic baseline, documented assignment methods |
| M4 | Evaluation and stability | Multi-seed and resampling ARI; silhouette and Davies–Bouldin when defined; noise and coverage explicitly reported; temporal holdout |
| M5 | Profiles and activation | Segment summaries reconcile to population and revenue; hypotheses and experiment KPIs, no invented lifts |
| M6 | Migration | Compatible monthly snapshots, label alignment, new/exiting populations and reconciled transitions |
| M7 | Streamlit | Validated data pipeline, useful controls, edge-case handling, smoke test |
| M8 | Release | Documentation, CI verification, license decision, privacy audit, reproducibility and public-release approval |

Do not promote a milestone until its gate is met; document limitations rather than forcing metrics.
At M1, begin with a small deterministic fixture before scaling to 20,000 customers.
