"""Navigation and local dataset catalog for the M7 application."""
import json
import os
from pathlib import Path
import re

import streamlit as st

from customer_segmentation.dashboard.customer_pages import customer, executive, quality, rfm
from customer_segmentation.dashboard.data import ROOT, ReportError, open_dataset
from customer_segmentation.dashboard.marketing_pages import experiment, marketing
from customer_segmentation.dashboard.model_pages import evaluation, machine_learning, migration
from customer_segmentation.dashboard.ui import STYLE, heading

URL = "https://github.com/Aswin1988/customer-segmentation-intelligence"
_PATH_PATTERN = re.compile(r"(?:[A-Za-z]:\\[^\s'\"]+|[A-Za-z]:/[^\s'\"]+|(?:/[A-Za-z0-9._-]+){2,})")


def public_error(exc):
    if isinstance(exc, ReportError):
        return _PATH_PATTERN.sub("<path>", str(exc))
    return "An unexpected data or file error prevented rendering this report."


def methodology(_data):
    st.markdown("""
### Architecture

The synthetic generator and lifecycle validation feed M2 cumulative RFM, M3 clustering,
M4 stability and temporal evidence, M5 marketing intelligence, and M6 rolling migration.
The dashboard reads these outputs through verified manifests and cached, projected CSV
slices. The experiment planner calls M5 directly.

### Measures and timing

- **Recognized balance:** net paise of orders settled immediately before the selected UTC
  cutoff. Period net movement is settlement value minus refund value during the interval.
- **Rolling features:** activity inside the half-open 90- or 180-day interval bounded by
  acquisition and export start. Models fit on their declared calibration snapshot.
- **RFM:** recency, frequency and monetary value are scored with fixed cutpoints.
  Rolling and cumulative rules use different observation histories.
- **Model evaluation:** silhouette estimates separation, Davies-Bouldin summarizes
  between/within-cluster separation and Calinski-Harabasz compares between-cluster
  and within-cluster dispersion. ARI evaluates partition agreement adjusted for chance.
- **Experiments:** M5 estimates equal-arm binary sample size with a two-sided normal
  approximation. Break-even order response compares contact and incentive cost to
  incremental contribution under explicit assumptions.

### Interpretation limits

Identity is resolved using links available at event time. Cumulative model eligibility
was evaluated retrospectively. Component IDs are local to a version. Migration warnings
describe observed changes. Synthetic contact exposure, proposed interventions and
hypothetical response rates provide no evidence of incremental effects.

### Reproduce or launch the demo

A bounded 100-customer synthetic demo is packaged at `deployment/demo-bundle/` so the
dashboard launches directly on a clean checkout without running training at startup.

```shell
uv sync --locked
uv run --locked streamlit run app/streamlit_app.py
```

To rebuild a fresh local copy into `reports/dashboard-demo/`:

```shell
uv run --locked python -m customer_segmentation.dashboard_demo
```
""")
    st.link_button("GitHub repository", URL)


PAGES = {
    "Executive Overview": (executive, "Review customer activity, revenue and retrospective model evidence."),
    "Data Explorer and Quality": (quality, "Inspect export provenance, identity coverage and recognized revenue."),
    "RFM Segmentation": (rfm, "Explore purchase behavior across cumulative and rolling RFM definitions."),
    "Machine Learning Segmentation": (machine_learning, "Compare model runs, assignments and feature-space separation."),
    "Model Evaluation": (evaluation, "Review stability, temporal evidence, drift and candidate eligibility."),
    "Customer Migration": (migration, "Follow monthly segment transitions and reconcile recognized revenue."),
    "Marketing Intelligence": (marketing, "Review segment behavior, audience evidence and proposed interventions."),
    "Experiment Planner": (experiment, "Test sample feasibility and explore hypothetical order economics."),
    "Customer Explorer": (customer, "Trace one synthetic customer's features, assignments and observed signals."),
    "Methodology and Documentation": (methodology, "Find definitions, modeling assumptions and reproduction commands."),
}


def catalog():
    registered = os.getenv("CSI_DASHBOARD_CONFIG")
    if registered:
        path = Path(registered).resolve()
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(config, dict) or not config:
                raise ValueError("expected a nonempty dataset mapping")
            return {label: {kind: path.parent / value for kind, value in mapping.items()}
                    for label, mapping in config.items()}
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            raise ReportError(f"Invalid dataset catalog {path.name}.") from exc
    packaged = ROOT / "deployment/demo-bundle"
    demo = packaged if packaged.is_dir() else ROOT / "reports/dashboard-demo"
    return {
        "Synthetic demo (100)": {kind: demo / kind for kind in ("raw", "m2", "m3", "m4", "m5", "m6")},
        "Benchmark fixture (100)": {
            "raw": ROOT / "data/synthetic/m11-final-fixture",
            "m2": ROOT / "data/processed/m2-demo-fixture",
            "m3": ROOT / "reports/m3-fixture-verified",
            "m4": ROOT / "reports/m4-measured-fixture",
            "m5": ROOT / "reports/m5-review-fixture",
            "m6": ROOT / "reports/m6-benchmark-fixture",
        },
        "Full benchmark (20,000)": {
            "raw": ROOT / "data/synthetic/m11-final-full",
            "m2": ROOT / "data/processed/m2-demo-full",
            "m3": ROOT / "reports/m3-full",
            "m4": ROOT / "reports/m4-measured-full",
            "m5": ROOT / "reports/m5-review-full",
            "m6": ROOT / "reports/m6-benchmark-full",
        },
    }


def main():
    st.set_page_config(page_title="Customer Intelligence", page_icon="📊", layout="wide")
    st.markdown(STYLE, unsafe_allow_html=True)
    with st.sidebar:
        st.markdown('<div class="csi-brand">Customer Intelligence</div>', unsafe_allow_html=True)
        st.caption("Fictional synthetic analytics workspace — no real customer data, PII, or causal claims.")
        page = st.radio("Dashboard page", list(PAGES), key="dashboard-page", label_visibility="collapsed")
        try:
            choices = catalog()
        except ReportError as exc:
            st.error(public_error(exc))
            return
        dataset = st.selectbox("Dataset", list(choices), key="dashboard-dataset")
    render, description = PAGES[page]
    heading(page, description)
    try:
        data = open_dataset(choices[dataset]) if render != methodology else {}
        if not data and render not in (methodology, experiment):
            st.info("No report bundles are available for this dataset. Build the bounded "
                    "100-customer demo, or configure pre-built verified artifacts via "
                    "CSI_DASHBOARD_CONFIG, then reload this page.")
            st.code("uv run --locked python -m customer_segmentation.dashboard_demo", language="shell")
            return
        render(data)
    except (ReportError, KeyError, ValueError, TypeError, OSError) as exc:
        st.error(f"Unable to render this report: {public_error(exc)}")
