"""Executive, data quality, RFM and customer-level views."""
from math import ceil

import pandas as pd
import plotly.express as px
import streamlit as st

from customer_segmentation.dashboard.analytics import (
    history_after_calibration, integer_total, rfm_rollup, validate_snapshot,
)
from customer_segmentation.dashboard.data import RAW, ReportError, digital_coverage
from customer_segmentation.dashboard.ui import (
    PALETTE, as_chart_rupees, bars, chart, choose_cutoff, eligibility, heatmap, line,
    pick, required, rupees, show, tiles,
)

FEATURE_METRICS = ("observed_recency_days", "observed_frequency", "observed_monetary_paise")
M2_KEY = ("cutoff_utc", "customer_id")
M2_CORE = (*M2_KEY, *FEATURE_METRICS, "resolved_sessions", "resolved_events", "tenure_days")
RFM_OPTIONS = ("Cumulative RFM", "90-day rolling RFM", "180-day rolling RFM")


def executive(data):
    if not required(data, "m2"):
        return
    m2 = data["m2"]
    snapshots = m2.manifest["snapshots"]
    cutoff = choose_cutoff(snapshots, "executive-cutoff")
    if not cutoff:
        return
    features = m2.read("customer_features.csv", M2_CORE, where={"cutoff_utc": cutoff})
    entry = snapshots[cutoff]
    validate_snapshot(features, entry, "observed_monetary_paise")
    buyers = int(features.observed_frequency.gt(0).sum())
    engaged = int(features.resolved_sessions.gt(0).sum())
    count = entry["customers"]
    tiles([("Eligible customers", f"{count:,}"),
           ("Recognized balance", rupees(entry["recognized_revenue_paise"])),
           ("Purchasers", f"{buyers:,}"),
           ("Resolved engagement", f"{engaged / count:.1%}" if count else "Unavailable")])
    st.caption(f"{count - buyers:,} customers had no qualifying orders. Digital coverage uses customers with at least one resolved session.")
    trend = pd.DataFrame([dict(cutoff=key[:10], **value) for key, value in sorted(snapshots.items())
                          if key <= cutoff])
    trend["new_entrants"] = trend.customers.diff()
    a, b = st.columns(2)
    with a:
        if "raw" in data:
            acquired = data["raw"].read("customers.csv", ("acquisition_ts",))
            acquired = acquired[acquired.acquisition_ts < cutoff]
            series = acquired.acquisition_ts.str[:7].value_counts().sort_index().rename_axis("month").reset_index(name="customers")
            bars(series, "month", "customers", "Customers by acquisition month", "overview-customers")
        else:
            bars(trend.dropna(subset=["new_entrants"]), "cutoff", "new_entrants",
                 "New entrants between observed cutoffs", "overview-customers")
    with b:
        line(as_chart_rupees(trend, "recognized_revenue_paise"), "cutoff", "revenue_inr",
             "Recognized revenue balance (INR)", "overview-revenue")
    st.subheader("Segment contribution")
    summary = m2.read("segment_summary.csv", where={"cutoff_utc": cutoff})
    if not summary.empty:
        if (integer_total(summary.recognized_revenue_paise) != entry["recognized_revenue_paise"]
                or integer_total(summary.customers) != count):
            raise ReportError("RFM summary differs from the verified snapshot.")
        lead = summary.sort_values("recognized_revenue_paise", ascending=False).iloc[0]
        st.write(f"**{lead.segment}** holds the largest recognized balance at this cutoff "
                 f"({rupees(lead.recognized_revenue_paise)} across {int(lead.customers):,} customers).")
        bars(as_chart_rupees(summary, "recognized_revenue_paise"), "segment", "revenue_inr",
             "Cumulative RFM balance by segment (INR)", "overview-segments")
    if "m5" in data:
        st.subheader("Retrospective model eligibility")
        st.caption(f"M5 reviewed evidence through {data['m5'].manifest['evaluation_cutoff'][:10]}. "
                   "This status describes the retrospective review, independently of the selected cutoff.")
        show(eligibility(data["m5"]))


