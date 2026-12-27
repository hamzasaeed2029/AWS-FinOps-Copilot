from ..aws_clients import ce_client


def get_savings_plans_recommendation():
    """
    Conservative: report only estimated monthly savings, do not attempt to model commitment curves.
    """
    ce = ce_client()
    try:
        resp = ce.get_savings_plans_purchase_recommendation(
            SavingsPlansType="COMPUTE_SP",
            TermInYears="ONE_YEAR",
            PaymentOption="NO_UPFRONT",
            LookbackPeriodInDays="THIRTY_DAYS",
        )
    except Exception:
        return {
            "estimated_monthly_savings": 0.0,
            "currency": "USD",
            "summary": "Savings Plans recommendation not available.",
            "details": [],
        }

    rec = resp.get("SavingsPlansPurchaseRecommendation", {}) or {}
    summary = rec.get("SavingsPlansPurchaseRecommendationSummary", {}) or {}

    est = 0.0
    try:
        est = float(summary.get("EstimatedMonthlySavingsAmount", 0.0))
    except Exception:
        est = 0.0

    details = []
    for d in rec.get("SavingsPlansPurchaseRecommendationDetails", [])[:10]:
        details.append({
            "account_scope": d.get("AccountScope", ""),
            "hourly_commitment": d.get("HourlyCommitmentToPurchase", ""),
            "estimated_monthly_savings": d.get("EstimatedMonthlySavingsAmount", ""),
            "estimated_savings_pct": d.get("EstimatedSavingsPercentage", ""),
        })

    return {
        "estimated_monthly_savings": round(est, 2),
        "currency": summary.get("CurrencyCode", "USD"),
        "summary": "Compute Savings Plans recommendation (1yr, no-upfront, last 30 days).",
        "details": details,
    }
