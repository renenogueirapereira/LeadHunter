import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.database import engine, Base
from app.agent.lead_normalizer import normalize_and_dedupe
from app.agent.verification import verify_lead


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


client = TestClient(app)


def test_health_and_mock_mode():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["mock_mode"] is True


def test_create_and_list_mission():
    response = client.post("/api/missions", json={"name":"Teste cardiologia","niche":"Cardiologia","location":"São Paulo","country":"Brasil","min_followers":1000,"max_followers":50000,"sources":["google"],"max_results":10,"min_score":70})
    assert response.status_code == 200
    mission = response.json()
    assert mission["status"] == "pending"
    assert client.get("/api/missions").json()[0]["id"] == mission["id"]


def test_pipeline_persists_leads():
    created = client.post("/api/missions", json={"name":"Pipeline demo","niche":"Cardiologia","location":"São Paulo","sources":["google"],"max_results":10,"min_score":70}).json()
    started = client.post(f"/api/missions/{created['id']}/start")
    assert started.status_code == 200
    import time
    for _ in range(30):
        mission = client.get(f"/api/missions/{created['id']}").json()
        if mission["status"] in ("completed","failed","cancelled"):
            break
        time.sleep(0.1)
    assert mission["status"] == "completed"
    assert mission["found_count"] > 0
    assert client.get("/api/leads").json()["total"] > 0


def test_deduplication():
    rows = [{"name":"Cardio Teste","location":"São Paulo","source":"google","source_url":"https://example.com/a","profile_url":"https://example.com/a"},{"name":"Cardio Teste","location":"São Paulo","source":"google","source_url":"https://example.com/a","profile_url":"https://example.com/a"}]
    assert len(normalize_and_dedupe(rows)) == 1


def test_follower_filter_and_verification():
    mission = {"min_followers":1000,"max_followers":50000,"min_score":70}
    assert not verify_lead({"source":"google","source_url":"https://example.com","evidence":["bio"],"score":80,"followers":500,"message":"Olá"}, mission)[0]
    assert not verify_lead({"source":"google","source_url":"https://example.com","evidence":[],"score":80,"followers":10000,"message":"Olá"}, mission)[0]


def test_export_routes_are_not_lead_ids():
    assert client.get("/api/leads/export/csv").status_code == 200
    assert client.get("/api/leads/export/json").status_code == 200
