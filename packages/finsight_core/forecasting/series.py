from calendar import monthrange
from datetime import date
from decimal import Decimal, localcontext
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from finsight_core.anomalies.contracts import Reference, STEP, month_index
from finsight_core.contracts import Amount, Contract, DataKind, Identifier


MODEL_NAMES = Literal["naive", "seasonal_naive", "linear_trend", "exponential_smoothing"]


def shift_period(value: date, months: int) -> date:
    year, month = divmod(month_index(value) + months, 12)
    return date(year, month + 1, monthrange(year, month + 1)[1])


class Vintage(Contract):
    period_end: date
    revision_id: Identifier
    value: Amount
    evidence: Reference

    @model_validator(mode="after")
    def check_release(self) -> Self:
        if self.evidence.available_on < self.period_end:
            raise ValueError("actual observation is available before its period ends")
        return self


class Series(Contract):
    entity_id: Identifier
    metric: Identifier
    unit: Identifier
    scope: Identifier
    data_kind: DataKind
    frequency: Literal["monthly", "quarterly", "annual"]
    observations: tuple[Vintage, ...] = Field(min_length=1)

    @property
    def step(self) -> int:
        return STEP[self.frequency]

    def check_period(self, period: date):
        earliest = self.observations[0].period_end
        if period.day != monthrange(period.year, period.month)[1] or (
            month_index(period) - month_index(earliest)
        ) % self.step:
            raise ValueError("period must share series cadence and fall on a calendar month end")

    @model_validator(mode="after")
    def check_vintages(self) -> Self:
        versions, releases = set(), set()
        for item in self.observations:
            self.check_period(item.period_end)
            version = item.period_end, item.revision_id
            release = item.period_end, item.evidence.available_on
            if version in versions or release in releases:
                raise ValueError("duplicate revision or ambiguous same-day vintage")
            versions.add(version)
            releases.add(release)
        return self

    def visible(self, cutoff: date, through: date) -> dict[date, Vintage]:
        selected = {}
        for item in sorted(self.observations, key=lambda row: row.evidence.available_on):
            if item.period_end <= through and item.evidence.available_on <= cutoff:
                selected[item.period_end] = item
        return selected

    def actual(self, target: date, cutoff: date, policy: str) -> Vintage | None:
        choices = [item for item in self.observations
                   if item.period_end == target and item.evidence.available_on <= cutoff]
        if not choices:
            return None
        choose = min if policy == "first_release" else max
        return choose(choices, key=lambda item: item.evidence.available_on)


class Model(Contract):
    method: MODEL_NAMES
    min_history: int | None = Field(default=None, ge=1)
    max_history: int | None = Field(default=None, ge=1)
    alpha: Annotated[Amount, Field(gt=0, le=1)] | None = None
    season_length: int | None = Field(default=None, ge=2)

    @model_validator(mode="after")
    def checks(self) -> Self:
        if self.alpha is not None and self.method != "exponential_smoothing":
            raise ValueError("alpha is only used by exponential_smoothing")
        if self.season_length is not None and self.method != "seasonal_naive":
            raise ValueError("season length is only used by seasonal_naive")
        if self.max_history is not None and self.max_history < self.minimum:
            raise ValueError("max_history is below the model minimum history")
        return self

    @property
    def minimum(self):
        floor = {"linear_trend": 3, "exponential_smoothing": 2}.get(self.method, 1)
        return max(floor, self.min_history or 1)


class SeriesForecast(Contract):
    series: Series
    as_of: date
    origin_period: date
    horizon: int = Field(ge=1, le=60)
    model: Model

    @model_validator(mode="after")
    def valid_origin(self) -> Self:
        self.series.check_period(self.origin_period)
        if not self.origin_period <= self.as_of < shift_period(self.origin_period, self.series.step):
            raise ValueError("forecast decision must be on or after origin and before first target period ends")
        return self


class Fold(Contract):
    origin_period: date
    decision_on: date


