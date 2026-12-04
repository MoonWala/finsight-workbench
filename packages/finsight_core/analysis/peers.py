from datetime import date
from decimal import localcontext
from statistics import median

from finsight_core.analysis.company import analyze_company
from finsight_core.analysis.industry import Evidence
from finsight_core.contracts import Contract, DataKind, Identifier
from finsight_core.warehouse import WarehouseProvider


class CompanyProfile(Contract):
    entity_id: Identifier
    primary_product: Identifier
    revenue_model: Identifier
    geography: Identifier
    company_size: Identifier
    development_stage: Identifier
    capital_structure: Identifier
    source: Evidence


class Profiles(Contract):
    data_kind: DataKind
    companies: tuple[CompanyProfile, ...]


DIMENSIONS = ("primary_product", "revenue_model", "geography", "company_size",
              "development_stage", "capital_structure")


def _review(target: str, peers: tuple[str, ...], profiles: Profiles | None, as_of: date, data_kind: str) -> dict:
    if profiles is None:
        return {"basis": "user_selected", "profiles": "not_supplied"}
    if profiles.data_kind != data_kind:
        raise ValueError("peer profiles and financials must use the same data kind")
    by_id = {item.entity_id: item for item in profiles.companies}
    if len(by_id) != len(profiles.companies):
        raise ValueError("peer profile IDs must be unique")
    active = {key: value for key, value in by_id.items() if value.source.available_on <= as_of}
    a = active.get(target)
    comparisons = {}
    for peer in peers:
        b = active.get(peer)
        if a is None or b is None:
            comparisons[peer] = {"status": "profile_unavailable_as_of"}
            continue
        comparisons[peer] = {
            "status": "profile_review",
            "dimensions": {name: {"target": getattr(a, name), "peer": getattr(b, name),
                                  "matches": getattr(a, name).casefold() == getattr(b, name).casefold()}
                           for name in DIMENSIONS},
            "sources": [a.source.model_dump(mode="json"), b.source.model_dump(mode="json")],
        }
    return {"basis": "user_selected", "profiles": comparisons}


def benchmark(provider: WarehouseProvider, target: str, peers: tuple[str, ...], end: date,
              as_of: date, period_type: str, consolidation: str, start: date | None = None,
              profiles: Profiles | None = None) -> dict:
    if not peers or len(set(peers)) != len(peers) or target in peers:
        raise ValueError("benchmark requires unique peers other than the target")
    base = analyze_company(provider, target, end, as_of, period_type, consolidation, start)
    if base["status"] != "ok":
        return {"status": "data_insufficient", "target": base, "peer_ids": list(peers)}
    start_date = date.fromisoformat(base["period_start"])
    selected, excluded = {}, {}
    for peer in peers:
        view = analyze_company(provider, peer, end, as_of, period_type, consolidation, start_date)
        if view["status"] != "ok":
            excluded[peer] = "no_matching_period"
        elif (view["currency"], view["data_kind"]) != (base["currency"], base["data_kind"]):
            excluded[peer] = "currency_or_data_kind_mismatch"
        else:
            selected[peer] = view
    indexed = {peer: {line["metric_id"]: line for line in row["metrics"]} for peer, row in selected.items()}
    with localcontext() as context:
        context.prec = 48
        matrix = []
        for line in base["metrics"]:
            metric = line["metric_id"]
            peers_values = {peer: metrics[metric]["value"] for peer, metrics in indexed.items()}
            usable = [value for value in peers_values.values() if value is not None]
            middle = median(usable) if usable else None
            matrix.append({
                "metric_id": metric, "unit": line["unit"], "target_value": line["value"],
                "peer_values": peers_values, "peer_count": len(usable), "peer_median": middle,
                "difference_to_median": (line["value"] - middle
                                         if line["value"] is not None and middle is not None else None),
            })
    return {
        "status": "ok" if selected else "no_comparable_peers",
        "target": base, "peers": selected, "excluded": excluded, "matrix": matrix,
        "comparability": _review(target, peers, profiles, as_of, base["data_kind"]),
    }
