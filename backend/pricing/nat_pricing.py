import json
from ..aws_clients import pricing_client
from .region_map import PRICING_REGION_MAP

_NAT_CACHE: dict[str, float] = {}


def _looks_like_nat_hour_dimension(dim: dict) -> bool:
    desc = (dim.get("description") or "").lower()
    unit = (dim.get("unit") or "").lower()

    # Commonly: "per NAT Gateway Hour"
    if "nat gateway" in desc and "hour" in desc and unit in ["hrs", "hours"]:
        return True

    # Fallback: sometimes description includes "NATGateway-Hours"
    if "natgateway-hours" in desc and unit in ["hrs", "hours"]:
        return True

    return False


def fetch_nat_hourly(region: str) -> float:
    """
    Returns NAT Gateway hourly charge (not data processing).
    Uses best-effort parsing of AmazonVPC pricing.
    """
    if region in _NAT_CACHE:
        return _NAT_CACHE[region]

    location = PRICING_REGION_MAP.get(region)
    if not location:
        _NAT_CACHE[region] = 0.0
        return 0.0

    pricing = pricing_client()

    best = 0.0
    try:
        paginator = pricing.get_paginator("get_products")
        pages = paginator.paginate(
            ServiceCode="AmazonVPC",
            Filters=[
                {"Type": "TERM_MATCH", "Field": "location", "Value": location},
                {"Type": "TERM_MATCH", "Field": "productFamily", "Value": "NAT Gateway"},
            ],
            PaginationConfig={"MaxItems": 25},
        )

        for page in pages:
            for price_str in page.get("PriceList", []):
                item = json.loads(price_str)
                terms = item.get("terms", {}).get("OnDemand", {})
                for term in terms.values():
                    for dim in term.get("priceDimensions", {}).values():
                        if not _looks_like_nat_hour_dimension(dim):
                            continue
                        usd = float(dim.get("pricePerUnit", {}).get("USD", 0.0))
                        if usd > 0:
                            best = usd
                            break
                    if best > 0:
                        break
                if best > 0:
                    break
    except Exception:
        best = 0.0

    _NAT_CACHE[region] = best
    return best
