"""Exploratory models, temporal evidence, and monthly transition dashboards."""
import pandas as pd
import plotly.express as px
import streamlit as st

from customer_segmentation.dashboard.analytics import reconcile_bridge, transition_slice
from customer_segmentation.dashboard.data import ReportError
from customer_segmentation.dashboard.ui import (
    PALETTE, as_chart_rupees, bars, chart, eligibility, heatmap, line, pick, required,
    rupees, sankey, show, tiles,
)

GEOMETRY = ["silhouette", "davies_bouldin", "calinski_harabasz"]
ML_FIELDS = ["run_id", "algorithm", "setting", "status", "population", "assigned", "unassigned",
             "noise", "coverage_pct", *GEOMETRY]


def machine_learning(data):
    if not required(data, "m3"):
        return
    m3 = data["m3"]
    metrics = m3.read("model_metrics.csv")
    if metrics.empty:
        st.info("The M3 report has no model runs.")
        return
    a, b, c = st.columns(3)
    with a:
        stage = pick("Analysis stage", metrics.stage.unique(), key="ml-stage")
    with b:
        representation = pick("Feature representation", metrics.representation.unique(), key="ml-representation")
    slice_rows = metrics[(metrics.stage == stage) & (metrics.representation == representation)]
    with c:
        cutoff = pick("Evaluation cutoff (UTC)", sorted(slice_rows.evaluation_cutoff.unique()),
                      latest=True, key="ml-cutoff")
    mask = (slice_rows.evaluation_cutoff == cutoff) & (slice_rows.train_cutoff <= slice_rows.evaluation_cutoff)
    runs = slice_rows[mask]
    st.caption("M3 is exploratory. Geometry scores depend on the representation, sampled inliers and coverage.")
    show(runs[ML_FIELDS])
    run = pick("Model run", runs.run_id.tolist(), key="ml-run")
    if run is None:
        return
    selected = runs[runs.run_id == run].iloc[0]
    if stage == "discovery":
        st.caption(f"Discovery fit at {selected.train_cutoff[:10]}. Temporal runs use earlier fitted preprocessing.")
    where = {"run_id": run, "cutoff_utc": cutoff}
    profiles = m3.read("cluster_profiles.csv", where=where)
    # Retain the source codes until presentation so joins use exact bundle keys.
    label_map = {"-1": "noise", "-2": "unassigned"}
    profiles = profiles.assign(cluster=profiles.cluster.replace(label_map))
    a, b = st.columns(2)
    with a:
        bars(profiles, "cluster", "customers", "Population in this run", "ml-population")
    with b:
        bars(as_chart_rupees(profiles, "recognized_revenue_paise"), "cluster", "revenue_inr",
             "Recognized balance in this run (INR)", "ml-revenue")
    x = m3.read("pca_projections.csv", ("cutoff_utc", "customer_id", "pc1", "pc2"),
                where={"stage": stage, "representation": representation, "cutoff_utc": cutoff},
                sample=1500)
    assignments = m3.read("cluster_assignments.csv", ("customer_id", "cluster", "max_gmm_posterior"),
                          where=where)
    if not assignments.empty and not x.empty:
        points = x.merge(assignments, on="customer_id", validate="one_to_one")
        points["cluster"] = points.cluster.replace(label_map)
        colored = px.scatter(points, x="pc1", y="pc2", color="cluster",
                             hover_data=["customer_id", "max_gmm_posterior"],
                             title="PCA projection of this run", color_discrete_sequence=PALETTE)
        chart(colored, key="ml-pca", height=420)
        st.caption("PCA shows a deterministic sample. Cluster IDs are local to the selected run and have no ordinal meaning.")
    confidence = assignments.max_gmm_posterior.dropna()
    if not confidence.empty:
        chart(px.histogram(x=confidence.to_numpy(), nbins=30, title="Maximum GMM posterior",
                           labels={"x": "assignment confidence"}, color_discrete_sequence=PALETTE),
              key="ml-confidence")
        st.caption("Posterior confidence is defined by the fitted mixture.")
    show(profiles)


