import os


def write_markdown_report(path: str, data: dict):
    os.makedirs(os.path.dirname(path), exist_ok=True)

    lines = []
    lines.append("# AWS FinOps Copilot Report\n\n")
    lines.append(f"Regions scanned: {', '.join(data['regions'])}\n\n")
    lines.append(f"Cost lookback: {data['cost_lookback_days']} days\n\n")
    lines.append(f"CPU lookback: {data['days_idle']} days\n\n")

    lines.append("## Executive Summary\n\n")
    lines.append(data.get("summary", "") + "\n\n")

    lines.append("## Financial Snapshot\n\n")
    lines.append(f"- Total AWS spend (lookback): ${data['total_bill']}\n")
    lines.append(f"- Estimated EC2 opportunity: ${data['total_potential']:,.2f}\n")
    lines.append(f"- Estimated monthly NAT cost (not savings): ${data['nat_monthly_cost']:,.2f}\n")
    lines.append(f"- RI alternative (excluded from total): ${data.get('ri_savings', 0):,.2f}\n")
    lines.append("\n")

    lines.append("## Savings Ranked by Impact\n\n")
    lines.append("| Opportunity | Estimated Savings |\n")
    lines.append("|---|---:|\n")
    for name, amt in data.get("savings_ranked", []):
        lines.append(f"| {name} | ${round(amt, 2)} |\n")
    lines.append("\n")

    sp = data.get("savings_plans", {}) or {}
    lines.append("## Savings Plans (Recommendation)\n\n")
    lines.append(f"- Estimated monthly savings: ${sp.get('estimated_monthly_savings', 0.0)}\n")
    lines.append(f"- Notes: {sp.get('summary', '')}\n\n")

    for error in data.get("review_errors", []):
        lines.append(f"**Partial scan:** {error}\n\n")
    for title, rows in data.get("reviews", {}).items():
        lines.append(f"## {title}\n\n")
        if not rows:
            lines.append("No rows returned.\n\n")
            continue
        headers = list(rows[0])
        lines.append("| " + " | ".join(headers) + " |\n")
        lines.append("|---" * len(headers) + "|\n")
        for row in rows:
            lines.append("| " + " | ".join(row[key].replace("|", "\\|") for key in headers) + " |\n")
        lines.append("\n")

    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)
