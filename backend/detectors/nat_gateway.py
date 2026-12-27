import datetime
from typing import Tuple, List, Dict, Any

import boto3


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def _pricing_region_name(region: str) -> str:
    # AWS Pricing API uses human names for location
    # Keep minimal mapping for common regions you scan.
    mapping = {
        "us-east-1": "US East (N. Virginia)",
        "us-east-2": "US East (Ohio)",
        "us-west-2": "US West (Oregon)",
        "eu-west-1": "EU (Ireland)",
        "ap-south-1": "Asia Pacific (Mumbai)",
    }
    return mapping.get(region, "")


def _fetch_nat_hourly_price_usd(region: str) -> float:
    """
    Best-effort: fetch NAT Gateway hourly price (gateway-hours) from AWS Pricing.
    Returns 0.0 if not found.
    """
    location = _pricing_region_name(region)
    if not location:
        return 0.0

    pricing = boto3.client("pricing", region_name="us-east-1")

    # NAT Gateway hourly line item usually matches group "NATGateway" and usage type "NatGateway-Hours"
    # The Pricing API is verbose; we filter by ServiceCode=AmazonEC2 and location + productFamily.
    try:
        resp = pricing.get_products(
            ServiceCode="AmazonEC2",
            Filters=[
                {"Type": "TERM_MATCH", "Field": "location", "Value": location},
                {"Type": "TERM_MATCH", "Field": "productFamily", "Value": "NAT Gateway"},
            ],
            MaxResults=100,
        )
    except Exception:
        return 0.0

    # Parse JSON-ish strings. We avoid importing json for minimal deps? No, safe to use json.
    import json

    best = 0.0
    for price_str in resp.get("PriceList", []):
        try:
            doc = json.loads(price_str)
        except Exception:
            continue

        terms = doc.get("terms", {}).get("OnDemand", {})
        for _, term in terms.items():
            price_dimensions = term.get("priceDimensions", {})
            for _, dim in price_dimensions.items():
                desc = (dim.get("description") or "").lower()
                unit = (dim.get("unit") or "").lower()
                if "nat gateway" in desc and ("hour" in unit or unit == "hrs"):
                    # Use USD if present
                    ppu = dim.get("pricePerUnit", {}).get("USD")
                    try:
                        val = float(ppu)
                    except Exception:
                        val = 0.0
                    if val > best:
                        best = val

    return best


def detect_idle_nat_gateways(regions: List[str]) -> Tuple[List[Dict[str, Any]], float]:
    """
    Conservative NAT review detector:
      - Enumerate NAT Gateways in each region.
      - Mark as "review" candidates (not guaranteed idle without traffic metrics).
      - Estimate monthly cost using live hourly price if available: hourly * 730.
    """
    rows: List[Dict[str, Any]] = []
    total_monthly_cost = 0.0

    now = _utc_now()

    for region in regions:
        ec2 = boto3.client("ec2", region_name=region)

        try:
            paginator = ec2.get_paginator("describe_nat_gateways")
            nat_list = []
            for page in paginator.paginate():
                nat_list.extend(page.get("NatGateways", []))
        except Exception:
            continue

        hourly = _fetch_nat_hourly_price_usd(region)
        monthly = hourly * 730.0 if hourly > 0 else 0.0

        for nat in nat_list:
            nat_id = nat.get("NatGatewayId", "")
            state = nat.get("State", "")
            create_time = nat.get("CreateTime")

            # Conservative guardrail:
            # - only consider "available"
            # - ignore very new NATs (< 7 days) to reduce false positives
            age_days = 9999
            if create_time:
                try:
                    age_days = (now - create_time).days
                except Exception:
                    age_days = 9999

            if state != "available":
                continue
            if age_days < 7:
                continue

            est = round(monthly, 2)

            rows.append(
                {
                    "region": region,
                    "nat_id": nat_id,
                    "hourly_price": round(hourly, 6) if hourly > 0 else 0.0,
                    "monthly_cost": est,
                    "risk": "Medium",
                    "confidence": 55.0 if hourly > 0 else 40.0,
                    "notes": "Review candidate: traffic metrics not evaluated in conservative mode.",
                }
            )

            total_monthly_cost += est

    rows.sort(key=lambda r: r["monthly_cost"], reverse=True)
    return rows, round(total_monthly_cost, 2)
