import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256

from finsight_core.anomalies.contracts import Point, ScreeningCase, STEP, month_index
from finsight_core.anomalies.rules import OPERATORS, Condition, rulebook
from finsight_core.anomalies.statistics import cusum, outlier


SEVERITY = {"low": 1, "medium": 2, "high": 3}


@dataclass(frozen=True)
class Reading:
    value: Decimal | None
    unit: str | None = None
    evidence: tuple[dict, ...] = ()
    issue: str | None = None


def _point_status(point: Point, period_end: date, as_of: date) -> str | None:
    if point.quality_flags:
        return "flagged_data_quality"
    if point.value is None:
        return "missing_value"
    if not point.evidence:
        return "missing_evidence"
    if any(ref.available_on > as_of for ref in point.evidence):
        return "unavailable_as_of"
    if max(ref.available_on for ref in point.evidence) < period_end:
        return "availability_precedes_period"
    return None


def _reading(point: Point | None, period_end: date, as_of: date, entity: str) -> Reading:
    if point is None:
        return Reading(None, issue="missing_metric")
    reason = _point_status(point, period_end, as_of)
    if reason:
        return Reading(None, point.unit, issue=reason)
    return Reading(point.value, point.unit, ({
        "metric": point.metric, "entity_id": entity, "period_end": period_end.isoformat(),
        "value": point.value, "unit": point.unit,
        "references": [ref.model_dump(mode="json") for ref in point.evidence],
    },))


class Panel:
    def __init__(self, case: ScreeningCase):
        self.case = case
        self.target = month_index(case.target_period)
        self.step = STEP[case.frequency]
        self.frames = {month_index(frame.period_end): frame for frame in case.frames}
        self.points = {slot: {item.metric: item for item in frame.points} for slot, frame in self.frames.items()}

    def get(self, metric: str, slot: int) -> Reading:
        if slot not in self.frames:
            return Reading(None, issue="missing_period")
        return _reading(self.points[slot].get(metric), self.frames[slot].period_end,
                        self.case.as_of, self.case.entity_id)

    def transform(self, metric: str, slot: int, mode: str) -> Reading:
        now = self.get(metric, slot)
        if now.issue or mode == "level":
            return now
        before = self.get(metric, slot - (12 if mode == "yoy" else self.step))
        if before.issue:
            return Reading(None, issue=before.issue)
        if now.unit != before.unit:
            return Reading(None, issue="unit_mismatch")
        if mode == "yoy" and before.value <= 0:
            return Reading(None, issue="nonpositive_base")
        value = now.value - before.value
        if mode == "yoy":
            return Reading(value / before.value, "ratio", now.evidence + before.evidence)
        return Reading(value, now.unit, now.evidence + before.evidence)

    def condition(self, condition: Condition, slot: int) -> Reading:
        lhs = self.transform(condition.metric, slot, condition.transform)
        if lhs.issue:
            return lhs
        if condition.unit is not None and lhs.unit != condition.unit:
            return Reading(None, issue="unit_mismatch")
        if condition.compare_metric is None:
            return lhs
        rhs = self.transform(condition.compare_metric, slot, condition.transform)
        if rhs.issue:
            return rhs
        if lhs.unit != rhs.unit:
            return Reading(None, issue="unit_mismatch")
        return Reading(lhs.value - rhs.value, lhs.unit, lhs.evidence + rhs.evidence)

    def history(self, metric: str, cutoff: int, span: int, stride: int, unit: str) -> list[Reading]:
        readings = [self.get(metric, cutoff - stride * i) for i in range(span, 0, -1)]
        return [item for item in readings if item.value is not None and item.unit == unit]


def _evidence(readings) -> list[dict]:
    unique = {}
    for reading in readings:
        for item in reading.evidence:
            key = item["entity_id"], item["period_end"], item["metric"]
            unique[key] = item
    return list(unique.values())


