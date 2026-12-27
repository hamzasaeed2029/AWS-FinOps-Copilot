from ..aws_clients import ec2_client


def scan_unused_eips_multi_region(regions: list[str]):
    rows = []
    total_savings = 0.0

    for region in regions:
        ec2 = ec2_client(region)
        resp = ec2.describe_addresses()

        for addr in resp.get("Addresses", []):
            in_use = bool(addr.get("InstanceId") or addr.get("NetworkInterfaceId"))
            if in_use:
                continue

            alloc_id = addr.get("AllocationId", "")
            public_ip = addr.get("PublicIp", "")

            # Conservative estimate: ~$3.65/month per unassociated EIP
            monthly = 3.65
            total_savings += monthly

            rows.append({
                "region": region,
                "allocation_id": alloc_id,
                "public_ip": public_ip,
                "est_savings": round(monthly, 2),
                "risk": "Low",
                "confidence": 95.0,
            })

    rows.sort(key=lambda r: r["est_savings"], reverse=True)
    return rows, round(total_savings, 2)
