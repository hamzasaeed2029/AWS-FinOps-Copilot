def choose_strategy(rightsize_savings: float, ri_savings: float, idle_savings: float) -> dict:
    total = max(1.0, rightsize_savings + ri_savings + idle_savings)
    right_pct = rightsize_savings / total
    ri_pct = ri_savings / total

    if right_pct > 0.55 and ri_pct < 0.30:
        return {
            "strategy": "Rightsize-first",
            "rationale": "Underutilization-driven savings dominates. Rightsize safely first, then reassess commitments.",
            "risk": "Medium",
        }
    if ri_pct > 0.55 and right_pct < 0.30:
        return {
            "strategy": "RI-first",
            "rationale": "Commitment savings dominates. Lock in steady-state discounts, then refine utilization.",
            "risk": "Low",
        }

    return {
        "strategy": "Hybrid",
        "rationale": "Both utilization and commitment levers are material. Rightsize safe candidates first, then commit baseline with RIs.",
        "risk": "Medium",
    }
