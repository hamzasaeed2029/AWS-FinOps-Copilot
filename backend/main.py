import os
import boto3
from importlib import import_module

from .config import load_config

from .analytics.anomaly import detect_cost_anomalies
from .analytics.compute_optimizer import compare_optimizer, scan_optimizer
from .analytics.strategy import choose_strategy
from .analytics.scoring import overall_confidence

from .detectors.cost_explorer import (
    get_total_aws_cost,
    get_daily_total_cost_series,
)

from .detectors.ri_modeling import model_ri_opportunity
#from .detectors.nat import detect_idle_nat_gateways
from .detectors.nat_gateway import detect_idle_nat_gateways
from .detectors.eks_scaling import scan_groups
from .detectors.s3_lifecycle import scan_s3

from .reporting.markdown import write_markdown_report
from .reporting.html import write_html_report


def _load_fn(module_path: str, candidates: list[str]):
    """
    Dynamically load detector function
    to support different naming styles.
    """
    module = import_module(module_path)

    for name in candidates:
        if hasattr(module, name):
            return getattr(module, name)

    raise ImportError(f"None of {candidates} found in {module_path}")


def main():

    cfg = load_config()

    expected = os.getenv("FINOPS_EXPECTED_ACCOUNT_ID")
    if expected is not None:
        if len(expected) != 12 or not expected.isascii() or not expected.isdigit():
            raise ValueError("FINOPS_EXPECTED_ACCOUNT_ID must contain 12 digits")
        sts = boto3.client("sts", region_name=cfg.scan_regions[0])
        if sts.get_caller_identity()["Account"] != expected:
            raise RuntimeError("AWS account mismatch; scan aborted")

    print(f"Scanning regions: {', '.join(cfg.scan_regions)}\n")

    total_bill = get_total_aws_cost(cfg.cost_lookback_days)

    daily_series = get_daily_total_cost_series(cfg.cost_lookback_days)

    anomalies = detect_cost_anomalies(daily_series)

    # Load detectors dynamically
    scan_idle = _load_fn(
        "backend.detectors.ec2_idle",
        [
            "scan_idle_ec2_instances_multi_region",
            "scan_idle_ec2_instances",
            "scan_idle_ec2_multi_region",
        ],
    )

    scan_rightsize = _load_fn(
        "backend.detectors.ec2_rightsize",
        [
            "scan_rightsize_ec2_multi_region",
            "scan_rightsize_ec2_instances_multi_region",
            "scan_rightsize_ec2",
        ],
    )

    print("Scanning EC2 idle...")

    idle_result = scan_idle(
        cfg.scan_regions,
        cfg.days_idle,
        cfg.ec2_idle_cpu_avg_max,
        cfg.cost_lookback_days,
    )

    # Handle variable return values
    if isinstance(idle_result, tuple):

        idle_rows = idle_result[0]

        idle_savings = idle_result[1] if len(idle_result) > 1 else 0.0

    else:

        idle_rows = idle_result

        idle_savings = 0.0

    print("Scanning EC2 rightsize candidates...")

    rightsize_rows, rightsize_savings = scan_rightsize(
        cfg.scan_regions,
        cfg.days_idle,
        cfg.ec2_idle_cpu_avg_max,
        cfg.ec2_rightsize_cpu_avg_max,
        cfg.ri_os,
        cfg.ri_tenancy,
        cfg.ri_capacitystatus,
    )
    print("Scanning RI opportunity (conservative what-if)...")

    ri_rows, ri_savings = model_ri_opportunity(
        cfg.scan_regions,
        cfg.cost_lookback_days,
        cfg.ri_pricing_region,
        cfg.ri_os,
        cfg.ri_tenancy,
        cfg.ri_capacitystatus,
        cfg.ri_offering_class,
        cfg.ri_recommend_term,
        cfg.ri_recommend_payment,
        cfg.ri_steady_state_fraction,
        cfg.ri_savings_cap_percent,
    )

    print("Scanning NAT gateways...")

    nat_rows, nat_monthly_cost = detect_idle_nat_gateways(cfg.scan_regions)

    print("Reviewing EKS, Auto Scaling and S3 lifecycle configuration...")
    asg_reviews = {}
    groups, members, group_errors = scan_groups(
        cfg.scan_regions, cfg.group_days, cfg.group_cpu_max, asg_reviews=asg_reviews
    )
    buckets, bucket_errors = scan_s3(cfg.scan_regions)

    # Managed capacity must be reviewed as a group, not stopped individually.
    idle_rows = [r for r in idle_rows if (r["region"], r["instance_id"]) not in members]
    rightsize_rows = [r for r in rightsize_rows if (r["region"], r["instance_id"]) not in members]
    print("Checking AWS Compute Optimizer recommendations...")
    native, optimizer_errors, coverage_notices = scan_optimizer(cfg.scan_regions)
    unmatched = compare_optimizer(native, asg_reviews, members, idle_rows, rightsize_rows)
    errors = group_errors + bucket_errors + optimizer_errors
    for error in errors:
        print(f"Partial scan: {error}")
    idle_savings = round(sum(r["est_savings"] for r in idle_rows), 2)
    rightsize_savings = round(sum(r["est_savings"] for r in rightsize_rows), 2)
    savings_components = [
        ("EC2 Idle (allocated lookback spend)", idle_savings),
        ("EC2 Rightsize (monthly estimate)", rightsize_savings),
    ]

    savings_ranked = sorted(
        savings_components,
        key=lambda x: x[1],
        reverse=True,
    )

    total_potential = round(
        sum(v for _, v in savings_components),
        2,
    )

    summary = (
        "EC2 estimates are not verified savings. NAT traffic and routing dependencies were not evaluated. "
        f"AWS Compute Optimizer recommendations: {len(native)}. Native savings are excluded from totals. "
        "Blank fields are unavailable. Missing recommendations do not imply optimization."
    )
    if coverage_notices:
        summary += " " + " ".join(coverage_notices)

    confidence = overall_confidence(
        cfg.days_idle,
        idle_rows,
        rightsize_rows,
        ri_rows,
#        f"{cfg.ri_recommend_term}_{cfg.ri_recommend_payment}",
    )

    strategy = choose_strategy(
        idle_savings,
        rightsize_savings,
        ri_savings,
    )

    os.makedirs(cfg.report_dir, exist_ok=True)

    md_path = os.path.join(cfg.report_dir, cfg.report_md_name)

    html_path = os.path.join(cfg.report_dir, cfg.report_html_name)

    report_data = {
        "regions": cfg.scan_regions,
        "cost_lookback_days": cfg.cost_lookback_days,
        "days_idle": cfg.days_idle,
        "total_bill": total_bill,
        "total_potential": total_potential,
        "nat_monthly_cost": nat_monthly_cost,
        "summary": summary,
        "strategy": strategy,
        "overall_confidence": confidence,
        "daily_series": daily_series,
        "anomalies": anomalies,
        "savings_ranked": savings_ranked,
        "ec2_idle_rows": idle_rows,
        "ec2_rightsize_rows": rightsize_rows,
        "ri_rows": ri_rows,
        "ri_savings": ri_savings,
        "nat_rows": nat_rows,
        "reviews": {
            "AWS Compute Optimizer vs local review": native,
            "Local inventory and findings without a matching AWS recommendation": unmatched,
            f"EKS and Auto Scaling: {cfg.group_days} days, CPU below {cfg.group_cpu_max:g}%": groups,
            "S3 lifecycle configuration": buckets,
        },
        "review_errors": errors,
    }

    write_markdown_report(md_path, report_data)

    write_html_report(html_path, report_data)


    print("\n--------------------------------------")
    print(f"Total AWS Spend (Last {cfg.cost_lookback_days} days): ${total_bill}")
    print(f"Estimated EC2 opportunity: ${total_potential:,.2f}")
    print(f"Estimated monthly NAT cost (not savings): ${nat_monthly_cost:,.2f}")
    print(summary)
    print("--------------------------------------")

    print(f"Markdown report: {md_path}")
    print(f"HTML report: {html_path}")

    if errors:
        raise SystemExit("Partial scan: review reported errors before using recommendations.")


if __name__ == "__main__":
    main()
