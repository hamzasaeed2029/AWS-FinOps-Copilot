import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _split_csv(value: str) -> list[str]:
    if not value:
        return []
    return [v.strip() for v in value.split(",") if v.strip()]


@dataclass
class Config:
    # Regions
    scan_regions: list[str]

    # Cost windows
    cost_lookback_days: int
    nat_lookback_days: int
    days_idle: int

    # EC2 thresholds
    ec2_idle_cpu_avg_max: float
    ec2_rightsize_cpu_avg_max: float

    # RI / pricing assumptions (used across RI modeling + OD pricing lookups)
    ri_pricing_region: str
    ri_os: str
    ri_tenancy: str
    ri_capacitystatus: str
    ri_offering_class: str

    ri_recommend_term: str
    ri_recommend_payment: str

    # Conservative RI modeling controls
    ri_steady_state_fraction: float
    ri_savings_cap_percent: float

    # Reports
    report_dir: str
    report_md_name: str
    report_html_name: str
    group_days: int
    group_cpu_max: float


def load_config() -> Config:
    scan_regions = _split_csv(os.getenv("SCAN_REGIONS", "us-east-1"))

    return Config(
        # Regions
        scan_regions=scan_regions,

        # Windows
        cost_lookback_days=int(os.getenv("COST_LOOKBACK_DAYS", "30")),
        nat_lookback_days=int(os.getenv("NAT_LOOKBACK_DAYS", os.getenv("COST_LOOKBACK_DAYS", "30"))),
        days_idle=int(os.getenv("DAYS_IDLE", "14")),

        # EC2 thresholds
        ec2_idle_cpu_avg_max=float(os.getenv("EC2_IDLE_CPU_AVG_MAX", "5")),
        ec2_rightsize_cpu_avg_max=float(os.getenv("EC2_RIGHTSIZE_CPU_AVG_MAX", "20")),

        # RI pricing region control (your requested feature)
        ri_pricing_region=os.getenv("RI_PRICING_REGION", "us-east-1"),

        # Pricing assumptions (also used by OD pricing lookup code)
        ri_os=os.getenv("RI_OS", "Linux"),
        ri_tenancy=os.getenv("RI_TENANCY", "Shared"),
        ri_capacitystatus=os.getenv("RI_CAPACITYSTATUS", "Used"),
        ri_offering_class=os.getenv("RI_OFFERING_CLASS", "standard"),

        # RI recommendation settings (Cost Explorer)
        ri_recommend_term=os.getenv("RI_RECOMMEND_TERM", "1yr"),
        ri_recommend_payment=os.getenv("RI_RECOMMEND_PAYMENT", "No Upfront"),

        # Conservative modeling tuning knobs
        ri_steady_state_fraction=float(os.getenv("RI_STEADY_STATE_FRACTION", "0.5")),
        ri_savings_cap_percent=float(os.getenv("RI_SAVINGS_CAP_PERCENT", "35")),

        # Reports
        report_dir=os.getenv("REPORT_DIR", "reports"),
        report_md_name=os.getenv("REPORT_MD_NAME", "finops_report.md"),
        report_html_name=os.getenv("REPORT_HTML_NAME", "finops_report.html"),
        group_days=int(os.getenv("GROUP_DAYS", "5")),
        group_cpu_max=float(os.getenv("GROUP_CPU_MAX", "15")),
    )
