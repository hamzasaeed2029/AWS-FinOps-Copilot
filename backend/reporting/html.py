import os
from typing import Dict, Any, List

from ..utils import safe_html, currency


def _badge(text: str, tone: str = "neutral") -> str:
    return f"<span class='badge {tone}'>{safe_html(text)}</span>"


def write_html_report(path: str, data: Dict[str, Any]):
    regions = data.get("regions", []) or []
    total_bill = data.get("total_bill", 0.0) or 0.0
    total_potential = data.get("total_potential", 0.0) or 0.0

    savings_ranked = data.get("savings_ranked", []) or []

    ec2_idle_rows = data.get("ec2_idle_rows", []) or []
    ec2_rightsize_rows = data.get("ec2_rightsize_rows", []) or []
    ri_rows = data.get("ri_rows", []) or []
    nat_rows = data.get("nat_rows", []) or []

    def _table(headers: List[str], rows_html: str, empty_msg: str) -> str:
        th = "".join([f"<th>{safe_html(h)}</th>" for h in headers])
        if not rows_html:
            rows_html = f"<tr><td colspan='{len(headers)}' class='empty'>{safe_html(empty_msg)}</td></tr>"
        return f"""
        <table class="table">
          <thead><tr>{th}</tr></thead>
          <tbody>{rows_html}</tbody>
        </table>
        """

    savings_rows_html = ""
    for name, val in savings_ranked:
        savings_rows_html += (
            "<tr>"
            f"<td>{safe_html(name)}</td>"
            f"<td class='num'>{currency(val)}</td>"
            "</tr>"
        )

    idle_rows_html = ""
    for r in ec2_idle_rows[:100]:
        idle_rows_html += (
            "<tr>"
            f"<td>{safe_html(r.get('region'))}</td>"
            f"<td class='mono'>{safe_html(r.get('instance_id'))}</td>"
            f"<td class='mono'>{safe_html(r.get('instance_type'))}</td>"
            f"<td>{safe_html(r.get('name'))}</td>"
            f"<td class='num'>{safe_html(r.get('cpu_avg'))}%</td>"
            f"<td class='num'>{currency(r.get('est_savings', 0.0))}</td>"
            f"<td>{_badge(str(r.get('risk', 'Unknown')), 'neutral')}</td>"
            "</tr>"
        )

    rightsize_rows_html = ""
    for r in ec2_rightsize_rows[:100]:
        rightsize_rows_html += (
            "<tr>"
            f"<td>{safe_html(r.get('region'))}</td>"
            f"<td class='mono'>{safe_html(r.get('instance_id'))}</td>"
            f"<td class='mono'>{safe_html(r.get('instance_type'))}</td>"
            f"<td class='mono'>{safe_html(r.get('recommended_type'))}</td>"
            f"<td class='num'>{safe_html(r.get('cpu_avg'))}%</td>"
            f"<td class='num'>{currency(r.get('est_savings', 0.0))}</td>"
            "</tr>"
        )

    ri_rows_html = ""
    for r in ri_rows[:100]:
        ri_rows_html += (
            "<tr>"
            f"<td class='mono'>{safe_html(r.get('instance_type'))}</td>"
            f"<td class='num'>{currency(r.get('lookback_spend', 0.0))}</td>"
            f"<td class='num'>{currency(r.get('eligible_spend', 0.0))}</td>"
            f"<td>{safe_html(r.get('best_region_for_pricing'))}</td>"
            f"<td class='num'>{safe_html(r.get('discount_percent'))}%</td>"
            f"<td class='num'>{currency(r.get('est_savings', 0.0))}</td>"
            "</tr>"
        )

    nat_rows_html = ""
    for r in nat_rows[:100]:
        nat_rows_html += (
            "<tr>"
            f"<td>{safe_html(r.get('region'))}</td>"
            f"<td class='mono'>{safe_html(r.get('nat_id'))}</td>"
            f"<td class='num'>{safe_html(r.get('hourly_price'))}</td>"
            f"<td class='num'>{currency(r['monthly_cost'])}</td>"
            f"<td>{safe_html(r.get('notes', ''))}</td>"
            "</tr>"
        )

    reviews = [f"<p><strong>Partial scan:</strong> {safe_html(e)}</p>"
               for e in data.get("review_errors", [])]
    for title, rows in data.get("reviews", {}).items():
        headers = list(rows[0]) if rows else ["Inventory"]
        body = "".join(
            "<tr>" + "".join(f"<td>{safe_html(row[key])}</td>" for key in headers) + "</tr>"
            for row in rows
        )
        reviews.append(f"<details open><summary>{safe_html(title)}</summary>"
                       f"<div style='overflow-x:auto'>{_table(headers, body, 'No rows returned')}</div></details>")

    html = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>AWS FinOps Copilot — AI Cost Intelligence Report</title>
