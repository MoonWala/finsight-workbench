import json
from datetime import date
from hashlib import sha256

import duckdb
import pytest

from finsight_core.cli import main
from finsight_core.contracts import DataKind
from finsight_core.knowledge.library import DocumentMetadata, EvidenceQuery, get_document, ingest_pdf, search_evidence
from finsight_core.knowledge.methodology import draft_methods
from finsight_core.knowledge.packs import resolve_pack
from finsight_core.knowledge.pdf import _kind


def pdf_document(statement: bytes = b"Installed capacity rose in the sample.") -> bytes:
    page_contents = b"""BT /F1 14 Tf 35 760 Td (1. Supply outlook) Tj ET
BT /F1 11 Tf 35 730 Td (Installed capacity rose in the sample.) Tj ET
0.5 w
40 600 m 280 600 l S
40 625 m 280 625 l S
40 650 m 280 650 l S
40 600 m 40 650 l S
160 600 m 160 650 l S
280 600 m 280 650 l S
BT /F1 11 Tf 50 632 Td (Year) Tj ET
BT /F1 11 Tf 170 632 Td (2026E) Tj ET
BT /F1 11 Tf 50 607 Td (Capacity) Tj ET
BT /F1 11 Tf 170 607 Td (42) Tj ET
"""
    page_contents = page_contents.replace(b"Installed capacity rose in the sample.", statement)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(page_contents), page_contents),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>",
    ]
    payload = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(payload))
        payload.extend(b"%d 0 obj\n%s\nendobj\n" % (index, obj))
    start = len(payload)
    payload.extend(b"xref\n0 %d\n0000000000 65535 f \n" % len(offsets))
    for offset in offsets[1:]:
        payload.extend(b"%010d 00000 n \n" % offset)
    payload.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offsets), start))
    return bytes(payload)


@pytest.fixture
def report(tmp_path):
    pytest.importorskip("pdfplumber")
    path = tmp_path / "synthetic.pdf"
    path.write_bytes(pdf_document())
    metadata = DocumentMetadata(
        title="Synthetic report", publisher="Test source", published_on=date(2026, 7, 1),
        origin="Synthetic fixture", source_type="research_report", industry="renewable_energy",
        report_type="industry_strategy", data_kind=DataKind.TEST,
    )
    return path, metadata


def test_pdf_import_page_and_table_trace(tmp_path, report):
    db = tmp_path / "knowledge.duckdb"
    source, metadata = report
    first = ingest_pdf(db, source, metadata)
    assert first["document_id"] == sha256(source.read_bytes()).hexdigest()
    assert first["tables"] == 1 and first["pages_without_text"] == [2]
    assert ingest_pdf(db, source, metadata)["already_imported"] is True
    page = get_document(db, first["document_id"], 1)
    table = next(item for item in page["regions"] if item["kind"] == "table")
    assert table["bbox"] == [40, 142, 280, 192]
    assert table["cells"] == [["Year", "2026E"], ["Capacity", "42"]]
    assert table["evidence_type"] == "forecast_candidate"
    assert any(item["kind"] == "paragraph" and item["page"] == 1 for item in page["regions"])
    assert get_document(db, first["document_id"], 2)["pages"][0]["status"] == "no_text_detected"
    with duckdb.connect(str(db), read_only=True) as conn:
        assert conn.execute("SELECT original_content FROM source_document").fetchone()[0] == source.read_bytes()


def test_pdf_search_respects_cutoff_and_returns_same_page_anchor(tmp_path, report, capsys):
    db = tmp_path / "knowledge.duckdb"
    source, metadata = report
    doc_id = ingest_pdf(db, source, metadata)["document_id"]
    query = EvidenceQuery(text="capacity", as_of=date(2026, 6, 30))
    assert search_evidence(db, query) == []
    options = ["knowledge", "search", "--db", str(db), "capacity", "--as-of", "2026-07-01", "--kind", "table"]
    assert main(options) == 0
    hit = json.loads(capsys.readouterr().out)["evidence"][0]
    assert hit["source"]["source_type"] == "research_report"
    assert hit["evidence_type"] == "forecast_candidate"
    assert hit["region_id"] in {item["region_id"] for item in get_document(db, doc_id, hit["page"])["regions"]}
    assert draft_methods(db, doc_id)["status"] == "unreviewed_draft"


def test_protect_pdf_metadata_and_separate_real_and_test(tmp_path, report):
    db = tmp_path / "knowledge.duckdb"
    source, metadata = report
    ingest_pdf(db, source, metadata)
    with pytest.raises(ValueError, match="different metadata"):
        ingest_pdf(db, source, metadata.model_copy(update={"title": "Conflicting title"}))
    with pytest.raises(ValueError, match="reserved for test"):
        ingest_pdf(db, source, metadata.model_copy(update={"data_kind": DataKind.REAL}))
    invalid = tmp_path / "not-a-pdf.bin"
    invalid.write_bytes(b"not a pdf")
    unused_db = tmp_path / "unused.duckdb"
    with pytest.raises(ValueError, match="not a PDF"):
        ingest_pdf(unused_db, invalid, metadata)
    assert not unused_db.exists()
    invalid.write_bytes(b"%PDF-1.4 malformed document")
    with pytest.raises(ValueError, match="unable to parse PDF"):
        ingest_pdf(unused_db, invalid, metadata)
    assert not unused_db.exists()


def test_curated_methods_and_pack_fallback(capsys):
    assert main(["knowledge", "methods", "--industry", "gaming", "--search", "SLG"]) == 0
    cards = json.loads(capsys.readouterr().out)["methods"]
    assert [card["method_id"] for card in cards] == ["slg_cohort_monetization"]
    assert all(card["sources"][0]["pages"] for card in cards)
    for alias, expected in (("整车", "automotive"), ("手游", "gaming"), ("光伏", "renewable_energy")):
        pack = resolve_pack(alias)
        assert pack["specialized"]["industry_id"] == expected
        assert pack["specialized"]["forecast_spec"] and pack["generic"]["industry_id"] == "generic"
    fallback = resolve_pack("未知行业")
    assert fallback["specialized"] is None
    assert fallback["generic"]["forecast_spec"] is None


@pytest.mark.parametrize("line,expected", [
    ("图表： 全球光伏新增装机", "caption"),
    ("图12 国内月度新增装机", "caption"),
    ("1.2 行业景气度 .................... 7", "contents"),
    ("风险提示：供需变化", "risk"),
])
def test_document_layout_categories(line, expected):
    assert _kind(line) == expected
