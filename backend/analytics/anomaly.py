from ..utils import mean, stddev


def detect_cost_anomalies(daily_series: list[dict]):
    # daily_series: [{"date":"YYYY-MM-DD","cost":float}, ...]
    costs = [x["cost"] for x in daily_series]
    m = mean(costs)
    sd = stddev(costs)
    threshold = m + 2.0 * sd

    anomalies = []
    for x in daily_series:
        if sd > 0 and x["cost"] > threshold:
            anomalies.append({
                "date": x["date"],
                "cost": x["cost"],
                "baseline": round(m, 2),
                "delta": round(x["cost"] - m, 2),
                "delta_pct": round(((x["cost"] - m) / m) * 100.0, 1) if m > 0 else 0.0,
            })

    anomalies.sort(key=lambda a: a["cost"], reverse=True)
    return {
        "mean": round(m, 2),
        "stddev": round(sd, 2),
        "threshold": round(threshold, 2),
        "anomalies": anomalies[:5],
    }
