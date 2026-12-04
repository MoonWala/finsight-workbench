import csv
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path

from openpyxl import load_workbook
from pydantic import ValidationError

from finsight_core.contracts import Capability, DataKind, FinancialRecord, Observation, Source
from finsight_core.providers.base import DataProvider


DATE_FIELDS = ("period_start", "period_end", "published_at", "available_at")


class FileProvider(DataProvider):
    def __init__(self, path: Path, data_kind: DataKind, origin: str, sheet: str | None = None):
        self.content = path.read_bytes()
        digest = sha256(self.content).hexdigest()
        self.source = Source(
            source_id=f"sha256:{digest}", name=path.name, sha256=digest,
            data_kind=data_kind, origin=origin,
        )
        self.observations = self._read(path.suffix.lower(), self.content, sheet)

    def capabilities(self) -> frozenset[Capability]:
        return frozenset({Capability.FINANCIALS})

    def get_financials(
        self, entity_id: str, start: date, end: date, as_of: date
    ) -> tuple[Observation, ...]:
        if start > end:
            raise ValueError("start must be on or before end")
        visible = {}
        for observation in self.observations:
            row = observation.financial
            if row.entity_id != entity_id or not start <= row.period_end <= end or row.available_at > as_of:
                continue
            key = observation.period_key
            previous = visible.get(key)
            if previous is None or row.available_at > previous.financial.available_at:
                visible[key] = observation
        return tuple(visible[key] for key in sorted(visible))

    def _read(self, suffix: str, content: bytes, sheet: str | None) -> tuple[Observation, ...]:
        if suffix == ".csv":
            if sheet is not None:
                raise ValueError("sheet applies only to XLSX")
            rows = csv.reader(StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
            return self._parse(rows, "CSV")
        if suffix == ".xlsx":
            workbook = load_workbook(BytesIO(content), read_only=True, data_only=False)
            try:
                worksheet = workbook[sheet] if sheet is not None else workbook.active
                return self._parse(worksheet.iter_rows(values_only=True), worksheet.title)
            finally:
                workbook.close()
        raise ValueError("expected a UTF-8 CSV or XLSX file")

    def _parse(self, rows, location: str) -> tuple[Observation, ...]:
        rows = iter(rows)
        header = [str(cell).strip() if cell is not None else "" for cell in next(rows, ())]
        fields = FinancialRecord.model_fields
        required = {name for name, field in fields.items() if field.is_required()}
        if len(set(header)) != len(header) or set(header) - fields.keys() or required - set(header):
            raise ValueError(f"{location}: invalid, duplicate, or missing header columns")
        observations = []
        versions = set()
        availability = set()
        for number, cells in enumerate(rows, start=2):
            if all(cell is None or cell == "" for cell in cells):
                continue
            locator = f"{location}:row {number}"
            if len(cells) != len(header):
                raise ValueError(f"{locator}: expected {len(header)} columns")
            values = {key: self._normalize(value) for key, value in zip(header, cells)}
            for field in DATE_FIELDS:
                try:
                    values[field] = self._date_field(values[field])
                except ValueError as error:
                    raise ValueError(f"{locator}: {field} must be an ISO date (YYYY-MM-DD)") from error
            try:
                row = FinancialRecord.model_validate(values)
            except ValidationError as error:
                details = ", ".join(".".join(map(str, item["loc"])) or "period dates"
                                    for item in error.errors(include_input=False))
                raise ValueError(f"{locator}: invalid values for {details}") from error
            observation = Observation(source=self.source, locator=locator, financial=row)
            version = (observation.period_key, row.revision_id)
            as_of_key = (observation.period_key, row.available_at)
            if version in versions or as_of_key in availability:
                raise ValueError(f"{locator}: duplicate revision or ambiguous availability date")
            versions.add(version)
            availability.add(as_of_key)
            observations.append(observation)
        if not observations:
            raise ValueError(f"{location}: no records")
        return tuple(observations)

    @staticmethod
    def _date_field(value):
        if type(value) is date:
            return value
        if isinstance(value, str):
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        raise ValueError("expected date")

    @staticmethod
    def _normalize(value):
        if isinstance(value, datetime) and value.time() == datetime.min.time():
            return value.date()
        if isinstance(value, str):
            return value.strip() or None
        return value
