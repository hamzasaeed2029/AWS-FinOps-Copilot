from datetime import datetime, timedelta, timezone

from ..aws_clients import ec2_client, cw_client
from ..analytics.scoring import cpu_confidence
from ..utils import next_smaller_instance_type
from ..pricing.ec2_pricing import fetch_ec2_od_hourly


def scan_rightsize_ec2_multi_region(
    regions: list[str],
    days_window: int,
    cpu_idle_threshold: float,
    cpu_rightsize_threshold: float,
    os_name: str,
    tenancy: str,
    capacitystatus: str,
):
    rows = []
    total_savings = 0.0

    for region in regions:
        ec2 = ec2_client(region)
        paginator = ec2.get_paginator("describe_instances")

        for page in paginator.paginate(
            Filters=[{"Name": "instance-state-name", "Values": ["running"]}]
        ):
            for res in page.get("Reservations", []):
                for inst in res.get("Instances", []):
                    instance_id = inst.get("InstanceId")
                    instance_type = inst.get("InstanceType") or "Unknown"
                    tags = inst.get("Tags", []) or []

                    name = "unknown"
                    owner = "unknown"
                    for t in tags:
                        if t.get("Key") == "Name" and t.get("Value"):
                            name = t["Value"]
                        if t.get("Key") in ["Owner", "owner"] and t.get("Value"):
                            owner = t["Value"]

                    cw = cw_client(region)
                    end = datetime.now(timezone.utc)
                    start = end - timedelta(days=days_window)

                    resp = cw.get_metric_statistics(
                        Namespace="AWS/EC2",
                        MetricName="CPUUtilization",
                        Dimensions=[{"Name": "InstanceId", "Value": instance_id}],
                        StartTime=start,
                        EndTime=end,
                        Period=86400,
                        Statistics=["Average"],
                    )

                    dps = resp.get("Datapoints", []) or []
                    cpu_vals = [float(dp.get("Average", 0.0)) for dp in dps if "Average" in dp]
                    if not cpu_vals:
                        continue

                    cpu_avg = round(sum(cpu_vals) / len(cpu_vals), 2)

                    # Underutilized but not fully idle
                    if not (cpu_idle_threshold < cpu_avg < cpu_rightsize_threshold):
                        continue

                    recommended = next_smaller_instance_type(instance_type)
                    if not recommended:
                        continue

                    od_cur = fetch_ec2_od_hourly(region, instance_type, os_name, tenancy, capacitystatus)
                    od_new = fetch_ec2_od_hourly(region, recommended, os_name, tenancy, capacitystatus)

                    # Conservative fallback if pricing not available
                    if od_cur <= 0 or od_new <= 0 or od_new >= od_cur:
                        est_savings = 0.0
                    else:
                        est_savings = round((od_cur - od_new) * 730.0, 2)

                    conf = cpu_confidence(days_window, len(cpu_vals), cpu_vals)

                    if est_savings > 0:
                        total_savings += est_savings

                    rows.append({
                        "region": region,
                        "instance_id": instance_id,
                        "instance_type": instance_type,
                        "recommended_type": recommended,
                        "cpu_avg": cpu_avg,
                        "od_hourly_current": round(od_cur, 5) if od_cur else 0.0,
                        "od_hourly_recommended": round(od_new, 5) if od_new else 0.0,
                        "est_savings": est_savings,
                        "name": name,
                        "owner": owner,
                        "risk": "Medium",
                        "confidence": conf,
                        "recommended_action": "Resize after performance validation",
                    })

    rows.sort(key=lambda r: r["est_savings"], reverse=True)
    return rows, round(total_savings, 2)
