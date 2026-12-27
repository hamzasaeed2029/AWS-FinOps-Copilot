from ..utils import clamp, stddev


def cpu_confidence(days_window: int, datapoints_count: int, cpu_values: list[float]) -> float:
    expected = max(1, days_window)
    coverage = (datapoints_count / expected) * 100.0

    sd = stddev(cpu_values)
    stability = 100.0 - clamp((sd / 20.0) * 70.0, 0.0, 70.0)

    score = 0.65 * coverage + 0.35 * stability
    return round(clamp(score, 0.0, 100.0), 1)


def overall_confidence(days_window: int, idle_rows: list[dict], rightsize_rows: list[dict], ri_rows: list[dict]) -> float:
    parts = []
    if idle_rows:
        parts.append(sum(r.get("confidence", 0.0) for r in idle_rows[:50]) / max(1, min(50, len(idle_rows))))
    if rightsize_rows:
        parts.append(sum(r.get("confidence", 0.0) for r in rightsize_rows[:50]) / max(1, min(50, len(rightsize_rows))))
    if ri_rows:
        parts.append(sum(r.get("confidence", 0.0) for r in ri_rows[:50]) / max(1, min(50, len(ri_rows))))

    if not parts:
        return 0.0

    return round(sum(parts) / len(parts), 1)
