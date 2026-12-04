"""Exercise the local Workbench with the same API used by the browser."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from apps.api.workbench import create_app


def client_at(path):
    return TestClient(create_app(path), base_url="http://127.0.0.1")


def project(client, kind="test", scope="company"):
    response = client.post("/api/projects", json={
        "title": "工作台验收", "objective": "验证从证据到报告的流程", "scope": scope, "mode": "deep", "data_kind": kind,
    })
    assert response.status_code == 201, response.text
    return "/api/projects/" + response.json()["id"]


def test_company_flow_and_history(tmp_path):
    client = client_at(tmp_path)
    path = project(client)
    info = client.get("/api/info").json()
    first_gate = info["workflow"]["steps"][0]["id"]
    assert client.put(path + "/review", json={first_gate: True}).status_code == 200
    csv = client.get("/api/samples/financials").content
    imported = client.post(path + "/financials", params={"filename": "sample.csv", "origin": "受控样本"}, content=csv)
    assert imported.status_code == 200, imported.text
    snap = imported.json()["snapshot_id"]
    assert client.get(f"{path}/snapshots/{snap}").status_code == 200
    observed = client.get(path + "/observations", params={"entity": "A", "as_of": "2025-04-02"})
    assert observed.json()["total"] > 0
    assert all(row["financial"]["available_at"] <= "2025-04-02" for row in observed.json()["rows"])
    planned = client.post(path + "/plan", json={"request": info["sample_request"]})
    assert planned.status_code == 200, planned.text
    plan = planned.json()["plan"]
    flow = client.post(path + "/runs", json=plan)
    assert flow.status_code == 201, flow.text
    run = flow.json()
    assert run["status"] == "COMPLETED"
    run_path = f"{path}/runs/{run['run_id']}"
    audited = client.post(run_path + "/reports?export=false", json={})
    assert audited.json()["audit"]["status"] == "pass", audited.text
    generated = client.post(run_path + "/reports", json={})
    revision = generated.json()["revision"]
    report_path = f"{run_path}/reports/{revision}"
    contents = client.get(report_path).json()
    assert contents["verification"]["status"] == "verified"
    chart = contents["charts"][0]
    claim = contents["evidence"]["claims"][0]
    assert chart["points"][0]["claim_id"]
    assert claim["evidence_ids"]
    assert client.get(f"{report_path}/files/charts/{chart['id']}.csv").status_code == 200
    html = client.get(f"{report_path}/files/research_report.html")
    assert html.status_code == 200 and html.headers["Content-Security-Policy"].startswith("sandbox;")
    new_client = client_at(tmp_path)
    history = new_client.get(path).json()
    assert history["project"]["review"] == {first_gate: True}
    assert {item["run_id"] for item in history["runs"]} == {run["run_id"]}
    assert history["reports"][0]["id"] == revision
    assert new_client.get(run_path).json()["plan"] == plan
    artifact = next(tmp_path.glob(f"*/reports/{run['run_id']}/{revision}/research_report.md"))
    artifact.write_text("modified", encoding="utf-8")
    assert new_client.get(report_path + "/files/research_report.md").status_code == 409


def test_forecast_driver_edits_and_environment_separation(tmp_path):
    client = client_at(tmp_path)
    industry = project(client, scope="industry")
    model = client.get("/api/samples/industry").json()
    baseline = client.post(industry + "/runs", json=model)
    assert baseline.status_code == 201, baseline.text
    model["forecast"]["years"][0]["segments"][0]["drivers"]["penetration"] = "0.5"
    edited = client.post(industry + "/runs", json=model)
    assert edited.status_code == 201, edited.text
    before = baseline.json()["results"]["forecast"]["periods"][0]["market_size"]
    after = edited.json()["results"]["forecast"]["periods"][0]["market_size"]
    assert float(after) > float(before)
    comparison = client.get(industry + "/compare", params={"before": baseline.json()["run_id"], "after": edited.json()["run_id"]})
    assert comparison.status_code == 200, comparison.text
    result = comparison.json()
    assert float(result["points"][0]["difference"]) == 20
    assert result["changes"][0]["pointer"].endswith("/drivers/penetration")
    assert len(client.get(industry).json()["runs"]) == 2
    real = project(client, "real")
    assert client.post(real + "/runs", json=model).status_code == 409
    assert client.post(real + "/sample").status_code == 409
    assert not client.get(real).json()["runs"]
    assert client.post(industry + "/sample", headers={"origin": "https://another.example"}).status_code == 403
    assert client.get("/api/info", headers={"host": "another.example"}).status_code == 400


def test_report_commentary_versions(tmp_path):
    client = client_at(tmp_path)
    path = project(client, scope="thematic")
    model = client.get("/api/samples/valuation").json()
    archive = client.post(path + "/runs", json=model)
    assert archive.status_code == 201, archive.text
    drafts = f"{path}/runs/{archive.json()['run_id']}/reports"
    first = client.post(drafts, json={}).json()["revision"]
    claim = client.get(f"{drafts}/{first}").json()["evidence"]["claims"][0]["id"]
    note = {"kind": "falsification", "text": "若经营回款持续下滑，复核自由现金流假设。", "claim_ids": [claim]}
    second = client.post(drafts, json={"commentary": {"notes": [note]}}).json()["revision"]
    assert second != first
    assert client.get(f"{drafts}/{second}").json()["commentary"]["notes"] == [note]
    assert len(client.get(path).json()["reports"]) == 2


def test_anomaly_follow_up_persists(tmp_path):
    client = client_at(tmp_path)
    path = project(client)
    raw = client.get("/api/samples/financials").content
    original = b",220,100,24,22,"
    assert original in raw
    upload = client.post(path + "/financials", params={"filename": "anomaly.csv", "origin": "异常回归场景"},
                         content=raw.replace(original, b",220,100,10,22,"))
    assert upload.status_code == 200, upload.text
    info = client.get("/api/info").json()
    plan = client.post(path + "/plan", json={"request": info["sample_request"]}).json()["plan"]
    run = client.post(path + "/runs", json=plan).json()
    event = next(item for item in run["results"]["anomalies"]["events"] if item["code"] == "FIN001")
    event_path = f"{path}/runs/{run['run_id']}/events/{event['event_id']}"
    assert client.put(event_path, json={"state": "investigating", "notes": "核对期后回款"}).status_code == 200
    assert client.put(event_path, json={"state": "closed"}).status_code == 422
    assert client.put(event_path, json={"state": "closed", "notes": "期后回款已核查"}).status_code == 200
    history = client_at(tmp_path).get(path).json()["follow_ups"][event["event_id"]]["history"]
    assert [entry["state"] for entry in history] == ["investigating", "closed"]