def quality(data):
    st.markdown("The seeded generator creates fictional customers, orders, event streams and campaign "
                "exposures. Orders follow **created → settled → refunded** or **created → cancelled**. "
                "Settlements recognize net paise. Full refunds reverse that balance at their effective "
                "timestamp. Anonymous events retain their event-time identity after later linking.")
    if "m2" in data:
        m2 = data["m2"]
        snapshots = m2.manifest.get("snapshots", {})
        cutoff = choose_cutoff(snapshots, "quality-cutoff")
        if not cutoff:
            st.info("No feature snapshots are available for this M2 report.")
        else:
            frame = m2.read("customer_features.csv", where={"cutoff_utc": cutoff})
            validate_snapshot(frame, snapshots[cutoff], "observed_monetary_paise")
            tiles([("Customer rows", f"{len(frame):,}"),
                   ("Recognized balance", rupees(integer_total(frame.observed_monetary_paise))),
                   ("Reconciliation", "Matched")])
            missing = frame.isna().sum().rename_axis("feature").reset_index(name="missing")
            show(missing.assign(share=missing.missing / len(frame) if len(frame) else None)
                 .sort_values("missing", ascending=False))
            if "m6" in data and cutoff in data["m6"].manifest.get("snapshots", {}):
                ledger = data["m6"].manifest["snapshots"][cutoff]
                st.caption(f"M6 journal movement for this period was {rupees(ledger['period_journal_net_paise'])}. "
                           "The period movement and cumulative balance use distinct time scopes.")
            if "raw" in data:
                resolved, anonymous = digital_coverage(data["raw"], cutoff)
                tiles([("Resolved events before cutoff", f"{resolved:,}"),
                       ("Anonymous events before cutoff", f"{anonymous:,}")])
    if not required(data, "raw"):
        return
    raw = data["raw"]
    st.subheader("Source schema and sample")
    st.caption("Customers link to orders, campaigns and identity intervals. Orders link to status history. "
               "Digital events carry a session key and a nullable event-time customer key.")
    name = pick("Source table", RAW, key="quality-table")
    st.code(", ".join(RAW[name]), language=None)
    columns = st.multiselect("Sample columns", RAW[name], default=list(RAW[name]),
                             key=f"quality-columns-{name}")
    count = raw.manifest["tables"][name]["rows"]
    page_size = pick("Rows per page", (20, 50, 100), key="quality-page-size")
    page = st.number_input("Sample page", min_value=1, max_value=max(1, ceil(count / page_size)),
                           step=1, key=f"quality-page-{name}-{page_size}")
    st.caption(f"{count:,} source rows. Sample pages describe the full export.")
    if columns:
        show(raw.read(name, columns, offset=(page - 1) * page_size, limit=page_size))


def rfm(data):
    options = ([RFM_OPTIONS[0]] if "m2" in data else []) + (list(RFM_OPTIONS[1:]) if "m6" in data else [])
    mode = pick("Feature definition", options, key="rfm-definition")
    if mode is None:
        required(data, "m2")
        return
    filters = st.columns(2)
    rolling = mode != RFM_OPTIONS[0]
    if rolling:
        m6 = data["m6"]
        window = 90 if mode.startswith("90") else 180
        versions = [v for v, meta in m6.manifest["models"].items()
                    if v.startswith("rolling-rfm") and meta["window_days"] == window]
        if not versions:
            st.info("No rolling RFM calibration is available for this export.")
            return
        version = versions[0]
        meta = m6.manifest["models"][version]
        cutoffs = [stamp for stamp in m6.manifest.get("cutoffs", ())
                   if stamp >= meta["calibration_cutoff"]]
        with filters[0]:
            cutoff = choose_cutoff(cutoffs, f"rfm-cutoff-{window}")
        if not cutoff or cutoff not in m6.manifest.get("snapshots", {}):
            st.info("No rolling RFM snapshots are available at or after calibration.")
            return
        where = {"cutoff_utc": cutoff}
        features = m6.read("rolling_customer_features.csv",
                           (*M2_CORE, "complete_window", "cumulative_recognized_paise"),
                           where=where | {"window_days": window})
        history = m6.read("customer_segment_history.csv", (*M2_KEY, "segment_id"),
                          where=where | {"model_version": version}).rename(columns={"segment_id": "segment"})
        frame = features.merge(history, on=list(M2_KEY), validate="one_to_one")
        if len(frame) != len(features):
            raise ReportError("Rolling RFM history does not cover its feature snapshot.")
        validate_snapshot(frame, m6.manifest["snapshots"][cutoff], "cumulative_recognized_paise")
        st.caption(f"{window}-day settled-order lookback. Frozen from {meta['calibration_cutoff'][:10]}. "
                   f"{int(frame.complete_window.eq(True).sum()):,} customers have complete exposure.")
        st.caption("The heatmap uses observed recency and frequency. Segment contributions use rolling order value.")
    else:
        m2 = data["m2"]
        snapshots = m2.manifest.get("snapshots", {})
        with filters[0]:
            cutoff = choose_cutoff(snapshots, "rfm-cutoff")
        if not cutoff:
            st.info("No cumulative RFM snapshots are available for this M2 report.")
            return
        where = {"cutoff_utc": cutoff}
        scores = m2.read("rfm_scores.csv", where=where)
        labels = m2.read("rfm_segments.csv", where=where)
        frame = scores.merge(labels, on=list(M2_KEY), validate="one_to_one")
        validate_snapshot(frame, snapshots[cutoff], "observed_monetary_paise")
        st.caption("Cumulative M2 RFM uses frozen inclusive quintile cutpoints and ordered rules. "
                   "Zero-order customers receive zero scores. Higher recency scores indicate more recent purchases.")
    with filters[1]:
        segment = pick("Customer segment", ["All segments", *sorted(frame.segment.dropna().unique())],
                       key=f"rfm-segment-{mode}")
    filtered = frame if segment == "All segments" else frame[frame.segment == segment]
    grouped, heat = rfm_rollup(filtered, rolling=rolling)
    a, b = st.columns(2)
    with a:
        bars(grouped, "segment", "customers", "Segment population", "rfm-population")
    with b:
        bars(as_chart_rupees(grouped, "value_paise"), "segment", "revenue_inr",
             "Rolling order value (INR)" if rolling else "Recognized balance (INR)", "rfm-revenue")
    if filtered.empty:
        return
    columns = st.columns(3)
    for col, field, title in zip(columns, FEATURE_METRICS,
                                 ("Recency (days)", "Qualifying orders", "Order value (INR)"), strict=True):
        with col:
            values = filtered[field].dropna()
            if field.endswith("paise"):
                values = values.astype(float) / 100
            if values.empty:
                st.caption(f"{title} is undefined for this segment.")
            else:
                chart(px.histogram(x=values.to_numpy(), nbins=32, title=title,
                                   labels={"x": title}, color_discrete_sequence=PALETTE),
                      key=f"rfm-dist-{field}", height=280)
    if rolling:
        heatmap(heat, "recency_band", "order_band", "customers",
                "Recency in 15-day bins vs orders (10 includes higher counts)", "rfm-heatmap")
    else:
        heatmap(heat, "r_score", "f_score", "customers", "Recency score vs frequency score", "rfm-heatmap")