class Backtest(Contract):
    series: Series
    evaluation_as_of: date
    actual_vintage: Literal["first_release", "latest_as_of"] = "first_release"
    horizon: int = Field(default=1, ge=1, le=60)
    models: tuple[Model, ...] = Field(min_length=1)
    folds: tuple[Fold, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_folds(self) -> Self:
        methods = [model.method for model in self.models]
        if len(set(methods)) != len(methods):
            raise ValueError("backtest methods must be unique")
        dates = [(fold.origin_period, fold.decision_on) for fold in self.folds]
        if dates != sorted(dates) or len({origin for origin, _ in dates}) != len(dates):
            raise ValueError("backtest origins must be unique and chronologically ordered")
        if any(before.decision_on >= after.decision_on for before, after in zip(self.folds, self.folds[1:])):
            raise ValueError("fold decision dates must strictly advance")
        for fold in self.folds:
            self.series.check_period(fold.origin_period)
            first_target = shift_period(fold.origin_period, self.series.step)
            target = shift_period(fold.origin_period, self.horizon * self.series.step)
            if not (fold.origin_period <= fold.decision_on < first_target and target <= self.evaluation_as_of):
                raise ValueError("each fold requires origin <= decision < first target and scored target <= evaluation cutoff")
        return self


def _estimate(series: Series, model: Model, visible: dict[date, Vintage], target: date) -> dict:
    training = [visible[period] for period in sorted(visible)]
    if model.max_history is not None:
        training = training[-model.max_history:]
    params = {}
    value = None
    if len(training) >= model.minimum:
        if model.method == "naive":
            training = training[-1:]
            value = training[0].value
        elif model.method == "seasonal_naive":
            season = model.season_length or 12 // series.step
            params["season_length"] = season
            matches = [item for item in training
                       if (month_index(target) - month_index(item.period_end)) % (season * series.step) == 0]
            if matches:
                training = matches[-1:]
                value = training[0].value
        elif model.method == "linear_trend":
            base = month_index(training[0].period_end)
            x = [Decimal((month_index(item.period_end) - base) // series.step) for item in training]
            y = [item.value for item in training]
            fixed_x, fixed_y = sum(x) / len(x), sum(y) / len(y)
            slope = sum((a - fixed_x) * (b - fixed_y) for a, b in zip(x, y, strict=True))
            slope /= sum((a - fixed_x) ** 2 for a in x)
            intercept = fixed_y - slope * fixed_x
            value = intercept + slope * ((month_index(target) - base) // series.step)
            params = {"base_period": training[0].period_end.isoformat(), "intercept": intercept, "slope": slope}
        else:
            alpha = model.alpha if model.alpha is not None else Decimal(".3")
            value = training[0].value
            for item in training[1:]:
                value = alpha * item.value + (1 - alpha) * value
            params = {"alpha": alpha, "gap_policy": "update_on_available_observations"}
    return {
        "target_period": target.isoformat(), "prediction": value,
        "status": "ok" if value is not None else "insufficient_history",
        "effective_parameters": params, "training": [item.model_dump(mode="json") for item in training],
    }


def predict(case: SeriesForecast) -> dict:
    visible = case.series.visible(case.as_of, case.origin_period)
    with localcontext() as context:
        context.prec = 48
        results = [_estimate(case.series, case.model, visible,
                             shift_period(case.origin_period, level * case.series.step))
                   for level in range(1, case.horizon + 1)]
    return {"entity_id": case.series.entity_id, "metric": case.series.metric, "unit": case.series.unit,
            "as_of": case.as_of.isoformat(), "model": case.model.model_dump(mode="json"), "forecasts": results}


def errors(records: list[dict]) -> dict:
    if not records:
        return {"count": 0, "mae": None, "rmse": None, "wape": None}
    deviations = [row["prediction"] - row["actual_value"] for row in records]
    absolute = sum(abs(value) for value in deviations)
    denominator = sum(abs(row["actual_value"]) for row in records)
    return {"count": len(records), "mae": absolute / len(records),
            "rmse": (sum(value * value for value in deviations) / len(records)).sqrt(),
            "wape": absolute / denominator if denominator else None}


def backtest(case: Backtest) -> dict:
    models = list(case.models)
    if not any(model.method == "naive" for model in models):
        models.insert(0, Model(method="naive"))
    results = {model.method: [] for model in models}
    with localcontext() as context:
        context.prec = 48
        for fold in case.folds:
            target = shift_period(fold.origin_period, case.horizon * case.series.step)
            visible = case.series.visible(fold.decision_on, fold.origin_period)
            actual = case.series.actual(target, case.evaluation_as_of, case.actual_vintage)
            for model in models:
                item = _estimate(case.series, model, visible, target)
                item.update(origin_period=fold.origin_period.isoformat(), decision_on=fold.decision_on.isoformat(),
                            actual=actual.model_dump(mode="json") if actual else None,
                            actual_value=actual.value if actual else None)
                if actual is None and item["status"] == "ok":
                    item["status"] = "missing_actual"
                results[model.method].append(item)
        shared = [index for index in range(len(case.folds))
                  if all(rows[index]["status"] == "ok" for rows in results.values())]
        totals = {name: {"own": errors([row for row in rows if row["status"] == "ok"]),
                         "comparable": errors([rows[index] for index in shared])} for name, rows in results.items()}
    return {
        "entity_id": case.series.entity_id, "metric": case.series.metric, "unit": case.series.unit,
        "evaluation_as_of": case.evaluation_as_of.isoformat(), "actual_vintage": case.actual_vintage,
        "horizon": case.horizon, "comparable_folds": len(shared), "scores": totals, "models": results,
        "model_specs": [model.model_dump(mode="json") for model in models],
    }
