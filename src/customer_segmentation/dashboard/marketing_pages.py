"""Marketing evidence and M5-powered statistical and economic planning."""
from dataclasses import asdict
import json

import pandas as pd
import streamlit as st

from customer_segmentation.dashboard.ui import as_chart_rupees, bars, eligibility, pick, required, show, tiles
from customer_segmentation.marketing_design import ExperimentDesign, Scenario


def opportunity_options(frame):
    return [f"{row.segment} | {row.opportunity.replace('_', ' ')}"
            + (f" | {row.category}" if pd.notna(row.category) else "")
            for row in frame.itertuples(index=False)]


def marketing(data):
    if not required(data, "m5"):
        return
    m5 = data["m5"]
    st.caption(f"Retrospective M5 review through {m5.manifest['evaluation_cutoff'][:10]} UTC. "
               "The report records synthetic audience rules and proposed tests.")
    show(eligibility(m5))
    comparison = m5.read("model_business_comparison.csv")
    model = pick("Segmentation model", comparison.model.tolist(), key="marketing-model")
    if not model:
        return
    profiles = m5.read("marketing_segment_profiles.csv", where={"model": model})
    show(comparison[comparison.model == model][["model", "eligibility", "customers",
         "targetable_customers", "interpretability", "targeting_limitations", "experiment_suitability"]])
    segment = pick("Customer segment", ["All segments", *profiles.segment.tolist()],
                   key=f"marketing-segment-{model}")
    selected = profiles if segment == "All segments" else profiles[profiles.segment == segment]
    tiles([("Customers", f"{int(selected.customers.sum()):,}"),
           ("Targetable after model filters", f"{int(selected.targetable_customers.sum()):,}")])
    bars(as_chart_rupees(selected, "recognized_revenue_paise"), "segment", "revenue_inr",
         "Recognized balance within this model (INR)", "marketing-revenue")
    show(selected[["segment", "behavioral_label", "customers", "population_share", "recognized_revenue_paise",
                   "revenue_share", "targetable_customers"]])
    detailed = pick("Profile detail", selected.segment.tolist(), key=f"marketing-detail-{model}")
    if detailed:
        row = selected[selected.segment.eq(detailed)].iloc[0]
        evidence = json.loads(row.behavioral_evidence)
        show(pd.DataFrame([dict(signal=key, segment_rate=value["observed"]["rate"],
                                benchmark_rate=value["benchmark"]["rate"], gap=value["gap"],
                                segment_denominator=value["observed"]["denominator"])
                           for key, value in evidence.items()]))
        with st.expander("Feature distributions, affinity and confidence"):
            st.json({"features": json.loads(row.feature_distributions),
                     "categories": json.loads(row.category_affinity),
                     "posterior_uncertainty": json.loads(row.posterior_uncertainty)
                     if isinstance(row.posterior_uncertainty, str) else None}, expanded=False)
    st.subheader("Eligible campaign audiences")
    opportunities = m5.read("segment_opportunities.csv", where={"model": model})
    if segment != "All segments":
        opportunities = opportunities[opportunities.segment == segment]
    st.warning("Audience counts are per opportunity. The same customer can qualify for several opportunities "
               "or appear under multiple models. The bundle has no audience membership export, so overlap "
               "cannot be quantified here. Use a concurrent control and resolve overlap before separate tests.")
    show(opportunities[["segment", "opportunity", "category", "eligible_customers", "audience_definition",
                        "intervention", "hypothesis", "primary_kpi", "model_eligibility",
                        "observed", "benchmark", "measurement_limitations"]])
    st.caption("Exposure records describe contacts. They provide no evidence of incremental response.")


def plan_calculations(audience, design, scenarios):
    per_arm = design.per_arm()
    status = ("Audience unavailable" if audience is None or audience == 0 else
              "Sample feasible" if audience >= 2 * per_arm else "Insufficient audience")
    values = [dict(case=label, **asdict(scenario), **scenario.simulate(audience))
              for label, scenario in scenarios.items()] if audience is not None else []
    return per_arm, status, values


