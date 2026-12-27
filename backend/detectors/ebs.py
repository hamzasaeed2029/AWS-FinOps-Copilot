from ..aws_clients import ec2_client


def scan_unattached_ebs_multi_region(regions: list[str]):
    rows = []
    total_savings = 0.0

    for region in regions:
        ec2 = ec2_client(region)
        resp = ec2.describe_volumes(
            Filters=[{"Name": "status", "Values": ["available"]}]
        )

        for v in resp.get("Volumes", []):
            vol_id = v.get("VolumeId")
            size_gb = int(v.get("Size", 0))
            vol_type = v.get("VolumeType", "unknown")

            # Conservative storage estimate: $0.08/GB-month
            monthly = round(size_gb * 0.08, 2)
            total_savings += monthly

            rows.append({
                "region": region,
                "volume_id": vol_id,
                "size_gb": size_gb,
                "volume_type": vol_type,
                "est_savings": monthly,
                "risk": "Low",
                "confidence": 90.0,
            })

    rows.sort(key=lambda r: r["est_savings"], reverse=True)
    return rows, round(total_savings, 2)