def customer(data):
    if not any(name in data for name in ("m2", "m3", "m6")):
        required(data, "m2")
        return
    default = ""
    if "raw" in data:
        example = data["raw"].read("customers.csv", ("customer_id",), limit=1)
        if len(example):
            default = str(example.iloc[0].customer_id)
    query = st.text_input("Synthetic customer ID", value=default, max_chars=64).strip()
    if not query:
        st.info("Enter a synthetic customer identifier from this export.")
        return
    where = {"customer_id": query}
    found = False
    if "m2" in data:
        m2 = data["m2"]
        features = m2.read("customer_features.csv", M2_CORE, where=where)
        labels = m2.read("rfm_segments.csv", where=where)
        if not features.empty:
            found = True
            st.subheader("Cumulative features and RFM history")
            show(features.merge(labels, on=list(M2_KEY), how="left", validate="one_to_one"))
    if "m6" in data:
        m6 = data["m6"]
        window = pick("Rolling lookback (days)", [90, 180], key="customer-window")
        rolling = m6.read("rolling_customer_features.csv", (*M2_CORE, "observed_days",
                          "complete_window", "new_since_previous_cutoff", "campaign_exposures"),
                          where=where | {"window_days": window})
        if not rolling.empty:
            found = True
            a, b = st.columns(2)
            with a:
                line(rolling, "cutoff_utc", "observed_frequency", "Rolling order frequency", "customer-orders")
            with b:
                line(rolling, "cutoff_utc", "resolved_sessions", "Rolling resolved sessions", "customer-sessions")
            show(rolling)
        st.subheader("Frozen model assignment history")
        history = history_after_calibration(m6.read("customer_segment_history.csv", where=where),
                                            m6.manifest["models"])
        if not history.empty:
            found = True
            versions = sorted(history.model_version.unique())
            version = pick("Model version", versions, key="customer-model")
            show(history[history.model_version == version])
        st.subheader("Descriptive migration signals")
        show(m6.read("behavioral_warning_signals.csv", where=where), "No warning signals for this customer.")
        st.caption("Warnings summarize observed changes. Assignment confidence is the mixture posterior.")
    if "m3" in data and st.toggle("Load M3 exploratory assignments"):
        with st.expander("M3 exploratory assignments"):
            m3 = data["m3"]
            assignments = m3.read("cluster_assignments.csv", where=where)
            runs = m3.read("model_metrics.csv", ("run_id", "train_cutoff"))
            if not assignments.empty:
                found = True
                assignments = assignments.merge(runs, on="run_id", validate="many_to_one")
                assignments = assignments[assignments.cutoff_utc >= assignments.train_cutoff]
                show(assignments.assign(cluster=assignments.cluster.replace({"-1": "noise", "-2": "unassigned"})))
    if not found:
        st.info("No observations found for this customer ID in the available reports.")
