"""API integration tests: auth, RBAC, incidents, investigations, knowledge, evaluation."""
from __future__ import annotations

import time

from .conftest import seeded_incident


def _wait(client, h, url, done=("completed", "failed", "cancelled", "interrupted"), timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = client.get(url, headers=h).json()
        if d["status"] in done:
            return d
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for {url}")


def test_health_and_mode(client):
    assert client.get("/api/health").json()["database"] is True
    info = client.get("/api/system/info").json()
    assert info["mode"] == "demo" and "Demo" in info["mode_label"]


def test_auth_required_and_bad_login(client):
    assert client.get("/api/incidents").status_code == 401
    assert client.post("/api/auth/login", json={"email": "admin@opspulse.dev", "password": "nope"}).status_code == 401
    assert client.get("/api/incidents", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_rbac(client, viewer_h, engineer_h, admin_h):
    body = {"title": "Viewer cannot create", "service": "checkout-service", "severity": "P3"}
    assert client.post("/api/incidents", json=body, headers=viewer_h).status_code == 403
    assert client.get("/api/admin/users", headers=engineer_h).status_code == 403
    assert client.get("/api/admin/users", headers=admin_h).status_code == 200
    assert client.get("/api/incidents", headers=viewer_h).status_code == 200


def test_incident_crud_filters_and_validation(client, engineer_h):
    r = client.post("/api/incidents", json={"title": "Bad service", "service": "nope"}, headers=engineer_h)
    assert r.status_code == 422
    r = client.post("/api/incidents", json={"title": "Manual incident", "service": "order-service", "severity": "P2",
                                            "description": "orders slow"}, headers=engineer_h)
    assert r.status_code == 201
    iid = r.json()["id"]
    r = client.patch(f"/api/incidents/{iid}", json={"status": "mitigated"}, headers=engineer_h)
    assert r.json()["status"] == "mitigated"
    assert any(e["event_type"] == "status_change" for e in r.json()["events"])
    lst = client.get("/api/incidents", params={"severity": "P2", "q": "Manual"}, headers=engineer_h).json()
    assert any(i["id"] == iid for i in lst["items"])
    assert all(i["severity"] == "P2" for i in lst["items"])


def test_restricted_incident_visibility(client, engineer_h, viewer_h, admin_h):
    r = client.post("/api/incidents", json={"title": "Security incident", "service": "user-service", "restricted": True},
                    headers=engineer_h)
    iid = r.json()["id"]
    assert client.get(f"/api/incidents/{iid}", headers=engineer_h).status_code == 200
    assert client.get(f"/api/incidents/{iid}", headers=viewer_h).status_code == 404
    assert client.get(f"/api/incidents/{iid}", headers=admin_h).status_code == 200


def test_investigation_end_to_end(client, engineer_h, viewer_h):
    iid = seeded_incident("bad_deployment")
    assert client.post(f"/api/incidents/{iid}/investigations", json={}, headers=viewer_h).status_code == 403
    r = client.post(f"/api/incidents/{iid}/investigations", json={"mode": "agent"}, headers=engineer_h)
    assert r.status_code == 202, r.text
    inv = _wait(client, engineer_h, f"/api/investigations/{r.json()['id']}")
    assert inv["status"] == "completed"
    assert inv["report"]["probable_root_cause"]["category"] == "bad_deployment"
    ev = client.get(f"/api/investigations/{inv['id']}/evidence", headers=engineer_h).json()
    assert ev and ev[0]["evidence_id"] == "EV-001"
    trace = client.get(f"/api/investigations/{inv['id']}/trace", headers=viewer_h).json()
    assert trace["totals"]["tool_calls"] > 0 and trace["steps"][0]["node"] == "initialize"
    with client.stream("GET", f"/api/investigations/{inv['id']}/stream",
                       params={"access_token": engineer_h["Authorization"].split()[1]}) as s:
        body = "".join(s.iter_text())
    assert "event: step" in body and "event: done" in body
    detail = client.get(f"/api/incidents/{iid}", headers=engineer_h).json()
    assert detail["latest_investigation"]["status"] == "completed"


def test_cancel_and_resume_permissions(client, engineer_h, admin_h):
    iid = seeded_incident("kafka_consumer_lag")
    r = client.post(f"/api/incidents/{iid}/investigations", json={"simulate_crash_after": "analyze"}, headers=engineer_h)
    assert r.status_code == 403  # only admins may simulate crashes
    r = client.post(f"/api/incidents/{iid}/investigations", json={"simulate_crash_after": "analyze"}, headers=admin_h)
    inv = _wait(client, admin_h, f"/api/investigations/{r.json()['id']}")
    assert inv["status"] == "interrupted"
    assert client.post(f"/api/investigations/{inv['id']}/resume", headers=engineer_h).status_code == 403
    assert client.post(f"/api/investigations/{inv['id']}/resume", headers=admin_h).status_code == 200
    inv = _wait(client, admin_h, f"/api/investigations/{inv['id']}")
    assert inv["status"] == "completed" and inv["attempts"] == 2


def test_telemetry_endpoints(client, viewer_h):
    logs = client.get("/api/logs", params={"level": "ERROR", "service": "order-service", "q": "QueuePool",
                                           "start": "2026-11-20T00:00:00Z", "end": "2026-12-02T00:00:00Z"}, headers=viewer_h).json()
    assert logs["total"] > 0 and all(i["level"] == "ERROR" for i in logs["items"])
    m = client.get("/api/metrics", params={"metric": "error_rate", "service": ["checkout-service", "order-service"]},
                   headers=viewer_h).json()
    assert m["points"]
    g = client.get("/api/services/graph", headers=viewer_h).json()
    assert len(g["nodes"]) >= 15 and len(g["edges"]) >= 20
    assert client.get("/api/deployments", params={"service": "checkout-service"}, headers=viewer_h).json()["total"] >= 1
    assert "incidents" in client.get("/api/dashboard/summary", headers=viewer_h).json()


def test_knowledge_ingest_and_search(client, engineer_h, admin_h):
    files = {"file": ("disk.md", b"# Disk pressure runbook\n\n## Steps\n\nCheck inode usage with df -i and purge tmp files.", "text/markdown")}
    r = client.post("/api/knowledge/upload", files=files, data={"doc_type": "runbook"}, headers=engineer_h)
    assert r.status_code == 201 and r.json()["chunk_count"] >= 1
    res = client.get("/api/knowledge/search", params={"q": "inode usage purge tmp"}, headers=engineer_h).json()
    assert res["results"][0]["title"] == "disk.md"
    bad = client.post("/api/knowledge/upload", files={"file": ("x.exe", b"MZ....", "application/octet-stream")}, headers=engineer_h)
    assert bad.status_code == 422
    assert client.delete(f"/api/knowledge/documents/{r.json()['id']}", headers=engineer_h).status_code == 403
    assert client.delete(f"/api/knowledge/documents/{r.json()['id']}", headers=admin_h).status_code == 204


def test_evaluation_run_and_export(client, engineer_h):
    r = client.post("/api/evaluation/runs", json={"name": "ci", "scenarios": ["bad_deployment", "memory_leak"], "repetitions": 2,
                                                  "tool_failure_injection_rate": 0.2}, headers=engineer_h)
    assert r.status_code == 202
    run = _wait(client, engineer_h, f"/api/evaluation/runs/{r.json()['id']}", done=("completed", "failed"), timeout=120)
    assert run["status"] == "completed" and len(run["results"]) == 8
    assert set(run["summary"]["by_mode"]) == {"agent", "baseline"}
    csv = client.get(f"/api/evaluation/runs/{run['id']}/export", params={"format": "csv"}, headers=engineer_h).text
    assert csv.splitlines()[0].startswith("run_id,scenario_key,mode") and len(csv.splitlines()) == 9
    js = client.get(f"/api/evaluation/runs/{run['id']}/export", params={"format": "json"}, headers=engineer_h).json()
    assert js["summary"]["by_mode"]["agent"]["runs"] == 4


def test_simulated_alert_and_webhook(client, engineer_h):
    r = client.post("/api/simulation/alerts", json={"scenario_key": "redis_timeout"}, headers=engineer_h)
    assert r.status_code == 201
    r = client.post("/api/alerts/webhook", json={"alerts": [{"status": "firing", "labels": {"alertname": "HighErrorRate",
                    "service": "search-service", "severity": "critical"}, "annotations": {"summary": "Search errors"}}]},
                    headers=engineer_h)
    assert r.status_code == 201 and len(r.json()["created"]) == 1


def test_settings_and_audit(client, admin_h, engineer_h):
    assert client.put("/api/admin/settings", json={"agent_tool_budget": 99}, headers=admin_h).status_code == 422
    r = client.put("/api/admin/settings", json={"agent_tool_budget": 12}, headers=admin_h)
    assert r.json()["values"]["agent_tool_budget"] == 12
    client.put("/api/admin/settings", json={"agent_tool_budget": 14}, headers=admin_h)
    logs = client.get("/api/admin/audit-logs", params={"action": "settings"}, headers=admin_h).json()
    assert logs["total"] >= 2
    assert client.get("/api/admin/audit-logs", headers=engineer_h).status_code == 403
