"""Read-only inventory of managed EKS node groups and other Auto Scaling groups."""

import math
from datetime import datetime, timedelta, timezone
from statistics import fmean

import boto3
from botocore.exceptions import BotoCoreError, ClientError


AWS_ERRORS = (BotoCoreError, ClientError)


def _failure(errors, context, exc):
    code = type(exc).__name__
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", code)
    errors.append(f"{context}: {code}")


def _client(service, region, errors):
    try:
        return boto3.client(service, region_name=region)
    except AWS_ERRORS as exc:
        _failure(errors, f"{region} {service}", exc)
        return None


def _items(client, operation, key, context, errors, **params):
    if client is None:
        return
    try:
        for page in client.get_paginator(operation).paginate(**params):
            yield from page.get(key, [])
    except AWS_ERRORS as exc:
        _failure(errors, f"{context} {operation}", exc)


def _managed_groups(eks, region, errors):
    for cluster in _items(eks, "list_clusters", "clusters", region, errors):
        for name in _items(eks, "list_nodegroups", "nodegroups",
                           f"{region} {cluster}", errors, clusterName=cluster):
            context = f"{region} {cluster}/{name}"
            try:
                group = eks.describe_nodegroup(clusterName=cluster, nodegroupName=name)["nodegroup"]
            except AWS_ERRORS as exc:
                _failure(errors, f"{context} describe_nodegroup", exc)
                group = {}
            refs = group.get("resources", {}).get("autoScalingGroups", [])
            names = sorted({ref["name"] for ref in refs if ref.get("name")})
            if group and not names:
                errors.append(f"{context}: no backing ASG reported")
            scaling = group.get("scalingConfig", {})
            yield cluster, name, names, scaling.get("minSize"), scaling.get("desiredSize")


def _cpu(cw, instance, start, end):
    """Count each complete UTC hour once, even for duplicate or unordered points."""
    samples = {}
    while start < end:
        # GetMetricStatistics allows at most 1,440 points per call.
        stop = min(start + timedelta(hours=1440), end)
        result = cw.get_metric_statistics(
            Namespace="AWS/EC2", MetricName="CPUUtilization",
            Dimensions=[{"Name": "InstanceId", "Value": instance}],
            StartTime=start, EndTime=stop, Period=3600, Statistics=["Average"],
        )
        for point in result.get("Datapoints", []):
            stamp, value = point.get("Timestamp"), point.get("Average")
            if stamp is not None and start <= stamp < stop and value is not None and 0 <= value <= 100:
                samples[stamp.replace(minute=0, second=0, microsecond=0)] = value
        start = stop
    return sorted(samples.values())


def _row(region, cluster, name, names, minimum, desired, ids, complete,
         metrics, hours, threshold):
    averages, peaks, low = [], [], []
    observed = 0
    for instance in ids:
        values = metrics[instance]
        observed += len(values)
        if len(values) * 10 < hours * 9:
            continue
        avg = fmean(values)
        averages.append(avg)
        peaks.append(values[math.ceil(0.95 * len(values)) - 1])
        if avg < threshold:
            low.append(instance)

    count = len(ids)
    if not complete:
        advice = "Incomplete inventory; verify membership"
    elif not count:
        advice = "No nodes"
    elif len(averages) < count:
        advice = "Insufficient CPU coverage"
    elif minimum is None or desired is None:
        advice = "Capacity unknown"
    elif desired <= minimum:
        advice = "At or below minimum"
    elif count == 1 or desired == 1:
        advice = "Hold: only one current or desired node"
    elif len(low) == count and max(peaks) < 40:
        advice = "Review scale-in; verify workload and availability first"
    else:
        advice = "Monitor"

    if count and minimum == 0 and (count == 1 or desired == 1):
        advice = f"Scale-to-zero risk: losing the last node may interrupt service. {advice}"

    return {
        "Region": region,
        "Type": "EKS managed" if cluster else "ASG" if complete else "ASG (EKS ownership unknown)",
        "Cluster": cluster or "—",
        "Node group": name or "—",
        "Auto Scaling groups": ", ".join(names) or "Unknown",
        "Minimum": str(minimum) if minimum is not None else "Unknown",
        "Desired": str(desired) if desired is not None else "Unknown",
        "Nodes": str(count) if complete or not cluster else f"{count} known",
        "Instance IDs": ", ".join(ids) or "—",
        f"Nodes under {threshold:g}%": f"{len(low)} ({', '.join(low)})" if low else "0" if averages else "—",
        "CPU average": f"{fmean(averages):.2f}%" if averages else "—",
        "CPU p95 (highest node)": f"{max(peaks):.2f}%" if peaks else "—",
        "Coverage": f"{len(averages)}/{count} nodes ≥90%; {observed}/{hours * count} hours",
        "Advisory": advice,
    }


def scan_groups(regions, days=5, threshold=15, *,
                asg_reviews: dict[tuple[str, str], str] | None = None) -> tuple[
    list[dict[str, str]], set[tuple[str, str]], list[str]
]:
    """Return display rows, confirmed regional members and nonfatal discovery errors.

    CPU summaries use only nodes with >=90% of expected hourly means. Group
    average weights nodes equally; p95 is the worst per-node nearest rank.
    """
    if type(days) is not int or not 1 <= days <= 455:
        raise ValueError("days must be an integer from 1 to 455 (CloudWatch retention)")
    if type(threshold) not in (int, float) or not 0 <= threshold <= 100:
        raise ValueError("threshold must be a percentage from 0 to 100")
    if isinstance(regions, str):
        regions = [regions]
    rows, members, errors = [], set(), []
    end = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=days)
    for region in dict.fromkeys(regions):
        before = len(errors)
        eks = _client("eks", region, errors)
        groups = list(_managed_groups(eks, region, errors))
        ownership_known = len(errors) == before
        linked = {asg for _, _, names, _, _ in groups for asg in names}

        autoscaling = _client("autoscaling", region, errors)
        inventory = {}
        for asg in _items(autoscaling, "describe_auto_scaling_groups", "AutoScalingGroups",
                          region, errors):
            name = asg["AutoScalingGroupName"]
            inventory[name] = asg
        for name in sorted(linked - inventory.keys()):
            errors.append(f"{region} backing ASG {name} not found in inventory")
        for name, asg in inventory.items():
            if name not in linked:
                groups.append(("", "", [name], asg.get("MinSize"), asg.get("DesiredCapacity")))

        cw = _client("cloudwatch", region, errors) if inventory else None
        metrics = {}
        for cluster, name, names, minimum, desired in groups:
            complete = bool(names) and all(n in inventory for n in names)
            if not cluster:
                complete = complete and ownership_known
            ids = sorted({node["InstanceId"] for n in names
                          for node in inventory.get(n, {}).get("Instances", [])})
            for instance in ids:
                members.add((region, instance))
                if instance in metrics:
                    continue
                metrics[instance] = []
                if cw is not None:
                    try:
                        metrics[instance] = _cpu(cw, instance, start, end)
                    except AWS_ERRORS as exc:
                        _failure(errors, f"{region} {instance} CPUUtilization", exc)
            row = _row(region, cluster, name, names, minimum, desired, ids,
                       complete, metrics, days * 24, threshold)
            rows.append(row)
            if asg_reviews is not None:
                for asg_name in names:
                    asg_reviews[region, asg_name] = row["Advisory"]
    return rows, members, errors
