from datetime import datetime, timedelta, timezone

from ..aws_clients import ec2_client, cw_client


def scan_underutilized_ebs_iops(
    regions: list[str],
    lookback_days: int,
    ops_avg_per_day_max: float,
    only_flag_io1_io2: bool,
    suggest_iops_floor: int,
):
    """
    Conservative underutilized EBS detector:
      - Focus on in-use volumes
      - Uses AWS/EBS VolumeReadOps + VolumeWriteOps
      - Flags if avg ops/day <= threshold
      - Conservative savings: DOES NOT add to total savings (est_savings=0) because pricing depends on type/iops pricing.
      - Provides recommended action: reduce provisioned IOPS for io1/io2 if applicable
    """
    rows = []

    for region in regions:
        ec2 = ec2_client(region)
        cw = cw_client(region)

        paginator = ec2.get_paginator("describe_volumes")

        end = datetime.now(timezone.utc)
        start = end - timedelta(days=lookback_days)

        for page in paginator.paginate(
            Filters=[{"Name": "status", "Values": ["in-use"]}]
        ):
            for v in page.get("Volumes", []) or []:
                vol_id = v.get("VolumeId")
                vol_type = v.get("VolumeType", "unknown")
                size_gb = int(v.get("Size", 0))
                iops = int(v.get("Iops", 0)) if v.get("Iops") is not None else 0

                if only_flag_io1_io2 and vol_type not in ["io1", "io2"]:
                    continue

                # ReadOps
                ro = cw.get_metric_statistics(
                    Namespace="AWS/EBS",
                    MetricName="VolumeReadOps",
                    Dimensions=[{"Name": "VolumeId", "Value": vol_id}],
                    StartTime=start,
                    EndTime=end,
                    Period=86400,
                    Statistics=["Sum"],
                )

                # WriteOps
                wo = cw.get_metric_statistics(
                    Namespace="AWS/EBS",
                    MetricName="VolumeWriteOps",
                    Dimensions=[{"Name": "VolumeId", "Value": vol_id}],
                    StartTime=start,
                    EndTime=end,
                    Period=86400,
                    Statistics=["Sum"],
                )

                read_ops_sum = sum(float(dp.get("Sum", 0.0)) for dp in (ro.get("Datapoints", []) or []))
                write_ops_sum = sum(float(dp.get("Sum", 0.0)) for dp in (wo.get("Datapoints", []) or []))

                total_ops = read_ops_sum + write_ops_sum
                avg_ops_per_day = total_ops / max(1, lookback_days)

                if avg_ops_per_day <= ops_avg_per_day_max:
                    action = "Review volume necessity"
                    if vol_type in ["io1", "io2"] and iops > suggest_iops_floor:
                        action = f"Consider reducing provisioned IOPS to {suggest_iops_floor} after validation"

                    rows.append({
                        "region": region,
                        "volume_id": vol_id,
                        "volume_type": vol_type,
                        "size_gb": size_gb,
                        "provisioned_iops": iops,
                        "avg_ops_per_day": round(avg_ops_per_day, 2),
                        "est_savings": 0.0,  # conservative: not counted without exact pricing model
                        "risk": "Medium",
                        "confidence": 80.0,
                        "recommended_action": action,
                    })

    rows.sort(key=lambda r: r["avg_ops_per_day"])
    total_savings = 0.0
    return rows, round(total_savings, 2)
