from datetime import datetime, timedelta, timezone

SIZE_ORDER = [
    "nano", "micro", "small", "medium", "large",
    "xlarge", "2xlarge", "3xlarge", "4xlarge",
    "6xlarge", "8xlarge", "9xlarge", "10xlarge",
    "12xlarge", "16xlarge", "18xlarge", "24xlarge",
    "32xlarge", "48xlarge", "56xlarge", "metal"
]


def get_time_period_last_n_days(n_days: int) -> dict:
    end_date = datetime.now(timezone.utc).date()
    start_date = end_date - timedelta(days=n_days)
    return {"Start": start_date.isoformat(), "End": end_date.isoformat()}


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def stddev(values: list[float]) -> float:
    if not values or len(values) < 2:
        return 0.0
    m = mean(values)
    var = sum((x - m) ** 2 for x in values) / (len(values) - 1)
    return var ** 0.5


def parse_instance_type(instance_type: str):
    if "." not in instance_type:
        return None, None
    family, size = instance_type.split(".", 1)
    return family, size


def next_smaller_instance_type(instance_type: str):
    family, size = parse_instance_type(instance_type)
    if not family or not size:
        return None
    if size == "metal":
        return None
    if size not in SIZE_ORDER:
        return None
    idx = SIZE_ORDER.index(size)
    if idx <= 0:
        return None
    smaller = SIZE_ORDER[idx - 1]
    if smaller == "metal":
        return None
    return f"{family}.{smaller}"


def safe_html(s) -> str:
    if s is None:
        return ""
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def currency(v) -> str:
    try:
        return f"${float(v):,.2f}"
    except Exception:
        return "$0.00"


