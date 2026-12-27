from datetime import datetime, timedelta, timezone

from ..aws_clients import ec2_client, cw_client
from ..analytics.scoring import cpu_confidence
from .cost_explorer import get_ec2_cost_by_instance_type


def _get_running_instances(regions: list[str]):
    instances = []
    running_count_by_type: dict[str, int] = {}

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

                    instances.append(
                        {
                            "region": region,
                            "instance_id": instance_id,
                            "instance_type": instance_type,
                            "name": name,
                            "owner": owner,
                        }
                    )

                    running_count_by_type[instance_type] = (
                        running_count_by_type.get(instance_type, 0) + 1
                    )

    return instances, running_count_by_type


def _avg_cpu_percent(region: str, instance_id: str, days: int):
    cw = cw_client(region)
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)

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
    values = [float(dp["Average"]) for dp in dps if dp.get("Average") is not None]

    if not values:
        return 0.0, 0, []

    avg = sum(values) / len(values)
    return round(avg, 2), len(values), values


def scan_idle_ec2_instances_multi_region(
    regions: list[str],
    days_idle: int,
    cpu_avg_max: float,
    cost_lookback_days: int,
):
    instances, running_count_by_type = _get_running_instances(regions)

    cost_by_type = get_ec2_cost_by_instance_type(cost_lookback_days)

    avg_cost_per_instance_type: dict[str, float] = {}
    for itype, spend in cost_by_type.items():
        denom = max(1, running_count_by_type.get(itype, 0))
        avg_cost_per_instance_type[itype] = round(spend / denom, 2)

    rows = []
    total_savings = 0.0

    for inst in instances:
        region = inst["region"]
        instance_id = inst["instance_id"]
        instance_type = inst["instance_type"]

        cpu_avg, dp_count, cpu_vals = _avg_cpu_percent(region, instance_id, days_idle)
        if not dp_count:
            continue
        conf = cpu_confidence(days_idle, dp_count, cpu_vals)

        if cpu_avg < cpu_avg_max:
            est_cost = float(avg_cost_per_instance_type.get(instance_type, 0.0))
            total_savings += est_cost

            rows.append(
                {
                    "region": region,
                    "instance_id": instance_id,
                    "instance_type": instance_type,
                    "name": inst["name"],
                    "owner": inst["owner"],
                    "cpu_avg": cpu_avg,
                    "datapoints": dp_count,
                    "est_savings": round(est_cost, 2),  # allocated spend estimate
                    "risk": "Medium",
                    "confidence": conf,
                    "recommended_action": "Stop for validation, then terminate if safe",
                }
            )

    rows.sort(key=lambda r: r["est_savings"], reverse=True)
    top_types = sorted(cost_by_type.items(), key=lambda x: x[1], reverse=True)[:3]
    return rows, round(total_savings, 2), top_types
