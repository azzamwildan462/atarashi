import re

import pytest

from atarashi.models import MatchResult
from atarashi.store import (
    list_papers, mark_source_failed, mark_source_ok, save_category, set_match, upsert_paper,
)

VALID = {
    "name": "Motion Planning",
    "keywords": [{"text": "motion planning", "weight": 3}],
    "arxiv_fields": ["cs.RO"],
}


def api_operations(app):
    for path, methods in app.openapi()["paths"].items():
        if path.startswith("/api/"):
            for method in methods:
                yield method.upper(), re.sub(r"{\w+}", "1", path)


def test_every_api_route_requires_login(app, anon):
    operations = list(api_operations(app))
    assert len(operations) >= 10
    for method, path in operations + [("GET", "/api/v1/openapi.json")]:
        assert anon.request(method, path).status_code == 401, (method, path)


def test_every_write_requires_csrf(app, client):
    del client.headers["X-CSRF-Token"]
    writes = [(m, p) for m, p in api_operations(app) if m != "GET"]
    assert len(writes) >= 5
    for method, path in writes:
        assert client.request(method, path, json={}).status_code == 403, (method, path)


def test_healthz_is_public(anon):
    assert anon.get("/healthz").status_code == 200


def test_create_category_enqueues_and_triggers(client, data_dir, conn):
    r = client.post("/api/v1/categories", json=VALID)
    assert r.status_code == 201 and (data_dir / "trigger").exists()
    job = client.get(f"/api/v1/jobs/{r.json()['job_id']}").json()
    assert (job["kind"], job["status"]) == ("refresh_category", "queued")
    assert r.json()["category"]["threshold"] == 50


@pytest.mark.parametrize("bad,field", [
    ({"keywords": [], "arxiv_fields": []}, "keywords"),
    ({"keywords": [{"text": "x", "weight": 9}]}, "keywords"),
    ({"name": ""}, "name"),
])
def test_invalid_category_is_422_with_field(client, data_dir, bad, field):
    r = client.post("/api/v1/categories", json={**VALID, **bad})
    assert r.status_code == 422 and field in r.json()["detail"][0]["loc"]
    assert not (data_dir / "trigger").exists()


def test_patch_changes_only_given_fields(client):
    cid = client.post("/api/v1/categories", json=VALID).json()["category"]["id"]
    r = client.patch(f"/api/v1/categories/{cid}", json={"threshold": 70})
    assert r.status_code == 200
    got = client.get(f"/api/v1/categories/{cid}").json()
    assert got["threshold"] == 70 and got["keywords"] == VALID["keywords"]


def test_delete_category(client):
    cid = client.post("/api/v1/categories", json=VALID).json()["category"]["id"]
    assert client.delete(f"/api/v1/categories/{cid}").status_code == 204
    assert client.get("/api/v1/categories").json() == []


@pytest.mark.parametrize("path", [
    "categories/99", "papers/99", "jobs/99", "papers/99999999999999999999999",
])
def test_missing_is_404_or_422(client, path):
    assert client.get(f"/api/v1/{path}").status_code in (404, 422)


def test_papers_only_lists_matched(client, conn, paper, category):
    pid, _ = upsert_paper(conn, paper)
    assert client.get("/api/v1/papers").json() == {"papers": [], "next_cursor": None}
    set_match(conn, pid, save_category(conn, category), MatchResult(100, ()))
    assert [p["id"] for p in client.get("/api/v1/papers").json()["papers"]] == [pid]


def test_bad_cursor_is_422(client):
    assert client.get("/api/v1/papers", params={"cursor": "x"}).status_code == 422


def test_paper_state(client, conn, make_papers):
    [pid] = make_papers(1)
    r = client.patch(f"/api/v1/papers/{pid}/state", json={"saved": True})
    assert r.status_code == 200 and r.json()["saved"] is True
    assert list_papers(conn, 1, state="saved")[0][0]["read"] is False


def test_run_now(client, data_dir):
    r = client.post("/api/v1/runs")
    assert r.status_code == 202 and (data_dir / "trigger").exists()


def test_status_reports_last_success_and_error(client, conn, category):
    save_category(conn, category)
    mark_source_ok(conn, "cat:cs.RO", "2020-01-01T00:00:00Z")
    mark_source_failed(conn, "cat:cs.RO", "2020-01-01T01:00:00Z", "putus")
    s = client.get("/api/v1/status").json()
    assert s["stale"] is True
    assert s["sources"][0]["last_success"] == "2020-01-01T00:00:00Z"
    assert s["sources"][0]["error"] == "putus"