def _event(case: ScreeningCase, kind: str, code: str, severity: str, readings, **details) -> dict:
    event = {
        "engine_version": "1.0.0", "entity_id": case.entity_id, "scope": case.scope,
        "period_end": case.target_period.isoformat(), "as_of": case.as_of.isoformat(), "data_kind": case.data_kind,
        "type": kind, "code": code, "severity": severity, "status": "needs_verification",
        "evidence": _evidence(readings), **details,
    }
    digest = sha256(json.dumps(event, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    return {"event_id": digest, **event}


def _hypothesis(question_id, explanation, required_checks, possible_counterevidence):
    return {
        "question_id": question_id, "explanation": explanation, "required_checks": list(required_checks),
        "missing_checks": list(required_checks), "possible_counterevidence": possible_counterevidence,
        "supporting_evidence": [], "contradicting_evidence": [], "status": "needs_verification",
    }


def _rule_events(panel: Panel) -> tuple[list[dict], list[dict]]:
    case = panel.case
    catalog = rulebook()
    if case.rule_ids is not None and len(set(case.rule_ids)) != len(case.rule_ids):
        raise ValueError("rule IDs must be unique")
    ids = tuple(catalog) if case.rule_ids is None else case.rule_ids
    events, diagnostics = [], []
    for rule_id in ids:
        if rule_id not in catalog:
            raise ValueError(f"unknown rule: {rule_id}")
        rule = catalog[rule_id]
        results, readings = [], []
        for offset in range(rule.consecutive):
            slot = panel.target - offset * panel.step
            for condition in rule.conditions:
                reading = panel.condition(condition, slot)
                readings.append(reading)
                passed = (OPERATORS[condition.op](reading.value, condition.threshold)
                          if reading.value is not None else None)
                results.append({**condition.model_dump(mode="json"), "value": reading.value,
                                "passed": passed, "lag_periods": offset, "issue": reading.issue})
        flags = {item["passed"] for item in results}
        status = "triggered" if flags == {True} else "clear" if False in flags else "insufficient_data"
        diagnostics.append({"code": rule.id, "type": "rule", "status": status, "conditions": results})
        if status == "triggered":
            hypotheses = [_hypothesis(item.id, item.explanation, item.required_checks, item.possible_counterevidence)
                          for item in rule.hypotheses]
            events.append(_event(case, "rule", rule.id, rule.severity, readings, title=rule.title,
                                 category=rule.category, conditions=results, hypotheses=hypotheses))
    return events, diagnostics


def _stat_event(case, events, diagnostics, kind, metric, readings=(), result=None, reason=None, **extra):
    status = "insufficient_data" if result is None else "triggered" if result["triggered"] else "clear"
    diagnostics.append({"type": kind, "code": metric, "status": status, "reason": reason, "details": result, **extra})
    if status == "triggered":
        explanations = {
            "time_series": ("经营指标出现边际变化", ("同期对照", "经营事件记录")),
            "peer_cross_section": ("公司及同业存在业务结构差异", ("同业样本口径", "分部经营指标")),
            "structural_change": ("经营阶段或行业状态变化", ("连续期经营数据", "经营策略变更")),
            "forecast_surprise": ("实际经营驱动偏离预期假设", ("冻结预测假设", "业绩变动归因")),
        }
        explanation, checks = explanations[kind]
        hypotheses = [
            _hypothesis("H1", explanation, checks, "统一范围与时点后偏离消失"),
            _hypothesis("H2", "统计范围、一次性因素或披露口径影响", ("原始披露", "统计口径核对"),
                        "原始披露确认口径稳定且调整后偏离仍存在"),
        ]
        events.append(_event(case, kind, metric, "medium", readings, details=result, hypotheses=hypotheses, **extra))


def _time_series(panel: Panel, events: list, diagnostics: list):
    case = panel.case
    target = panel.target
    for test in case.time_series:
        current = panel.get(test.metric, target)
        stride = 12 if test.seasonal else panel.step
        history = panel.history(test.metric, target, test.window, stride, current.unit)
        reason = current.issue or ("insufficient_history" if len(history) < test.min_history else None)
        details = outlier(current.value, [item.value for item in history], test.threshold, test.min_movement) if not reason else None
        _stat_event(case, events, diagnostics, "time_series", test.metric, [current, *history], details, reason,
                    seasonal=test.seasonal)
        if test.cusum_span is not None:
            recent = [panel.get(test.metric, target - k * panel.step) for k in reversed(range(test.cusum_span))]
            history = panel.history(test.metric, target - (test.cusum_span - 1) * panel.step,
                                    test.window, panel.step, current.unit)
            if any(item.value is None or item.unit != current.unit for item in recent):
                reason, result = "incomplete_or_incomparable_recent_periods", None
            elif len(history) < test.min_history:
                reason, result = "insufficient_history", None
            else:
                reason = None
                result = cusum([item.value for item in recent], [item.value for item in history],
                               test.cusum_threshold, test.min_movement)
            _stat_event(case, events, diagnostics, "structural_change", test.metric, recent + history, result, reason)


def _peer_tests(panel: Panel, events: list, diagnostics: list) -> dict:
    accepted = {}
    case = panel.case
    for test in case.peer_tests:
        current = panel.get(test.metric, panel.target)
        cohort = []
        excluded = {}
        for peer in test.peers:
            reason = None
            if peer.entity_id == case.entity_id:
                reason = "target_in_peer_set"
            elif peer.cohort != test.cohort or peer.period_end != case.target_period:
                reason = "cohort_or_period_mismatch"
            elif peer.point.unit != current.unit:
                reason = "unit_mismatch"
            else:
                reading = _reading(peer.point, peer.period_end, case.as_of, peer.entity_id)
                reason = reading.issue
                if reason is None:
                    cohort.append(reading)
            if reason:
                excluded[peer.entity_id] = reason
        reason = current.issue or ("insufficient_peers" if len(cohort) < test.minimum_peers else None)
        details = outlier(current.value, [item.value for item in cohort], test.threshold, test.min_movement) if not reason else None
        _stat_event(case, events, diagnostics, "peer_cross_section", test.metric, [current, *cohort], details, reason,
                    cohort=test.cohort, excluded_peers=excluded, peer_count=len(cohort))
        if reason is None:
            accepted[test.metric] = current, cohort
    return accepted


def _expectations(panel: Panel, events: list, diagnostics: list):
    case = panel.case
    for expected in case.expectations:
        current = panel.get(expected.metric, panel.target)
        reason = current.issue
        details = None
        visible = expected.evidence.available_on <= case.as_of
        if not visible:
            reason = "expectation_unavailable_as_of"
        if reason is None:
            if current.unit != expected.unit:
                reason = "unit_mismatch"
            elif (expected.first_actual_release < case.target_period or expected.first_actual_release > case.as_of
                  or expected.first_actual_release > max(date.fromisoformat(ref["available_on"])
                                                         for ref in current.evidence[0]["references"])):
                reason = "initial_release_inconsistent"
            else:
                difference = current.value - expected.expected
                relative = (difference / abs(expected.expected)
                            if abs(expected.expected) >= expected.min_movement else None)
                details = {
                    "triggered": abs(difference) >= expected.min_movement
                    and (relative is None or abs(relative) >= expected.relative_threshold),
                    "actual": current.value, "expected": expected.expected, "difference": difference,
                    "relative_surprise": relative, "min_movement": expected.min_movement,
                    "relative_threshold": expected.relative_threshold,
                    "comparison_mode": "absolute" if relative is None else "relative_and_absolute",
                }
        _stat_event(case, events, diagnostics, "forecast_surprise", expected.metric, [current], details, reason,
                    frozen_expectation=expected.model_dump(mode="json") if visible else None)


def _value_screen(case: ScreeningCase, peers: dict) -> dict | None:
    if not case.value_dimensions:
        return None
    total = sum(item.weight for item in case.value_dimensions)
    columns = []
    weighted = coverage = Decimal(0)
    for dimension in case.value_dimensions:
        found = peers.get(dimension.metric)
        score = None
        evidence = []
        if found is not None:
            current, cohort = found
            lower = sum(item.value < current.value for item in cohort)
            ties = sum(item.value == current.value for item in cohort)
            rank = (Decimal(lower) + Decimal(".5") * ties) * 100 / len(cohort)
            score = rank if dimension.direction == "higher" else 100 - rank
            coverage += dimension.weight
            weighted += score * dimension.weight
            evidence = _evidence([current, *cohort])
        columns.append({**dimension.model_dump(mode="json"), "peer_relative_score": score, "evidence": evidence})
    return {"status": "complete" if coverage == total else "insufficient_coverage",
            "peer_relative_score": weighted / total if coverage == total else None,
            "weight_coverage": coverage / total, "dimensions": columns}


def screen(case: ScreeningCase) -> dict:
    panel = Panel(case)
    with localcontext() as context:
        context.prec = 48
        events, diagnostics = _rule_events(panel)
        _time_series(panel, events, diagnostics)
        cohorts = _peer_tests(panel, events, diagnostics)
        _expectations(panel, events, diagnostics)
        value = _value_screen(case, cohorts)
    quality = []
    for frame in sorted(case.frames, key=lambda row: row.period_end):
        for point in frame.points:
            reason = _point_status(point, frame.period_end, case.as_of)
            if reason not in (None, "missing_value"):
                quality.append({"metric": point.metric, "period_end": frame.period_end.isoformat(),
                                "reason": reason, "quality_flags": point.quality_flags})
    return {
        "engine_version": "1.0.0", "entity_id": case.entity_id, "industry": case.industry,
        "scope": case.scope, "data_kind": case.data_kind, "frequency": case.frequency,
        "target_period": case.target_period.isoformat(), "as_of": case.as_of.isoformat(),
        "events": events, "quality_issues": quality, "diagnostics": diagnostics, "value_screen": value,
        "anomaly_severity": max((event["severity"] for event in events), key=SEVERITY.get, default=None),
    }
