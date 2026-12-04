import json
import unicodedata
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Literal

import duckdb
from pydantic import Field

from finsight_core.contracts import Contract, DataKind, Identifier
from finsight_core.knowledge.pdf import metadata_hints, parse_pdf
from finsight_core.storage import ensure_data_kind, initialize_raw, write_transaction


class DocumentMetadata(Contract):
    title: Identifier
    publisher: Identifier
    analysts: tuple[Identifier, ...] = ()
    published_on: date
    origin: Identifier
    source_type: Literal["research_report", "issuer_disclosure", "official_statistics", "other"]
    industry: Identifier
    report_type: Identifier
    data_kind: DataKind


class EvidenceQuery(Contract):
    text: Identifier
    as_of: date
    industry: str | None = None
    source_type: str | None = None
    document_id: str | None = None
    kind: str | None = None
    limit: int = Field(default=10, ge=1, le=100)


def searchable(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _initialize(connection):
    initialize_raw(connection)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS source_document (
            document_id VARCHAR PRIMARY KEY,
            filename VARCHAR NOT NULL,
            original_content BLOB NOT NULL,
            imported_at TIMESTAMPTZ NOT NULL DEFAULT current_timestamp,
            published_on DATE NOT NULL,
            metadata JSON NOT NULL,
            parse_profile VARCHAR NOT NULL,
            metadata_hints JSON NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS document_page (
            document_id VARCHAR REFERENCES source_document(document_id),
            page_number INTEGER NOT NULL,
            page_width DOUBLE NOT NULL,
            page_height DOUBLE NOT NULL,
            parse_status VARCHAR NOT NULL,
            PRIMARY KEY (document_id, page_number)
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS evidence_record (
            document_id VARCHAR NOT NULL,
            page_number INTEGER NOT NULL,
            region_index INTEGER NOT NULL,
            kind VARCHAR NOT NULL,
            search_text VARCHAR NOT NULL,
            region JSON NOT NULL,
            PRIMARY KEY (document_id, page_number, region_index),
            FOREIGN KEY (document_id, page_number) REFERENCES document_page(document_id, page_number)
        )
    """)


def ingest_pdf(database: Path, source: Path, metadata: DocumentMetadata, *, aligned: bool = False) -> dict:
    if source.resolve() == database.resolve():
        raise ValueError("database and PDF must use different paths")
    payload = source.read_bytes()
    document_id = sha256(payload).hexdigest()
    profile = "pdfplumber-0.11.8-aligned-v1" if aligned else "pdfplumber-0.11.8-ruled-v1"
    pages = parse_pdf(payload, aligned=aligned)
    hints = metadata_hints(pages[0])
    with write_transaction(database) as connection:
        _initialize(connection)
        ensure_data_kind(connection, metadata.data_kind)
        prior = connection.execute("""
            SELECT metadata, parse_profile FROM source_document WHERE document_id = ?
        """, [document_id]).fetchone()
        if prior is not None:
            if json.loads(prior[0]) != metadata.model_dump(mode="json") or prior[1] != profile:
                raise ValueError("PDF already exists with different metadata or parse profile")
        else:
            connection.execute("""
                INSERT INTO source_document
                    (document_id, filename, original_content, published_on, metadata, parse_profile, metadata_hints)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, [document_id, source.name, payload, metadata.published_on, metadata.model_dump_json(),
                  profile, json.dumps(hints, ensure_ascii=False)])
            for page in pages:
                connection.execute("""
                    INSERT INTO document_page VALUES (?, ?, ?, ?, ?)
                """, [document_id, page.page, page.width, page.height, page.status])
                if page.regions:
                    connection.executemany("INSERT INTO evidence_record VALUES (?, ?, ?, ?, ?, ?)", [
                        (document_id, page.page, index, region.kind, searchable(region.text), region.model_dump_json())
                        for index, region in enumerate(page.regions, start=1)
                    ])
    return {
        "document_id": document_id, "metadata": metadata.model_dump(mode="json"), "parse_profile": profile,
        "pages": len(pages), "regions": sum(len(p.regions) for p in pages),
        "tables": sum(r.kind == "table" for p in pages for r in p.regions),
        "pages_without_text": [p.page for p in pages if p.status == "no_text_detected"],
        "already_imported": prior is not None, "metadata_hints": hints,
    }


def _evidence(document_id: str, index: int, payload: str) -> dict:
    region = json.loads(payload)
    return {**region, "document_id": document_id, "region_id": f"{document_id}:{region['page']}:{index}"}


def get_document(database: Path, document_id: str, page: int | None = None) -> dict:
    with duckdb.connect(str(database), read_only=True) as connection:
        row = connection.execute("""
            SELECT filename, metadata, parse_profile, metadata_hints FROM source_document WHERE document_id = ?
        """, [document_id]).fetchone()
        if row is None:
            raise ValueError("document not found")
        pages = connection.execute("""
            SELECT page_number, page_width, page_height, parse_status FROM document_page
            WHERE document_id = ? AND (?::INT IS NULL OR page_number = ?)
            ORDER BY page_number
        """, [document_id, page, page]).fetchall()
        if not pages:
            raise ValueError("page not found")
        regions = []
        if page is not None:
            regions = connection.execute("""
                SELECT region_index, region FROM evidence_record
                WHERE document_id = ? AND page_number = ? ORDER BY region_index
            """, [document_id, page]).fetchall()
    return {
        "document_id": document_id, "filename": row[0], "metadata": json.loads(row[1]),
        "parse_profile": row[2], "metadata_hints": json.loads(row[3]),
        "pages": [{"page": num, "width": width, "height": height, "status": status}
                  for num, width, height, status in pages],
        "regions": [_evidence(document_id, index, payload) for index, payload in regions],
    }


def original_pdf(database: Path, document_id: str) -> tuple[str, bytes]:
    with duckdb.connect(str(database), read_only=True) as connection:
        row = connection.execute(
            "SELECT filename, original_content FROM source_document WHERE document_id = ?", [document_id],
        ).fetchone()
    if row is None:
        raise ValueError("document not found")
    filename, payload = row
    if sha256(payload).hexdigest() != document_id:
        raise ValueError("document content hash mismatch")
    return filename, payload


def search_evidence(database: Path, query: EvidenceQuery) -> list[dict]:
    tokens = searchable(query.text).split()
    if not tokens:
        raise ValueError("search query is empty")
    with duckdb.connect(str(database), read_only=True) as connection:
        matches = connection.execute("""
            SELECT r.document_id, r.region_index, r.region, d.metadata
            FROM evidence_record r JOIN source_document d USING (document_id)
            WHERE d.published_on <= ?
              AND (?::VARCHAR IS NULL OR (d.metadata->>'$.industry') = ?)
              AND (?::VARCHAR IS NULL OR (d.metadata->>'$.source_type') = ?)
              AND (?::VARCHAR IS NULL OR r.document_id = ?)
              AND (?::VARCHAR IS NULL OR r.kind = ?)
              AND NOT EXISTS (
                  SELECT 1 FROM unnest(?::VARCHAR[]) AS t(token) WHERE NOT contains(r.search_text, t.token)
              )
            ORDER BY contains(r.search_text, ?) DESC, d.published_on DESC,
                     r.document_id, r.page_number, r.region_index
            LIMIT ?
        """, [query.as_of, query.industry, query.industry, query.source_type, query.source_type,
              query.document_id, query.document_id, query.kind, query.kind, tokens,
              searchable(query.text), query.limit]).fetchall()
    return [
        {**_evidence(document_id, index, region), "source": json.loads(metadata)}
        for document_id, index, region, metadata in matches
    ]


def list_documents(database: Path) -> list[dict]:
    with duckdb.connect(str(database), read_only=True) as connection:
        rows = connection.execute("""
            SELECT d.document_id, d.filename, d.metadata, count(p.page_number),
                   count(*) FILTER (WHERE p.parse_status = 'no_text_detected')
            FROM source_document d JOIN document_page p USING (document_id)
            GROUP BY d.document_id, d.filename, d.metadata, d.published_on
            ORDER BY d.published_on DESC, d.document_id
        """).fetchall()
    return [
        {"document_id": document_id, "filename": filename, "metadata": json.loads(metadata),
         "pages": pages, "pages_without_text": missing}
        for document_id, filename, metadata, pages, missing in rows
    ]
