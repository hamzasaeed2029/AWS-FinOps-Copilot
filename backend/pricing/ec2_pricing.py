import json
from ..aws_clients import pricing_client
from .region_map import PRICING_REGION_MAP

_OD_CACHE: dict[tuple, float] = {}
_RI_CACHE: dict[tuple, float] = {}


def fetch_ec2_od_hourly(region: str, instance_type: str, os_name: str, tenancy: str, capacitystatus: str) -> float:
    key = (region, instance_type, os_name, tenancy, capacitystatus)
    if key in _OD_CACHE:
        return _OD_CACHE[key]

    location = PRICING_REGION_MAP.get(region)
    if not location:
        _OD_CACHE[key] = 0.0
        return 0.0

    pricing = pricing_client()
    try:
        paginator = pricing.get_paginator("get_products")
        pages = paginator.paginate(
            ServiceCode="AmazonEC2",
            Filters=[
                {"Type": "TERM_MATCH", "Field": "instanceType", "Value": instance_type},
                {"Type": "TERM_MATCH", "Field": "location", "Value": location},
                {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": os_name},
                {"Type": "TERM_MATCH", "Field": "tenancy", "Value": tenancy},
                {"Type": "TERM_MATCH", "Field": "capacitystatus", "Value": capacitystatus},
                {"Type": "TERM_MATCH", "Field": "preInstalledSw", "Value": "NA"},
            ],
            PaginationConfig={"MaxItems": 10},
        )

        for page in pages:
            for price_str in page.get("PriceList", []):
                item = json.loads(price_str)
                od_terms = item.get("terms", {}).get("OnDemand", {})
                for term in od_terms.values():
                    for dim in term.get("priceDimensions", {}).values():
                        price = float(dim.get("pricePerUnit", {}).get("USD", 0.0))
                        if price > 0:
                            _OD_CACHE[key] = price
                            return price
    except Exception:
        pass

    _OD_CACHE[key] = 0.0
    return 0.0


def fetch_ec2_ri_effective_hourly(
    region: str,
    instance_type: str,
    os_name: str,
    tenancy: str,
    capacitystatus: str,
    offering_class: str,
    term: str,        # "1yr" or "3yr"
    payment: str      # "No Upfront" / "All Upfront" / "Partial Upfront"
) -> float:
    key = (region, instance_type, os_name, tenancy, capacitystatus, offering_class, term, payment)
    if key in _RI_CACHE:
        return _RI_CACHE[key]

    location = PRICING_REGION_MAP.get(region)
    if not location:
        _RI_CACHE[key] = 0.0
        return 0.0

    pricing = pricing_client()
    hours_in_term = 8760 if term == "1yr" else 26280

    upfront = 0.0
    hourly = 0.0

    try:
        paginator = pricing.get_paginator("get_products")
        pages = paginator.paginate(
            ServiceCode="AmazonEC2",
            Filters=[
                {"Type": "TERM_MATCH", "Field": "instanceType", "Value": instance_type},
                {"Type": "TERM_MATCH", "Field": "location", "Value": location},
                {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": os_name},
                {"Type": "TERM_MATCH", "Field": "tenancy", "Value": tenancy},
                {"Type": "TERM_MATCH", "Field": "capacitystatus", "Value": capacitystatus},
                {"Type": "TERM_MATCH", "Field": "preInstalledSw", "Value": "NA"},
                {"Type": "TERM_MATCH", "Field": "offeringClass", "Value": offering_class},
                {"Type": "TERM_MATCH", "Field": "leaseContractLength", "Value": term},
                {"Type": "TERM_MATCH", "Field": "purchaseOption", "Value": payment},
            ],
            PaginationConfig={"MaxItems": 25},
        )

        for page in pages:
            for price_str in page.get("PriceList", []):
                item = json.loads(price_str)
                ri_terms = item.get("terms", {}).get("Reserved", {})
                for t in ri_terms.values():
                    for dim in t.get("priceDimensions", {}).values():
                        unit = (dim.get("unit") or "").lower()
                        usd = float(dim.get("pricePerUnit", {}).get("USD", 0.0))
                        if usd <= 0:
                            continue
                        if unit in ["quantity", "none"] and upfront == 0.0:
                            upfront = usd
                        if unit in ["hrs", "hours"] and hourly == 0.0:
                            hourly = usd

        if payment == "No Upfront":
            _RI_CACHE[key] = hourly
            return hourly

        effective = hourly + (upfront / hours_in_term) if (upfront > 0.0 or hourly > 0.0) else 0.0
        _RI_CACHE[key] = effective
        return effective
    except Exception:
        _RI_CACHE[key] = 0.0
        return 0.0
