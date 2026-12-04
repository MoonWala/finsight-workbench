import argparse
from datetime import date
from pathlib import Path

from finsight_core.contracts import DataKind
from finsight_core.knowledge.library import (
    DocumentMetadata, EvidenceQuery, get_document, ingest_pdf, list_documents, search_evidence,
)
from finsight_core.knowledge.methodology import draft_methods, search_methods
from finsight_core.knowledge.packs import industry_packs, resolve_pack


def knowledge_command(argv: list[str]) -> dict:
    parser = argparse.ArgumentParser(prog="finsight knowledge", description="Research PDF evidence and methodology")
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("ingest", help="Import a PDF with source and release metadata")
    ingest.add_argument("--db", type=Path, required=True)
    ingest.add_argument("pdf", type=Path)
    ingest.add_argument("--title", required=True)
    ingest.add_argument("--publisher", required=True)
    ingest.add_argument("--analyst", action="append", default=[])
    ingest.add_argument("--published-on", type=date.fromisoformat, required=True)
    ingest.add_argument("--origin", required=True)
    ingest.add_argument("--source-type", required=True,
                        choices=("research_report", "issuer_disclosure", "official_statistics", "other"))
    ingest.add_argument("--industry", required=True)
    ingest.add_argument("--report-type", required=True)
    ingest.add_argument("--data-kind", type=DataKind, choices=list(DataKind), required=True)
    ingest.add_argument("--aligned-tables", action="store_true")
    listing = commands.add_parser("list", help="List stored documents and page coverage")
    listing.add_argument("--db", type=Path, required=True)
    page = commands.add_parser("page", help="Locate evidence on its original PDF page")
    page.add_argument("--db", type=Path, required=True)
    page.add_argument("document_id")
    page.add_argument("--page", type=int)
    search = commands.add_parser("search", help="Search unverified evidence by publication cutoff")
    search.add_argument("--db", type=Path, required=True)
    search.add_argument("text")
    search.add_argument("--as-of", type=date.fromisoformat, required=True)
    search.add_argument("--industry")
    search.add_argument("--source-type")
    search.add_argument("--document-id")
    search.add_argument("--kind", choices=("paragraph", "heading", "contents", "caption", "source_note", "risk", "table"))
    search.add_argument("--limit", type=int, default=10)
    methods = commands.add_parser("methods", help="Search curated research methods separately from facts")
    methods.add_argument("--search", default="")
    methods.add_argument("--industry")
    draft = commands.add_parser("draft", help="Generate a research-method draft from PDF keyword anchors")
    draft.add_argument("--db", type=Path, required=True)
    draft.add_argument("document_id")
    pack = commands.add_parser("pack", help="Load generic and specialized industry configurations")
    pack.add_argument("industry", nargs="?")
    args = parser.parse_args(argv)

    match args.command:
        case "ingest":
            metadata = DocumentMetadata(
                title=args.title, publisher=args.publisher, analysts=tuple(args.analyst),
                published_on=args.published_on, origin=args.origin, source_type=args.source_type,
                industry=args.industry, report_type=args.report_type, data_kind=args.data_kind,
            )
            return ingest_pdf(args.db, args.pdf, metadata, aligned=args.aligned_tables)
        case "list":
            return {"documents": list_documents(args.db)}
        case "page":
            return get_document(args.db, args.document_id, args.page)
        case "search":
            query = EvidenceQuery(
                text=args.text, as_of=args.as_of, industry=args.industry, document_id=args.document_id,
                source_type=args.source_type, kind=args.kind, limit=args.limit,
            )
            return {"as_of": args.as_of.isoformat(), "evidence": search_evidence(args.db, query)}
        case "methods":
            return {"methods": search_methods(args.search, args.industry)}
        case "draft":
            return draft_methods(args.db, args.document_id)
        case "pack":
            if args.industry:
                return resolve_pack(args.industry)
            return {"packs": [{"industry_id": item.industry_id, "title": item.title, "version": item.version}
                              for item in industry_packs()]}
