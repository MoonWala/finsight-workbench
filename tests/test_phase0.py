import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from openpyxl import Workbook

from finsight_core.cli import main
from finsight_core.contracts import Capability, DataKind
from finsight_core.metrics import calculate_metrics
from finsight_core.providers.base import NotSupportedError
from finsight_core.providers.file_provider import FileProvider


FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_financials.csv"


def test_end_to_end_with_lineage_and_idempotent_snapshot(tmp_path, capsys):
    db = tmp_path / "sample.duckdb"
    arguments = [
        str(FIXTURE), "--entity", "SYNTHETIC", "--start", "2024-01-01",
        "--as-of", "2025-04-01", "--data-kind", "test", "--origin",
        "Synthetic fixture", "--db", str(db),
    ]
    assert main(arguments) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["data_kind"] == "test"
    assert len(output["metrics"]) == 1
    metrics = output["metrics"][0]["metrics"]
    assert [Decimal(metric["value"]) for metric in metrics] == list(map(
        Decimal, ["0.25", "0.4", "0.5", "1.5"]
    ))
    assert [ref["locator"] for ref in metrics[0]["inputs"]] == ["CSV:row 3", "CSV:row 2"]
    assert all(ref["source_id"] == output["source"]["source_id"] for ref in metrics[0]["inputs"])
    assert main(arguments) == 0
    assert json.loads(capsys.readouterr().out) == output
    with duckdb.connect(str(db), read_only=True) as connection:
        original, payload = connection.execute(
            "SELECT original_content, validated_payload FROM source_snapshot"
        ).fetchone()
        assert original == FIXTURE.read_bytes()
        assert len(json.loads(payload)["rows"]) == 3
        assert connection.execute("SELECT count(*) FROM source_snapshot").fetchone() == (1,)
    arguments[arguments.index("test")] = "real"
    assert main(arguments) == 1
    assert "reserved for test" in capsys.readouterr().err


def test_point_in_time_revision_and_unsupported_methods():
    provider = FileProvider(FIXTURE, DataKind.TEST, "Synthetic fixture")
    args = ("SYNTHETIC", date(2023, 1, 1), date(2024, 12, 31))
    assert provider.capabilities() == {Capability.FINANCIALS}
    with pytest.raises(NotSupportedError, match="market_data"):
        provider.get_market_data(*args)
    assert provider.get_financials(*args, date(2024, 3, 29)) == ()
    assert provider.get_financials(*args, date(2025, 6, 1))[-1].financial.revision_id == "original"
    visible = provider.get_financials(*args, date(2025, 6, 2))
    assert visible[-1].financial.revision_id == "revision-1"
    assert Decimal(calculate_metrics(visible)[-1]["metrics"][0]["value"]) == Decimal("0.30")


def test_read_xlsx_and_normalize_units(tmp_path):
    wb = Workbook()
    sheet = wb.active
    sheet.title = "Data"
    with FIXTURE.open() as stream:
        header, first, second, _ = list(csv.reader(stream))
    first[8] = "ten_thousand"
    first[10] = 10_000
    first[1] = date.fromisoformat(first[1])
    sheet.append(header)
    sheet.append(first)
    sheet.append(second)
    file = tmp_path / "financials.xlsx"
    wb.save(file)
    provider = FileProvider(file, DataKind.TEST, "Generated workbook", "Data")
    metrics = calculate_metrics(provider.get_financials("SYNTHETIC", date.min, date.max, date.max))
    assert Decimal(metrics[-1]["metrics"][0]["value"]) == Decimal("0.25")
    assert metrics[-1]["metrics"][0]["inputs"][1]["locator"] == "Data:row 2"


@pytest.mark.parametrize("column,value,error", [
    ("available_at", "2020-01-01", "period dates"),
    ("revenue", "NaN", "revenue"),
    ("unit", "billion", "unit"),
])
def test_invalid_financial_rows(tmp_path, column, value, error):
    with FIXTURE.open() as stream:
        header, row, *_ = list(csv.reader(stream))
    row[header.index(column)] = value
    file = tmp_path / "bad.csv"
    with file.open("w", newline="") as stream:
        csv.writer(stream).writerows([header, row])
    with pytest.raises(ValueError, match=error):
        FileProvider(file, DataKind.TEST, "Bad test case")


def test_duplicate_rows_fail_validation(tmp_path):
    file = tmp_path / "duplicate.csv"
    content = FIXTURE.read_text()
    file.write_text(content + content.splitlines()[1] + "\n")
    with pytest.raises(ValueError, match="duplicate revision"):
        FileProvider(file, DataKind.TEST, "Duplicate test case")


def test_missing_values_and_nonpositive_denominators():
    version = FileProvider(FIXTURE, DataKind.TEST, "Synthetic fixture").observations[0]
    row = version.financial.model_copy(update={"revenue": None, "total_assets": 0, "net_profit": -1})
    metrics = calculate_metrics((version.model_copy(update={"financial": row}),))[0]["metrics"]
    assert [metric["status"] for metric in metrics] == [
        "missing_comparable_period", "missing_input", "zero_denominator", "negative_denominator"
    ]
    assert all(metric["value"] is None for metric in metrics)
