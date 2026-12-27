from ..aws_clients import ce_client
from ..utils import get_time_period_last_n_days


def get_total_aws_cost(cost_lookback_days: int) -> float:
    ce = ce_client()
    tp = get_time_period_last_n_days(cost_lookback_days)

    resp = ce.get_cost_and_usage(
        TimePeriod=tp,
        Granularity="DAILY",
        Metrics=["UnblendedCost"],
    )

    total = 0.0
    for day in resp.get("ResultsByTime", []):
        total += float(day["Total"]["UnblendedCost"]["Amount"])
    return round(total, 2)


def get_daily_total_cost_series(cost_lookback_days: int) -> list[dict]:
    ce = ce_client()
    tp = get_time_period_last_n_days(cost_lookback_days)

    resp = ce.get_cost_and_usage(
        TimePeriod=tp,
        Granularity="DAILY",
        Metrics=["UnblendedCost"],
    )

    series = []
    for day in resp.get("ResultsByTime", []):
        d = day["TimePeriod"]["Start"]
        c = float(day["Total"]["UnblendedCost"]["Amount"])
        series.append({"date": d, "cost": round(c, 2)})

    return series


def get_ec2_cost_by_instance_type(cost_lookback_days: int) -> dict[str, float]:
    ce = ce_client()
    tp = get_time_period_last_n_days(cost_lookback_days)

    resp = ce.get_cost_and_usage(
        TimePeriod=tp,
        Granularity="DAILY",
        Metrics=["UnblendedCost"],
        Filter={
            "Dimensions": {
                "Key": "SERVICE",
                "Values": ["Amazon Elastic Compute Cloud - Compute"],
            }
        },
        GroupBy=[{"Type": "DIMENSION", "Key": "INSTANCE_TYPE"}],
    )

    cost_by_type: dict[str, float] = {}
    for day in resp.get("ResultsByTime", []):
        for g in day.get("Groups", []):
            itype = g["Keys"][0]
            amt = float(g["Metrics"]["UnblendedCost"]["Amount"])
            cost_by_type[itype] = cost_by_type.get(itype, 0.0) + amt

    if "NoInstanceType" in cost_by_type:
        del cost_by_type["NoInstanceType"]

    return {k: round(v, 2) for k, v in cost_by_type.items()}