<style>
:root {{
  --bg:#0b0f16;
  --card:#121a27;
  --border:rgba(255,255,255,0.08);
  --text:#e6edf3;
  --muted:#9aa4b2;
}}

* {{ box-sizing:border-box; }}

body {{
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, Segoe UI, Roboto, Arial;
  margin: 0;
  padding: 32px;
}}

.wrap {{ max-width: 1200px; margin: 0 auto; }}

.card {{
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 18px;
  margin-bottom: 14px;
}}

.h1 {{
  margin: 0 0 6px 0;
  font-size: 18px;
  letter-spacing: 0.2px;
}}

.sub {{
  color: var(--muted);
  font-size: 12px;
  line-height: 1.6;
}}

.kpis {{
  display:grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
  margin-top: 10px;
}}

.kpi {{
  background: rgba(255,255,255,0.03);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px;
}}

.kpi .t {{ color: var(--muted); font-size: 12px; }}
.kpi .v {{ font-size: 20px; font-weight: 650; margin-top: 6px; }}

.table {{
  width: 100%;
  border-collapse: collapse;
  margin-top: 10px;
  border-radius: 12px;
  overflow: hidden;
}}

.table th, .table td {{
  padding: 10px;
  border-bottom: 1px solid var(--border);
  font-size: 12px;
  vertical-align: middle;
}}

.table th {{
  text-align: left;
  color: var(--muted);
  background: rgba(255,255,255,0.03);
}}

.num {{
  text-align: right;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}

.mono {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}}

.badge {{
  display:inline-flex;
  padding: 3px 8px;
  border-radius: 999px;
  border: 1px solid var(--border);
  color: var(--muted);
  font-size: 11px;
}}

.empty {{
  color: var(--muted);
  text-align:center;
  padding: 16px;
}}

details {{
  margin-top: 10px;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 10px 12px;
  background: rgba(255,255,255,0.02);
}}

summary {{
  cursor: pointer;
  color: var(--muted);
  font-size: 12px;
  font-weight: 650;
}}

@media (max-width: 980px) {{
  body {{ padding: 18px; }}
  .kpis {{ grid-template-columns: 1fr; }}
}}
</style>
</head>
<body>
<div class="wrap">

  <div class="card">
    <div class="h1">AWS FinOps Copilot — AI Cost Intelligence Report</div>
    <div class="sub">
      Regions: {safe_html(", ".join(regions))}<br>
      Cost lookback: {safe_html(data.get("cost_lookback_days", 30))} days |
      CPU lookback: {safe_html(data.get("days_idle", 14))} days
    </div>

    <div class="kpis">
      <div class="kpi">
        <div class="t">Total AWS Spend (lookback)</div>
        <div class="v">{currency(total_bill)}</div>
      </div>
      <div class="kpi">
        <div class="t">Estimated EC2 opportunity</div>
        <div class="v">{currency(total_potential)}</div>
      </div>
      <div class="kpi">
        <div class="t">Estimated monthly NAT cost (not savings)</div>
        <div class="v">{currency(data['nat_monthly_cost'])}</div>
      </div>
    </div>
    <p>{safe_html(data['summary'])}</p>
  </div>

  <div class="card">
    <div class="h1">Savings Ranked by Impact</div>
    {_table(["Opportunity","Estimated amount"], savings_rows_html, "No EC2 estimates")}
  </div>

  <div class="card">
    <div class="h1">Details</div>

    {''.join(reviews)}

    <details>
      <summary>EC2 Idle Candidates</summary>
      {_table(["Region","Instance ID","Type","Name","CPU Avg","Estimated Savings","Risk"], idle_rows_html, "No idle instances detected")}
    </details>

    <details>
      <summary>EC2 Rightsize Candidates</summary>
      {_table(["Region","Instance ID","Current","Recommended","CPU Avg","Estimated Savings"], rightsize_rows_html, "No rightsizing candidates detected")}
    </details>

    <details>
      <summary>Reserved Instance Opportunity (What-If)</summary>
      <p>RI alternative (excluded from total): {currency(data.get("ri_savings", 0))}</p>
      {_table(["Instance Type","Spend","Eligible Spend","Pricing Region","Discount","Estimated Savings"], ri_rows_html, "No RI opportunities detected")}
    </details>

    <details>
      <summary>NAT Gateways (Review Candidates)</summary>
      {_table(["Region","NAT ID","Hourly Price","Est. Monthly Cost","Notes"], nat_rows_html, "No NAT gateways found")}
    </details>

  </div>

</div>
</body>
</html>
"""

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
