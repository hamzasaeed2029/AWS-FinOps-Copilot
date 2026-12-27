
from ..detectors.cost_explorer import get_ec2_cost_by_instance_type
from ..pricing.ec2_pricing import fetch_ec2_od_hourly, fetch_ec2_ri_effective_hourly
from ..utils import clamp


def model_ri_opportunity(
    regions: list[str],
    cost_lookback_days: int,
    pricing_region: str,
    os_name: str,
    tenancy: str,
    capacitystatus: str,
    offering_class: str,
    term: str,
    payment: str,
    steady_state_fraction: float,
    savings_cap_percent: float,
):
    """
    Conservative RI what-if:

    - Look at EC2 spend by instance type
    - Evaluate OD vs RI effective pricing
    - Use a fixed pricing region (from .env)
    - Only steady-state fraction eligible
    - Discount capped for conservative modeling
    """

    cost_by_type = get_ec2_cost_by_instance_type(cost_lookback_days)
    top_types = sorted(cost_by_type.items(), key=lambda x: x[1], reverse=True)[:10]

    rows = []
    total_savings = 0.0

    for itype, spend in top_types:

        if not itype or spend <= 0:
            continue

        eligible = round(spend * float(steady_state_fraction), 2)

        best_discount = 0.0
        best_region = pricing_region
        best_od = 0.0
        best_ri = 0.0

        for region in regions:

            od = fetch_ec2_od_hourly(region, itype, os_name, tenancy, capacitystatus)

            ri = fetch_ec2_ri_effective_hourly(
                region,
                itype,
                os_name,
                tenancy,
                capacitystatus,
                offering_class,
                term,
                payment,
            )

            if od <= 0 or ri <= 0 or ri >= od:
                continue

            discount = (od - ri) / od

            if discount > best_discount:
                best_discount = discount
                best_region = pricing_region
                best_od = od
                best_ri = ri

        best_discount = clamp(best_discount, 0.0, float(savings_cap_percent))

        est_savings = round(eligible * best_discount, 2)

        if est_savings > 0:
            total_savings += est_savings

        rows.append(
            {
                "instance_type": itype,
                "lookback_spend": round(spend, 2),
                "eligible_spend": eligible,
                "best_region_for_pricing": pricing_region,
                "od_hourly": round(best_od, 5) if best_od else 0.0,
                "ri_effective_hourly": round(best_ri, 5) if best_ri else 0.0,
                "discount_percent": round(best_discount * 100.0, 1),
                "est_savings": est_savings,
                "risk": "Low",
                "confidence": 80.0 if best_discount > 0 else 50.0,
                "notes": "Conservative: eligible spend uses steady-state fraction and discount capped.",
            }
        )

    rows.sort(key=lambda r: r["est_savings"], reverse=True)

    return rows, round(total_savings, 2)
