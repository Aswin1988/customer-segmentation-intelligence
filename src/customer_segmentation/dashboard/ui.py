"""Presentation primitives for the analytics dashboard."""
from html import escape

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

PALETTE = ["#087e72", "#3e63a8", "#c87931", "#a74d78", "#6a6a9c", "#4a8a49", "#596873"]
STYLE = """
<style>
.block-container {max-width: 1310px; padding-top: 2.4rem; padding-bottom: 4rem;}
[data-testid="stSidebar"] {border-right: 1px solid #d8e4e1;}
[data-testid="stSidebar"] [role="radiogroup"] {gap: .22rem;}
[data-testid="stSidebar"] label {font-size: .92rem;}
[data-testid="stMetric"] {background:#fff;border:1px solid #dce6e5;border-radius:14px;
 padding:0.85rem 1rem;min-height:104px;box-shadow:0 3px 12px #14332d08;}
[data-testid="stMetricValue"] {font-size:clamp(1.0rem, 1.45vw, 1.55rem);}
[data-testid="stMetricValue"] > div {overflow-wrap:anywhere; white-space:normal;}
[data-testid="stMetricLabel"] p {color:#415d62;font-size:.82rem;font-weight:600;}
.csi-header {background:linear-gradient(115deg,#0b373c,#0a554d 85%);
 border-radius:18px;padding:1.65rem 1.9rem;margin:0 0 1.25rem;color:#fff;}
.csi-header h1 {color:#fff;font-size:clamp(1.8rem,4vw,3.1rem);line-height:1.08;
 margin:0;padding:0;letter-spacing:-.038em;}
.csi-header p {color:#d9efea;margin:.65rem 0 0;max-width:70ch;font-size:.95rem;}
.csi-brand {font-weight:750;color:#174a4a;letter-spacing:-.02em;font-size:1.25rem;}
@media(max-width:700px) {.block-container {padding-top:3.75rem;}
 .csi-header {padding:1.2rem;} [data-testid="stMetric"] {padding:.55rem;}}
</style>
"""


def heading(title, description):
    st.markdown(f'<section class="csi-header"><h1>{escape(title)}</h1>'
                f'<p>{escape(description)}</p></section>', unsafe_allow_html=True)


def rupees(paise):
    # Integer arithmetic through the currency formatting boundary.
    value = int(paise)
    whole, cents = divmod(abs(value), 100)
    sign = "-" if value < 0 else ""
    return f"{sign}\u20b9{whole:,}.{cents:02d}"


def tiles(values):
    for col, (label, value) in zip(st.columns(len(values)), values, strict=True):
        col.metric(label, value)


def pick(label, options, *, latest=False, key=None, format_func=str):
    options = list(options)
    if not options:
        return None
    return st.selectbox(label, options, index=len(options) - 1 if latest else 0,
                        key=key, format_func=format_func)


def show(frame, message="No records for this selection."):
    if frame.empty:
        st.info(message)
    else:
        st.dataframe(frame, hide_index=True, width="stretch")


def chart(fig, *, key, height=350):
    fig.update_layout(template="plotly_white", height=height, paper_bgcolor="#ffffff",
                      plot_bgcolor="#ffffff", margin=dict(l=25, r=24, t=46, b=36),
                      font=dict(color="#17353a"), colorway=PALETTE,
                      legend_title_text="", hoverlabel=dict(namelength=-1))
    fig.update_xaxes(gridcolor="#edf2f1")
    fig.update_yaxes(gridcolor="#edf2f1")
    st.plotly_chart(fig, width="stretch", key=key,
                    config={"displaylogo": False, "responsive": True})


def bars(frame, x, y, title, key, *, color=None):
    if frame.empty:
        st.info("No records for this chart.")
        return
    chart(px.bar(frame, x=x, y=y, color=color, title=title,
                 color_discrete_sequence=PALETTE), key=key)


def line(frame, x, y, title, key, *, color=None):
    if frame.empty:
        st.info("No records for this chart.")
        return
    chart(px.line(frame, x=x, y=y, color=color, title=title, markers=True,
                  color_discrete_sequence=PALETTE), key=key)


def heatmap(frame, origin, target, value, title, key):
    if frame.empty:
        st.info("No cells are available for this scope.")
        return
    matrix = frame.pivot(index=origin, columns=target, values=value)
    fig = go.Figure(go.Heatmap(z=matrix.to_numpy(dtype=float, na_value=float("nan")),
                              x=[str(v) for v in matrix.columns],
                              y=[str(v) for v in matrix.index],
                              colorscale=[[0, "#edf6f3"], [.55, "#4aa89b"], [1, "#075852"]],
                              texttemplate="%{z:.2f}" if "probability" in value else "%{z:,.0f}",
                              hoverongaps=False))
    fig.update_layout(title=title, xaxis_title=target.replace("_", " "),
                      yaxis_title=origin.replace("_", " "))
    chart(fig, key=key, height=430)


def sankey(frame):
    links = frame[frame["customers"] > 0]
    if links.empty:
        st.info("No customer flows in this cutoff pair.")
        return
    left, right = list(dict.fromkeys(links.from_segment)), list(dict.fromkeys(links.to_segment))
    fig = go.Figure(go.Sankey(
        arrangement="snap",
        node=dict(label=[f"Prior | {x}" for x in left] + [f"Current | {x}" for x in right],
                  pad=18, thickness=18,
                  color=[PALETTE[i % len(PALETTE)] for i in range(len(left))]
                  + [PALETTE[i % len(PALETTE)] for i in range(len(right))]),
        link=dict(source=[left.index(x) for x in links.from_segment],
                  target=[len(left) + right.index(x) for x in links.to_segment],
                  value=links.customers.tolist()),
    ))
    fig.update_layout(title="Customer flows across the selected monthly pair")
    chart(fig, key="migration-sankey", height=460)


def as_chart_rupees(frame, field):
    return frame.assign(revenue_inr=frame[field].astype(float) / 100)


def required(data, *names):
    missing = [name.upper() for name in names if name not in data]
    if missing:
        st.info(f"Add matching {', '.join(missing)} reports to enable this view.")
        return False
    return True


def choose_cutoff(snapshots, key):
    return pick("Historical cutoff (UTC)", sorted(snapshots), latest=True, key=key,
                format_func=lambda value: value[:10])


def eligibility(bundle):
    document = bundle.read_json("model_eligibility.json")
    rows = []
    for model, gate in document["models"].items():
        failures = [f"{item.get('check', '')} {item.get('reason', '')}".strip()
                    for item in gate.get("failures", [])]
        rows.append(dict(model=model, status=gate["status"],
                         screen_findings=" | ".join(failures)))
    return pd.DataFrame(rows)
