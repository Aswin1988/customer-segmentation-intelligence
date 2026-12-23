"""Aggregate and reconcile exact-paise report views."""
import pandas as pd
import streamlit as st

from customer_segmentation.dashboard.data import ReportError

BRIDGE_MONEY = ("opening_recognized_paise", "period_settled_paise", "period_refunded_paise",
                "period_journal_net_paise", "exit_balance_removed_paise", "closing_recognized_paise")


def integer_total(series):
    if series.isna().any():
        raise ReportError(f"Missing exact value for {series.name}.")
    return sum(int(value) for value in series)


def validate_snapshot(frame, entry, value):
    keys = frame["customer_id"]
    if (len(frame) != entry["customers"] or keys.isna().any() or keys.duplicated().any()
            or integer_total(frame[value]) != entry["recognized_revenue_paise"]):
        raise ReportError("Snapshot customer or integer-paise balance reconciliation failed.")


def reconcile_bridge(frame):
    for row in frame.itertuples(index=False):
        opening, settled, refunded, net, removed, closing = (
            getattr(row, column) for column in BRIDGE_MONEY
        )
        if (any(pd.isna(v) for v in (opening, settled, refunded, net, removed, closing))
                or int(settled) - int(refunded) != int(net)
                or int(opening) + int(net) - int(removed) != int(closing)):
            raise ReportError("Revenue bridge failed integer-paise reconciliation.")
    return {column: integer_total(frame[column]) for column in BRIDGE_MONEY}


def history_after_calibration(frame, models):
    if frame.empty:
        return frame
    calibrations = frame.model_version.map({name: model["calibration_cutoff"]
                                            for name, model in models.items()})
    if calibrations.isna().any():
        raise ReportError("History refers to an undeclared model version.")
    return frame[frame.cutoff_utc >= calibrations]


def transition_slice(frame, segment=None):
    if not segment or frame.empty:
        return frame
    return frame[(frame.from_segment == segment) | (frame.to_segment == segment)]


@st.cache_data(show_spinner=False, max_entries=32)
def rfm_rollup(frame, *, rolling):
    grouped = frame.groupby("segment", observed=True).agg(
        customers=("customer_id", "count"), value_paise=("observed_monetary_paise", "sum"),
    ).reset_index()
    if not rolling:
        heat = frame.groupby(["r_score", "f_score"]).size().reset_index(name="customers")
    else:
        heat = frame.dropna(subset=["observed_recency_days"]).assign(
            recency_band=lambda df: (df.observed_recency_days // 15 * 15).astype(int),
            order_band=lambda df: df.observed_frequency.clip(upper=10),
        )
        heat = heat.groupby(["recency_band", "order_band"]).size().reset_index(name="customers")
    return grouped, heat