def evaluation(data):
    if not required(data, "m4"):
        return
    m4 = data["m4"]
    report = m4.read("model_comparison.csv")
    if report.empty:
        st.info("The M4 report has no comparison rows.")
        return
    show(report[["candidate", "status", "coverage_pct", "silhouette", "bootstrap_ari_mean",
                 "subsample_ari_mean", "worst_temporal_silhouette", "pareto_efficient",
                 "threshold_failures"]])
    st.caption("Pareto membership records M4's multi-metric comparison. M5 applies an additional evidence and eligibility screen.")
    candidate = pick("Evaluation candidate", report.candidate.unique(), key="evaluation-candidate")
    where = {"candidate": candidate}
    stability, temporal, sensitivity = st.tabs(["Resampling stability", "Temporal and drift", "Feature ablation"])
    with stability:
        boot = m4.read("bootstrap_metrics.csv", where=where | {"metric": "ari", "record": "run"})
        seed = m4.read("stability_metrics.csv", where=where | {"metric": "ari", "record": "run"})
        runs = pd.concat([boot, seed], ignore_index=True)
        if not runs.empty:
            chart(px.box(runs, x="method", y="value", points="all", title="Adjusted Rand Index by resampling method",
                         color="method", color_discrete_sequence=PALETTE), key="eval-ari")
        show(runs[["method", "run", "reference_run", "fit_status", "paired_customers", "value"]]
             if not runs.empty else runs)
    with temporal:
        results = m4.read("temporal_metrics.csv", where=where)
        if not results.empty:
            metric = pick("Temporal metric", [*GEOMETRY, "coverage_pct", "segment_js_divergence"],
                          key="evaluation-metric")
            line(results, "evaluation_cutoff", metric, "Performance by acquisition cohort",
                 "eval-temporal", color="cohort")
            show(results)
            stamp = pick("Drift cutoff (UTC)", sorted(results.evaluation_cutoff.unique()), latest=True,
                         key="evaluation-cutoff")
            cohort = pick("Drift cohort", results.cohort.unique(), key="evaluation-cohort")
            drift = m4.read("drift_metrics.csv", where=where | {"evaluation_cutoff": stamp, "cohort": cohort})
            features = drift[drift.kind.eq("feature")]
            bars(features, "feature", "psi", "Feature population stability index", "eval-drift")
            show(drift)
        else:
            st.info("No temporal evidence for this descriptive candidate.")
    with sensitivity:
        ablation = m4.read("feature_ablation.csv", where=where)
        bars(ablation, "variant", "ari", "Agreement with the reference run after ablation", "eval-ablation")
        show(ablation)
    if "m5" in data:
        st.subheader("M5 eligibility gates")
        show(eligibility(data["m5"]))
        gate = data["m5"].read_json("model_eligibility.json")["models"].get(candidate)
        if gate and gate.get("failures"):
            show(pd.DataFrame(gate["failures"]))