def experiment(data):
    opportunities = (data["m5"].read("segment_opportunities.csv") if "m5" in data else pd.DataFrame())
    st.caption("Equal-arm binary power and order economics use the same M5 functions as the exported plans.")
    mode = pick("Audience source", ["M5 reported opportunity", "Hypothetical audience"]
                if not opportunities.empty else ["Hypothetical audience"], key="experiment-source")
    audience, kpi = None, "Assumed order conversion"
    if mode == "M5 reported opportunity":
        model = pick("Segmentation model", opportunities.model.unique(), key="experiment-model")
        scope = opportunities[opportunities.model.eq(model)].reset_index(drop=True)
        labels = opportunity_options(scope)
        index = pick("Opportunity", range(len(scope)), format_func=labels.__getitem__, key=f"experiment-opportunity-{model}")
        row = scope.iloc[index]
        audience, kpi = int(row.eligible_customers), row.primary_kpi
        st.caption(f"{row.model_eligibility}. The audience is conditional on the historical M5 rules and available identifiers.")
        if row.opportunity == "discount_optimization":
            st.info("Power uses binary settled purchase incidence as a proxy. Powering contribution "
                    "per randomized customer requires a separate variance estimate.")
    else:
        audience = int(st.number_input("Assumed audience size", min_value=0, max_value=10_000_000,
                                      value=5000, step=100, key="experiment-audience"))
    st.write(f"**Proposed primary endpoint** · {kpi}")
    if "session" in kpi:
        st.info("The power calculation targets resolved-session incidence. The economic cases require "
                "a separate assumption about incremental order conversions.")
    a, b, c, d = st.columns(4)
    baseline = a.number_input("Baseline response (%)", 0.1, 90.0, 5.0, .5) / 100
    mde = b.number_input("Absolute MDE (pp)", 0.1, 50.0, 2.0, .5) / 100
    alpha = c.number_input("Significance (%)", 0.1, 20.0, 5.0, .5) / 100
    power = d.number_input("Statistical power (%)", 50.0, 99.9, 80.0, 1.0) / 100
    try:
        design = ExperimentDesign(baseline=baseline, mde=mde, alpha=alpha, power=power)
    except ValueError as exc:
        st.error(str(exc))
        return
    per_arm, status, _ = plan_calculations(audience, design, {})
    tiles([("Required per arm", f"{per_arm:,}"), ("Required total", f"{per_arm * 2:,}"),
           ("Audience available", f"{audience:,}" if audience is not None else "Unknown"),
           ("Feasibility", status)])
    st.subheader("Hypothetical order economics")
    st.caption("All inputs below are assumptions. Incremental order response is distinct from the experiment endpoint when it measures engagement.")
    a, b, c, d = st.columns(4)
    contact = a.number_input("Contact cost (INR)", 0.0, 100_000.0, 10.0)
    incentive = b.number_input("Added incentive per treatment order (INR)", 0.0, 100_000.0, 0.0)
    order_value = c.number_input("Order value (INR)", 0.0, 1_000_000.0, 4000.0)
    margin = d.number_input("Contribution margin (%)", 0.0, 100.0, 30.0) / 100
    a, b, c, d = st.columns(4)
    base_order = a.number_input("Baseline order response (%)", 0.0, 100.0, 5.0) / 100
    low = b.number_input("Low incremental orders (pp)", -100.0, 100.0, 0.0) / 100
    base = c.number_input("Base incremental orders (pp)", -100.0, 100.0, 2.0) / 100
    high = d.number_input("High incremental orders (pp)", -100.0, 100.0, 4.0) / 100
    if not low <= base <= high:
        st.error("Order-response assumptions must increase from low to high.")
        return
    try:
        scenarios = {name: Scenario(lift, baseline_response=base_order,
                                    order_value_paise=round(order_value * 100),
                                    contribution_margin=margin,
                                    contact_cost_paise=round(contact * 100),
                                    incentive_cost_paise=round(incentive * 100))
                     for name, lift in zip(("Low", "Base", "High"), (low, base, high), strict=True)}
    except ValueError as exc:
        st.error(str(exc))
        return
    _, _, outcomes = plan_calculations(audience, design, scenarios)
    if outcomes:
        frame = pd.DataFrame(outcomes)
        frame["break_even_response_pp"] = frame.break_even_incremental_response.map(
            lambda amount: amount * 100 if pd.notna(amount) else None)
        for key in ("incremental_revenue_paise", "marketing_cost_paise", "contribution_after_costs_paise"):
            frame[key.replace("_paise", "_inr")] = frame[key] / 100
        show(frame[["case", "incremental_conversions", "incremental_revenue_inr", "marketing_cost_inr",
                    "contribution_after_costs_inr", "roi", "break_even_response_pp", "break_even_feasible"]])
        bars(frame, "case", "contribution_after_costs_inr", "Assumed contribution after costs (INR)",
             "experiment-scenario")
    st.caption("Scenarios are sensitivity calculations. Real contactability, outcome variance and causal lift are unverified.")
