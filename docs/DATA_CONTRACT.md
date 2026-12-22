# Data contract

All records are fictional. UTC timestamps; INR amounts in integer paise. Observation window
is half-open: [2025-01-01, 2026-01-01). Primary/foreign key checks are required.
The first six tables are generated in M1.1. M2 produces feature snapshots and RFM
scores, segments and summaries. M6 produces separate monthly rolling features,
versioned segment histories, transitions and financial bridges.
See [M1 data generation](M1_DATA_GENERATION.md) for exact headers and validation rules.

| Table | Grain | Key fields |
| --- | --- | --- |
| customers | one customer | customer_id (PK), acquisition_ts, acquisition_channel |
| transactions | one order | order_id (PK), customer_id (FK), order_ts, category, gross_paise, discount_paise, net_paise |
| order_status_history | one effective order transition | (order_id, effective_ts) (PK), order_id (FK), status |
| digital_events | one event | event_id (PK), event_ts, anonymous_id, customer_id (nullable FK), session_id, event_name, device, channel |
| campaigns | one exposure | exposure_id (PK), customer_id (FK), exposure_ts, channel, campaign_id |
| identity_links | one known identity mapping interval | (anonymous_id, linked_ts) (PK), customer_id (FK), valid_until_ts (nullable) |
| customer_features | one customer per UTC cutoff | (cutoff_utc, customer_id) (PK), observed_recency_days, observed_frequency, observed_monetary_paise, resolved_sessions, digital_active_days, tenure_days |
| rfm_scores | one customer per UTC cutoff | (cutoff_utc, customer_id) (PK/FK), observed_recency_days, observed_frequency, observed_monetary_paise, r_score, f_score, m_score |
| rfm_segments | one customer per UTC cutoff | (cutoff_utc, customer_id) (PK/FK), segment |
| segment_summary | one populated segment per UTC cutoff | (cutoff_utc, segment) (PK), customers, recognized_revenue_paise, settled_orders, average_order_value_paise |
| rolling_customer_features | one customer per UTC cutoff and lookback | (cutoff_utc, window_days, customer_id) (PK), window_start_utc, observed_days, complete_window, acquisition_cohort, rolling order value and point-in-time balance |
| customer_segment_history | one customer per UTC cutoff and model version | (cutoff_utc, model_version, customer_id) (PK), segment_id, assignment_confidence (nullable), cumulative_recognized_paise |
| segment_transition_counts and segment_transition_probabilities | one ordered segment pair per adjacent modeled cutoff pair | (previous_cutoff_utc, cutoff_utc, model_version, from_segment, to_segment) (PK), customers, origin_customers and row_probability for probabilities |
| monthly_segment_profiles | one segment per modeled UTC cutoff | (cutoff_utc, model_version, segment_id) (PK), customers, cumulative_recognized_paise, entry and exit counts |
| acquisition_cohort_migration | one observed transition cell per acquisition month | transition count key plus acquisition_cohort (PK), customers, origin_customers, row_probability |
| revenue_migration | one observed transition cell per adjacent modeled cutoff pair | transition count key (PK), population_flow, opening balance, settlements, refunds, exit balance removed, closing balance |
| behavioral_warning_signals | one triggered signal per customer, period and signal scope | (previous_cutoff_utc, cutoff_utc, customer_id, window_days, signal) (logical key, blank window for historical signals), previous_value, current_value |
| rolling_model_evaluation | one rolling GMM per modeled cutoff and exposure cohort | (cutoff_utc, model_version, cohort) (PK), population, coverage and supported geometry metrics |

## Key rules

- Include non-purchasers and customers without digital engagement.
- Do not backfill an anonymous identity before its link became available.
- Split sessions after an inactivity gap of 30 minutes or longer.
- At a UTC cutoff, use only status transitions with effective_ts strictly before the cutoff.
  The created row has effective_ts equal to order_ts. Every subsequent transition is strictly later.
- Recognize order net paise while settled. Created (pending), cancelled and fully refunded orders
  contribute zero. A refund reverses the full discounted order value when it takes effect.
- Preserve missing recency for customers with no purchase; distinguish zero vs missing.
- See [M2 feature definitions](M2_FEATURE_ENGINEERING.md) and [RFM output rules](M2_RFM_SEGMENTATION.md).
- Do not use generator latent archetypes as clustering inputs. Keep optional truth labels
  separately for simulation diagnostics only, not model selection.
- Never generate real names, contact details, credit information or protected attributes.
- Campaign response is a downstream event, joined using an explicitly defined measurement window;
  observed associations do not establish incrementality.

## M6 monthly observation and financial rules

- Rolling features use `[max(cutoff - window, observation_start, customer_acquisition), cutoff)`
  for 90- and 180-day lookbacks. Acquisition strictly before cutoff establishes eligibility.
  Session counts use distinct session IDs with resolved events in the window.
- Rolling recognized order value uses currently settled orders created inside the lookback.
  Cumulative recognized revenue includes all currently settled orders in the export before
  cutoff. Both totals use integer paise. AOV and rates can be fractional.
- Financial movements use settlement and refund effective times in
  `[previous_cutoff, cutoff)`. A refund is a positive reversal amount in the refund column
  and subtracts from the period net. In the first rolling snapshot the interval begins at the
  export start. Financial columns repeat across lookbacks because they are independent of window.
- Complete windows, truncation by acquisition or the export, and acquisition since the prior
  cutoff have separate flags. A missing prior observation or an undefined feature at either
  cutoff leaves its delta blank.
- `absent` is a transition endpoint for a customer outside the population.
  `unassigned` is a real eligible membership state. There is no absent-to-absent population,
  and probabilities with zero origin customers are blank. ML component IDs are nominal.
- Each modeled cutoff reconciles to its eligible customers and cumulative recognized balance.
  Each bridge reconciles opening balance plus settlements minus refunds and any removed exit
  balance to closing balance. Acquisition is cumulative in the synthetic source, which has no
  population exits. Financial flows associated with segment transitions are descriptive.