def migration(data):
    if not required(data, "m6"):
        return
    m6 = data["m6"]
    metadata = m6.manifest["models"]
    if not metadata:
        st.info("This export has rolling features but no usable calibration cutoff for segment history.")
        return
    cols = st.columns(3)
    with cols[0]:
        scope = pick("Feature window", ["90 days", "180 days", "Cumulative replay"],
                     key="migration-window")
    models = [name for name, meta in metadata.items() if
              (meta.get("window_days") == int(scope.split()[0]) if scope != "Cumulative replay"
               else meta.get("representation") == "m4-cumulative-exposure")]
    with cols[1]:
        model = pick("Model version", models, key=f"migration-model-{scope}",
                     format_func=lambda value: value.split("@")[0])
    if not model:
        st.info("No model history is available for this feature window.")
        return
    meta = metadata[model]
    all_profiles = m6.read("monthly_segment_profiles.csv", where={"model_version": model})
    all_profiles = all_profiles[all_profiles.cutoff_utc >= meta["calibration_cutoff"]]
    with cols[2]:
        cutoff = pick("Monthly cutoff (UTC)", sorted(all_profiles.cutoff_utc.unique()),
                      latest=True, key=f"migration-cutoff-{model}", format_func=lambda value: value[:10])
    if not cutoff:
        st.info("This model has no assignments at or after calibration.")
        return
    now = all_profiles[all_profiles.cutoff_utc == cutoff]
    ledger = m6.manifest["snapshots"][cutoff]
    if (int(now.customers.sum()) != ledger["customers"]
            or int(now.cumulative_recognized_paise.sum()) != ledger["recognized_revenue_paise"]):
        raise ReportError("The selected model profile does not reconcile to the M6 ledger.")
    unassigned = int(now.loc[now.segment_id.eq("unassigned"), "customers"].sum())
    entrants = now.new_customer_entries.sum(min_count=1)
    tiles([("Model population", f"{ledger['customers']:,}"),
           ("Unassigned", f"{unassigned:,}"),
           ("New entrants", f"{int(entrants):,}" if pd.notna(entrants) else "No prior pair"),
           ("Recognized balance", rupees(ledger["recognized_revenue_paise"]))])
    st.caption(f"Calibration {meta['calibration_cutoff'][:10]} UTC. Status {meta['status']}. "
               "Cumulative GMM eligibility is retrospective. Absent means outside the eligible population. "
               "Unassigned means eligible without an assignment.")
    if meta.get("window_days"):
        complete = int(now.complete_window_customers.sum())
        st.caption(f"{complete:,} complete windows and {ledger['customers'] - complete:,} partial windows at this cutoff.")
    line(all_profiles[all_profiles.cutoff_utc <= cutoff], "cutoff_utc", "customers",
         "Monthly population within this model", "migration-trend", color="segment_id")
    show(now[["segment_id", "customers", "same_segment_retention", "segment_entries_from_other",
              "segment_exits_to_other", "new_customer_entries", "customer_exits_from_population"]])
    where = {"model_version": model, "cutoff_utc": cutoff}
    scopes = st.columns(2)
    cohort_rows = m6.read("acquisition_cohort_migration.csv", where=where)
    with scopes[0]:
        cohort = pick("Acquisition cohort for transitions", ["All cohorts", *sorted(cohort_rows.acquisition_cohort.unique())],
                      key=f"migration-cohort-{model}")
    with scopes[1]:
        segment = pick("Transition segment", ["All segments", *now.segment_id.tolist(), "absent"],
                       key=f"migration-segment-{model}")
    rows = (m6.read("segment_transition_probabilities.csv", where=where)
            if cohort == "All cohorts" else cohort_rows[cohort_rows.acquisition_cohort == cohort])
    rows = transition_slice(rows, None if segment == "All segments" else segment)
    if rows.empty:
        st.info("No transition pair for this model and cutoff selection.")
    else:
        a, b = st.columns(2)
        with a:
            heatmap(rows, "from_segment", "to_segment", "customers", "Transition counts", "migration-count")
        with b:
            heatmap(rows, "from_segment", "to_segment", "row_probability", "Transition probability", "migration-prob")
        sankey(rows)
        if cohort != "All cohorts":
            show(rows)
        st.caption("Probabilities retain the original origin denominator when a segment filter hides other cells.")
    st.subheader("Financial bridge for the full model population")
    bridge = m6.read("revenue_migration.csv", where=where)
    if not bridge.empty:
        totals = reconcile_bridge(bridge)
        previous = bridge.previous_cutoff_utc.unique()
        if (len(previous) != 1
                or totals["closing_recognized_paise"] != ledger["recognized_revenue_paise"]
                or totals["period_journal_net_paise"] != ledger["period_journal_net_paise"]
                or totals["opening_recognized_paise"] !=
                m6.manifest["snapshots"][previous[0]]["recognized_revenue_paise"]):
            raise ReportError("The selected revenue bridge differs from the M6 ledger.")
        tiles([("Opening balance", rupees(totals["opening_recognized_paise"])),
               ("Period net movement", rupees(totals["period_journal_net_paise"])),
               ("Closing balance", rupees(totals["closing_recognized_paise"]))])
        with st.expander("Settlement, refund and segment flow detail"):
            show(bridge)
    else:
        st.info("A prior modeled cutoff is required for a bridge.")
    st.subheader("Descriptive behavioral signals")
    warnings = m6.read("behavioral_warning_signals.csv", ("signal", "window_days", "acquisition_cohort"),
                       where={"cutoff_utc": cutoff})
    if cohort != "All cohorts":
        warnings = warnings[warnings.acquisition_cohort == cohort]
    if meta.get("window_days"):
        warnings = warnings[warnings.window_days.isna() | warnings.window_days.eq(meta["window_days"])]
    show(warnings.groupby("signal").size().reset_index(name="triggered_rows"))
    st.caption("Signals summarize observed changes independently of model assignments. They are not churn probabilities.")
