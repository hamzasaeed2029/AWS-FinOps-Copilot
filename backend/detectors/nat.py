from datetime import datetime, timedelta, timezone

from ..aws_clients import ec2_client, cw_client
from ..pricing.nat_pricing import fetch_nat_hourly


def scan_inactive_nat_gateways(regions: list[str], lookback_days: int):
    rows = []
    total_savings = 0.0

    for region in regions:
        ec2 = ec2_client(region)
        cw = cw_client(region)

        hourly = fetch_nat_hourly(region)
        if hourly <= 0:
            # If pricing fails, we still detect but savings = 0
            hourly = 0.0

        resp = ec2.describe_nat_gateways()

        end = datetime.now(timezone.utc)
        start = end - timedelta(days=lookback_days)

        for nat in resp.get("NatGateways", []) or []:
            nat_id = nat.get("NatGatewayId")
            state = nat.get("State", "")

            if state not in ["available", "pending"]:
                continue

            metrics = cw.get_metric_statistics(
                Namespace="AWS/NATGateway",
                MetricName="BytesOutToDestination",
                Dimensions=[{"Name": "NatGatewayId", "Value": nat_id}],
                StartTime=start,
                EndTime=end,
                Period=86400,
                Statistics=["Sum"],
            )

            total_bytes = 0.0
            for dp in metrics.get("Datapoints", []) or []:
                total_bytes += float(dp.get("Sum", 0.0))

            if total_bytes == 0.0:
                monthly = round(hourly * 730.0, 2) if hourly > 0 else 0.0
                total_savings += monthly

                rows.append({
                    "region": region,
                    "nat_id": nat_id,
                    "hourly_price": round(hourly, 5),
                    "bytes_out_sum": 0,
                    "est_savings": monthly,
                    "risk": "Medium",
                    "confidence": 95.0,
                    "recommended_action": "Validate egress requirement; delete or centralize egress",
                })

    rows.sort(key=lambda r: r["est_savings"], reverse=True)
    return rows, round(total_savings, 2)
