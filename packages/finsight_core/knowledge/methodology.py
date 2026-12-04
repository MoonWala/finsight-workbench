import json
from datetime import date
from functools import cache
from importlib.resources import files
from pathlib import Path

from pydantic import Field, HttpUrl

from finsight_core.contracts import Contract, Identifier
from finsight_core.knowledge.library import EvidenceQuery, get_document, search_evidence, searchable


class Reference(Contract):
    title: Identifier
    publisher: Identifier
    published_on: date
    url: HttpUrl
    pages: tuple[int, ...]
    scope: Identifier


class MethodCard(Contract):
    method_id: Identifier
    title: Identifier
    industry: Identifier
    report_type: Identifier
    research_questions: tuple[Identifier, ...] = Field(min_length=1)
    methods: tuple[Identifier, ...] = Field(min_length=1)
    indicators: tuple[Identifier, ...]
    charts: tuple[Identifier, ...]
    evidence_requirements: tuple[Identifier, ...]
    limitations: tuple[Identifier, ...]
    keywords: tuple[Identifier, ...] = Field(min_length=1)
    sources: tuple[Reference, ...] = Field(min_length=1)


@cache
def method_cards() -> tuple[MethodCard, ...]:
    root = files("finsight_core").joinpath("research_assets")
    records = json.loads(root.joinpath("methods.json").read_text(encoding="utf-8"))
    cards = tuple(MethodCard.model_validate(item) for item in records)
    if len({card.method_id for card in cards}) != len(cards):
        raise ValueError("duplicate research method ID")
    return cards


def search_methods(query: str, industry: str | None = None) -> list[dict]:
    terms = searchable(query).split()
    results = []
    for card in method_cards():
        if industry is not None and industry != card.industry:
            continue
        content = searchable(" ".join((card.method_id, card.title, *card.keywords,
                                       *card.methods, *card.indicators, *card.research_questions)))
        if all(term in content for term in terms):
            results.append(card.model_dump(mode="json"))
    return results


def draft_methods(database: Path, document_id: str) -> dict:
    document = get_document(database, document_id)
    metadata = document["metadata"]
    if metadata["source_type"] != "research_report":
        raise ValueError("draft method extraction expects a research report")
    suggestions = []
    for card in method_cards():
        if card.industry != metadata["industry"]:
            continue
        anchors = {}
        for keyword in card.keywords:
            hits = search_evidence(database, EvidenceQuery(
                text=keyword, as_of=date.fromisoformat(metadata["published_on"]),
                document_id=document_id, limit=2,
            ))
            for hit in hits:
                anchors[hit["region_id"]] = {
                    key: hit[key] for key in ("region_id", "page", "bbox", "kind", "evidence_type")
                }
        if anchors:
            suggestions.append({
                "method_id": card.method_id, "title": card.title,
                "candidate_questions": card.research_questions, "candidate_indicators": card.indicators,
                "candidate_charts": card.charts, "evidence_requirements": card.evidence_requirements,
                "anchors": list(anchors.values()),
            })
    return {"document_id": document_id, "industry": metadata["industry"], "report_type": metadata["report_type"],
            "status": "unreviewed_draft", "suggestions": suggestions}
