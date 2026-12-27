from datetime import datetime, timedelta, timezone

from ..aws_clients import ec2_client, cw_client
from ..pricing.ec2_pricing import fetch_ec2_od_hourly


def _extract_tag(tags: list[dict], key: str) -> str | None:
    for t in tags or []:
        if t.get("Key") == key and t.get("Value"):
            return t["Value"]
    return None


def _get_eks_identity(tags: list[dict]):
    # EKS managed node groups typically set:
    # eks:cluster-name, eks:nodegroup-name (or eks:nodegroup)
    cluster = _extract_tag(tags, "eks:cluster-name")
    nodegroup = _extract_tag(tags, "eks:nodegroup-name") or _extract_tag(tags, "eks:nodegroup")

    # Fallback: find any kubernetes.io/cluster/<name> = owned/shared
    if not cluster:
        for t in tags or []:
            k = t.get("Key", "")
            if k.startswith("kubernetes.io/cluster/") and t.get("Value"):
                cluster = k.split("/", 1)[1]
                break

    return cluster or "unknown", nodegroup or "unknown"


def _avg_cpu(region: str, instance_id: str, days: int):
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
    vals = [float(dp.get("Average", 0.0)) for dp in dps if "Average" in dp]
    if not vals:
        return None
    return sum(vals) / len(vals)


def scan_eks_nodegroups(
    regions: list[str],
    days_window: int,
    cpu_idle_threshold: float,
    cpu_rightsize_threshold: float,
    os_name: str,
    tenancy: str,
    capacitystatus: str,
):
    """
    Aggregates EC2 instances that look like EKS worker nodes into nodegroups:
      (region, cluster, nodegroup, instance_type)

    Conservative:
      - CPU only (no memory unless ContainerInsights exists)
      - Savings:
          * Idle % -> "scale down node count" suggestion
          * Rightsize % -> "consider smaller instance type" suggestion
      - Estimated spend uses OD pricing * 730 * node_count (best effort)
    """
    groups = {}  # key -> stats dict

    for region in regions:
        ec2 = ec2_client(region)
        paginator = ec2.get_paginator("describe_instances")

        for page in paginator.paginate(
            Filters=[{"Name": "instance-state-name", "Values": ["running"]}]
        ):
            for res in page.get("Reservations", []) or []:
                for inst in res.get("Instances", []) or []:
                    tags = inst.get("Tags", []) or []

                    cluster, nodegroup = _get_eks_identity(tags)
                    if cluster == "unknown" and nodegroup == "unknown":
                        # not an EKS node
                        continue

                    instance_id = inst.get("InstanceId")
                    instance_type = inst.get("InstanceType") or "unknown"

                    cpu = _avg_cpu(region, instance_id, days_window)
                    if cpu is None:
                        continue

                    key = (region, cluster, nodegroup, instance_type)
                    s = groups.get(key)
                    if not s:
                        s = {
                            "region": region,
                            "cluster": cluster,
                            "nodegroup": nodegroup,
                            "instance_type": instance_type,
                            "node_count": 0,
                            "cpu_sum": 0.0,
                            "idle_nodes": 0,
                            "rightsize_nodes": 0,
                            "sample_instances": [],
                        }
                        groups[key] = s

                    s["node_count"] += 1
                    s["cpu_sum"] += float(cpu)

                    if cpu < cpu_idle_threshold:
                        s["idle_nodes"] += 1
                    elif cpu < cpu_rightsize_threshold:
                        s["rightsize_nodes"] += 1

                    if len(s["sample_instances"]) < 3:
                        s["sample_instances"].append(instance_id)

    rows = []
    for _, s in groups.items():
        n = max(1, s["node_count"])
        avg_cpu = round(s["cpu_sum"] / n, 2)

        idle_pct = round((s["idle_nodes"] / n) * 100.0, 1)
        right_pct = round((s["rightsize_nodes"] / n) * 100.0, 1)

        od = fetch_ec2_od_hourly(
            s["region"], s["instance_type"], os_name, tenancy, capacitystatus
        )
        est_monthly_spend = round(od * 730.0 * n, 2) if od > 0 else 0.0

        recommendation = "Monitor"
        risk = "Medium"
        if idle_pct >= 30.0:
            recommendation = "Scale down node count (idle capacity detected)"
            risk = "Medium"
        if right_pct >= 30.0:
            # Both can be true; prefer scale-down as first lever when idle also high
            if idle_pct < 30.0:
                recommendation = "Consider smaller instance type for nodegroup (rightsizing)"
                risk = "Medium"

        rows.append({
            "region": s["region"],
            "cluster": s["cluster"],
            "nodegroup": s["nodegroup"],
            "instance_type": s["instance_type"],
            "node_count": n,
            "avg_cpu": avg_cpu,
            "idle_nodes": s["idle_nodes"],
            "idle_pct": idle_pct,
            "rightsize_nodes": s["rightsize_nodes"],
            "rightsize_pct": right_pct,
            "od_hourly": round(od, 5) if od else 0.0,
            "est_monthly_spend": est_monthly_spend,
            "recommended_action": recommendation,
            "risk": risk,
            "evidence_instances": ", ".join(s["sample_instances"]),
            "confidence": 85.0,
        })

    # Sort: highest spend first so execs see impact
    rows.sort(key=lambda r: r["est_monthly_spend"], reverse=True)
    return rows
