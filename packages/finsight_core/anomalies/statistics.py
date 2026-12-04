from decimal import Decimal
from statistics import median


def percentile(values: list[Decimal], fraction: Decimal) -> Decimal:
    ordered = sorted(values)
    position = fraction * (len(ordered) - 1)
    low = int(position)
    return ordered[low] + (ordered[min(low + 1, len(ordered) - 1)] - ordered[low]) * (position - low)


def robust_baseline(values: list[Decimal]) -> tuple[Decimal, Decimal, str]:
    middle = median(values)
    mad = median([abs(value - middle) for value in values])
    if mad:
        return middle, mad / Decimal("0.6745"), "mad"
    iqr = percentile(values, Decimal(".75")) - percentile(values, Decimal(".25"))
    if iqr:
        return middle, iqr / Decimal("1.349"), "iqr"
    return middle, Decimal(0), "flat_baseline"


def outlier(value: Decimal, values: list[Decimal], threshold: Decimal, min_movement: Decimal) -> dict:
    center, scale, method = robust_baseline(values)
    delta = value - center
    score = delta / scale if scale else None
    return {
        "triggered": abs(delta) >= min_movement and (score is None or abs(score) >= threshold),
        "value": value, "median": center, "scale": scale, "scale_method": method, "robust_score": score,
        "difference": delta, "score_threshold": threshold, "min_movement": min_movement,
        "baseline_count": len(values),
    }


def cusum(recent: list[Decimal], history: list[Decimal], threshold: Decimal, min_movement: Decimal) -> dict:
    center, scale, method = robust_baseline(history)
    effective_scale = scale or min_movement
    deviations = [value - center for value in recent]
    reference = Decimal(".5")
    positive = negative = Decimal(0)
    for delta in deviations:
        positive = max(Decimal(0), positive + delta / effective_scale - reference)
        negative = max(Decimal(0), negative - delta / effective_scale - reference)
    up = all(delta >= min_movement for delta in deviations) and positive >= threshold
    down = all(delta <= -min_movement for delta in deviations) and negative >= threshold
    return {
        "triggered": up or down, "direction": "up" if up else "down" if down else None,
        "median": center, "scale": scale, "scale_method": method, "effective_scale": effective_scale,
        "cusum_up": positive, "cusum_down": negative, "reference_drift": reference,
        "threshold": threshold, "min_movement": min_movement, "window": len(recent),
        "baseline_count": len(history),
    }
