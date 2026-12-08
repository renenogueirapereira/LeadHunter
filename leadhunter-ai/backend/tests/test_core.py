import os
import tempfile
import pytest

# Tests must never drop or write to the developer's configured database.
test_db = os.path.join(tempfile.gettempdir(), f"leadhunter-tests-{os.getpid()}.db").replace("\\", "/")
os.environ["DATABASE_URL"] = f"sqlite:///{test_db}"
os.environ["MOCK_MODE"] = "true"

from fastapi.testclient import TestClient
from app.main import app, recover_interrupted_missions
from app.database import engine, Base
from app.database import SessionLocal
from app.models.entities import MissionCheckpoint
from app.agent import pipeline
from app.api import missions as missions_api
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
    assert response.json()["database"] == "connected"


def test_create_and_list_mission():
    response = client.post("/api/missions", json={"name":"Teste cardiologia","niche":"Cardiologia","location":"São Paulo","country":"Brasil","min_followers":1000,"max_followers":50000,"sources":["google"],"max_results":10,"min_score":70})
    assert response.status_code == 200
    mission = response.json()
    assert mission["status"] == "pending"
    assert client.get("/api/missions").json()[0]["id"] == mission["id"]
    events = client.get(f"/api/missions/{mission['id']}/events").json()
    assert [event["type"] for event in events] == ["created"]


@pytest.mark.parametrize("sources", [[], ["unknown"], ["google", "google"]])
def test_mission_rejects_unsupported_sources(sources):
    response = client.post("/api/missions", json={
        "name": "Busca inválida",
        "niche": "Clínicas",
        "location": "Brasil",
        "sources": sources,
    })
    assert response.status_code == 422


def test_google_maps_mission_requires_cost_confirmation(monkeypatch):
    async def no_actor_run(_mission_id):
        return None

    monkeypatch.setattr(missions_api, "run_pipeline", no_actor_run)
    created = client.post("/api/missions", json={
        "name": "Google Maps empresas",
        "niche": "Cafeterias",
        "location": "Fortaleza",
        "sources": ["google_maps"],
        "max_results": 20,
    }).json()

    refused = client.post(f"/api/missions/{created['id']}/start")
    assert refused.status_code == 428

    confirmed = client.post(f"/api/missions/{created['id']}/start?apify_cost_confirmed=true")
    assert confirmed.status_code == 200
    assert confirmed.json()["estimated_cost"] == 0.5


def test_google_maps_mission_reuses_collection_without_cost_confirmation(monkeypatch):
    async def no_actor_run(_mission_id):
        return None

    monkeypatch.setattr(missions_api, "run_pipeline", no_actor_run)
    created = client.post("/api/missions", json={
        "name": "Retomar qualificação",
        "niche": "Cafeterias",
        "location": "Fortaleza",
        "sources": ["google_maps"],
        "max_results": 20,
    }).json()
    with SessionLocal() as db:
        mission = db.get(missions_api.Mission, created["id"])
        mission.status = "failed"
        db.add(MissionCheckpoint(
            mission_id=mission.id,
            step="collection",
            status="completed",
            result={"found": [{"name": f"Cafe {index}"} for index in range(20)], "searched_count": 20},
            attempts=1,
        ))
        db.commit()

    resumed = client.post(f"/api/missions/{created['id']}/start")
    assert resumed.status_code == 200
    assert resumed.json()["estimated_cost"] == 0.0


def test_google_maps_pipeline_persists_business_results(monkeypatch):
    from app.agent.lead_qualifier import Qualification

    monkeypatch.setattr(pipeline.settings, "mock_mode", False)

    async def collect_business(_config, _queries, on_search=None, on_apify_status=None):
        on_search()
        on_apify_status({"run_id": "run-test", "status": "SUCCEEDED"})
        return [{
            "name": "Cafeteria Teste",
            "company": "Cafeteria Teste",
            "niche": "Cafeteria",
            "location": "Fortaleza",
            "country": "Brasil",
            "language": "Português",
            "source": "google_maps",
            "source_url": "https://maps.google.com/?cid=123",
            "profile_url": "https://maps.google.com/?cid=123",
            "website": "https://cafeteria.example",
            "phone": "+55 85 3000-0000",
            "bio": "Avaliação pública: 4.7/5",
            "score": 50,
        }]

    async def qualify(_leads, _config, *, mission_id=None, on_batch=None):
        qualification = Qualification(
            score=85,
            qualified=True,
            niche_match=True,
            location_match=True,
            language_match=True,
            business_match=True,
            reason="Empresa corresponde ao nicho e a localidade.",
            evidence=["Dados publicos do Google Maps"],
            missing_information=[],
        )
        if on_batch:
            on_batch(1, 1)
        return [qualification]

    async def make_messages(_leads, _config, *, mission_id=None, on_batch=None):
        if on_batch:
            on_batch(1, 1)
        return [{
            "message": "Ola, gostaria de apresentar nossos servicos comerciais.",
            "approach_reason": "Presenca comercial encontrada.",
            "opportunity": "Conversa comercial inicial.",
            "next_step": "Convidar para contato.",
        }]

    monkeypatch.setattr(pipeline, "collect_leads", collect_business)
    monkeypatch.setattr(pipeline, "qualify_leads", qualify)
    monkeypatch.setattr(pipeline, "generate_messages", make_messages)
    monkeypatch.setattr(pipeline, "verify_lead", lambda *_args: (True, []))

    created = client.post("/api/missions", json={
        "name": "Pipeline Google Maps",
        "niche": "Cafeterias",
        "location": "Fortaleza",
        "sources": ["google_maps"],
        "max_results": 20,
        "min_score": 70,
    }).json()
    started = client.post(f"/api/missions/{created['id']}/start?apify_cost_confirmed=true")
    assert started.status_code == 200

    import time
    for _ in range(30):
        mission = client.get(f"/api/missions/{created['id']}").json()
        if mission["status"] in ("completed", "completed_empty", "failed", "cancelled"):
            break
        time.sleep(0.1)

    assert mission["status"] == "completed"
    assert mission["searched_count"] == 1
    assert mission["found_count"] == 1
    leads = client.get("/api/leads").json()["items"]
    lead = next(item for item in leads if item["source"] == "google_maps")
    assert lead["company"] == "Cafeteria Teste"
    assert lead["phone"] == "558530000000"
    assert lead["website"] == "https://cafeteria.example"
    with SessionLocal() as db:
        steps = {item.step: item.status for item in db.query(MissionCheckpoint).filter_by(mission_id=created["id"]).all()}
    assert steps == {"collection": "completed", "qualifications": "completed", "messages": "completed"}
    events = client.get(f"/api/missions/{created['id']}/events").json()
    assert any(item["data"].get("apify_run_id") == "run-test" for item in events)


def test_mission_stores_validated_geographic_selections():
    geo = {"id":"country:USA","kind":"country","name":"United States","country_code":"USA","geometry":{"type":"Polygon","coordinates":[[[-125,24],[-66,24],[-66,49],[-125,49],[-125,24]]]}}
    response = client.post("/api/missions", json={"name":"Geo search","niche":"Clinics","location":"United States","geographic_selections":[geo]})
    assert response.status_code == 200
    assert response.json()["config"]["geographic_selections"][0]["country_code"] == "USA"
    assert client.get(f"/api/missions/{response.json()['id']}").json()["config"]["geographic_selections"] == [geo]


def test_mission_rejects_invalid_geographic_coordinates():
    geo = {"id":"country:USA","kind":"country","name":"United States","country_code":"USA","geometry":{"type":"Polygon","coordinates":[[[-190,24],[-66,24],[-66,49],[-125,49],[-190,24]]]}}
    response = client.post("/api/missions", json={"name":"Bad geo","niche":"Clinics","location":"United States","geographic_selections":[geo]})
    assert response.status_code == 422


def test_mission_rejects_open_geojson_polygon_ring():
    geo = {"id":"country:USA","kind":"country","name":"United States","geometry":{"type":"Polygon","coordinates":[[[0,0],[1,0],[1,1],[0,1]]]}}
    response = client.post("/api/missions", json={"name":"Open ring","niche":"Clinics","location":"Test area","geographic_selections":[geo]})
    assert response.status_code == 422


def test_mission_rejects_removed_geographic_selection_kinds():
    geo = {"id":"country:USA","kind":"circle","name":"United States","geometry":{"type":"Polygon","coordinates":[[[0,0],[1,0],[1,1],[0,1],[0,0]]]}}
    response = client.post("/api/missions", json={"name":"Unsupported shape","niche":"Clinics","location":"Test area","geographic_selections":[geo]})
    assert response.status_code == 422


def test_mission_accepts_antimeridian_multipolygon():
    geometry = {"type":"MultiPolygon","coordinates":[
        [[[170,55],[180,55],[180,72],[170,72],[170,55]]],
        [[[-180,55],[-168,55],[-168,72],[-180,72],[-180,55]]],
    ]}
    geo = {"id":"country:RUS","kind":"country","name":"Rússia","country_code":"RUS","geometry":geometry}
    response = client.post("/api/missions", json={"name":"Busca no Extremo Oriente","niche":"Clínicas","location":"Rússia","geographic_selections":[geo]})
    assert response.status_code == 200
    assert response.json()["config"]["geographic_selections"][0]["geometry"] == geometry


def test_pipeline_persists_leads():
    created = client.post("/api/missions", json={"name":"Pipeline demo","niche":"Cardiologia","location":"São Paulo","sources":["google"],"max_results":10,"min_score":70}).json()
    started = client.post(f"/api/missions/{created['id']}/start")
    assert started.status_code == 200
    import time
    for _ in range(30):
        mission = client.get(f"/api/missions/{created['id']}").json()
        if mission["status"] in ("completed","completed_empty","failed","cancelled"):
            break
        time.sleep(0.1)
    assert mission["status"] == "completed"
    assert mission["found_count"] > 0
    leads = client.get("/api/leads").json()
    assert leads["total"] > 0
    assert all(lead["demo"] for lead in leads["items"])
    events = client.get(f"/api/missions/{created['id']}/events").json()
    assert any(event["type"] == "completed" for event in events)
    stats = client.get("/api/leads/stats").json()
    assert stats["total_missions"] == 1
    assert stats["found_leads"] == mission["found_count"]


def test_search_count_reflects_requests_not_generated_queries(monkeypatch):
    async def generate_five_queries(_config):
        return [f"query {index}" for index in range(5)]

    async def one_search(_config, _queries, on_search=None, on_apify_status=None):
        on_search()
        return []

    monkeypatch.setattr(pipeline.settings, "mock_mode", False)
    monkeypatch.setattr(pipeline, "generate_queries", generate_five_queries)
    monkeypatch.setattr(pipeline, "collect_leads", one_search)

    created = client.post("/api/missions", json={
        "name": "Contagem de consultas",
        "niche": "Clínicas",
        "location": "Lisboa",
        "sources": ["google"],
    }).json()
    assert client.post(f"/api/missions/{created['id']}/start").status_code == 200

    import time
    for _ in range(30):
        mission = client.get(f"/api/missions/{created['id']}").json()
        if mission["status"] in ("completed", "completed_empty", "failed", "cancelled"):
            break
        time.sleep(0.1)

    assert mission["status"] == "completed_empty"
    assert mission["searched_count"] == 1
    assert mission["found_count"] == 0
    assert client.get(f"/api/missions/{created['id']}/events").json()[-1]["type"] == "completed_empty"


def test_cors_allows_configured_frontend_origin():
    response = client.options("/api/missions", headers={
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "POST",
    })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_cancel_running_mission_records_terminal_event(monkeypatch):
    async def wait_until_cancelled(_mission_id):
        import asyncio
        await asyncio.sleep(60)

    monkeypatch.setattr(missions_api, "run_pipeline", wait_until_cancelled)
    created = client.post("/api/missions", json={
        "name": "Missão cancelável",
        "niche": "Clínicas",
        "location": "Lisboa",
    }).json()
    assert client.post(f"/api/missions/{created['id']}/start").status_code == 200

    cancelled_mission = client.post(f"/api/missions/{created['id']}/cancel")
    assert cancelled_mission.status_code == 200
    assert cancelled_mission.json()["status"] == "cancelled"
    events = client.get(f"/api/missions/{created['id']}/events").json()
    assert events[-1]["type"] == "cancelled"


def test_restart_fails_only_missions_that_were_queued():
    created = client.post("/api/missions", json={
        "name": "Missão criada",
        "niche": "Clínicas",
        "location": "Lisboa",
    }).json()
    db = SessionLocal()
    try:
        from app.models.entities import MissionEvent
        db.add(MissionEvent(
            mission_id=created["id"],
            type="queued",
            message="Missão adicionada à fila",
            data={"status": "pending"},
        ))
        db.commit()
        assert recover_interrupted_missions(db) == [created["id"]]
    finally:
        db.close()

    mission = client.get(f"/api/missions/{created['id']}").json()
    assert mission["status"] == "failed"
    assert mission["completed_at"] is not None
    events = client.get(f"/api/missions/{created['id']}/events").json()
    assert events[-1]["type"] == "error"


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


def test_gemini_response_parser_accepts_plain_json_whitespace_and_markdown():
    from app.services.gemini_service import _parse_json_response

    expected = {"answer": "ok"}
    assert _parse_json_response('  \n {"answer": "ok"}\n ') == expected
    assert _parse_json_response('```json\n{"answer":"ok"}\n```') == expected


@pytest.mark.parametrize(
    ("text", "finish_reason", "category"),
    [
        ("", "STOP", "empty"),
        ('{"answer":', "STOP", "truncated"),
        ('{"answer": 1}', "MAX_TOKENS", "truncated"),
        ('prefix {"answer":"ok"}', "STOP", "extra_text"),
        ('{"answer": unquoted}', "STOP", "invalid_json"),
    ],
)
def test_gemini_response_parser_reports_invalid_json_categories(text, finish_reason, category):
    from app.services.gemini_service import GeminiResponseError, _parse_json_response

    with pytest.raises(GeminiResponseError) as error:
        _parse_json_response(text, finish_reason=finish_reason)
    assert error.value.category == category


def test_gemini_response_schema_rejects_missing_fields_wrong_types_and_extra_fields():
    from app.services.gemini_service import GeminiResponseError, _validate_schema

    schema = {
        "type": "object",
        "properties": {"score": {"type": "integer", "minimum": 0, "maximum": 100}},
        "required": ["score"],
        "additionalProperties": False,
    }
    with pytest.raises(GeminiResponseError, match="Required field missing"):
        _validate_schema({}, schema)
    with pytest.raises(GeminiResponseError, match="Expected integer"):
        _validate_schema({"score": "80"}, schema)
    with pytest.raises(GeminiResponseError, match="Unexpected field"):
        _validate_schema({"score": 80, "unknown": True}, schema)


def test_qualification_status_migration_preserves_existing_lead_state(monkeypatch, tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from app import main

    old_engine = create_engine(f"sqlite:///{tmp_path / 'legacy-leads.db'}")
    with old_engine.begin() as connection:
        connection.execute(text("CREATE TABLE leads (id INTEGER PRIMARY KEY, qualified BOOLEAN NOT NULL)"))
        connection.execute(text("INSERT INTO leads (id, qualified) VALUES (1, 1), (2, 0)"))
    monkeypatch.setattr(main, "engine", old_engine)

    main.ensure_lead_qualification_status_column()

    columns = {item["name"] for item in inspect(old_engine).get_columns("leads")}
    assert "qualification_status" in columns
    with old_engine.connect() as connection:
        statuses = connection.execute(text("SELECT qualification_status FROM leads ORDER BY id")).scalars().all()
    assert statuses == ["completed", "pending"]
    old_engine.dispose()


@pytest.mark.asyncio
async def test_gemini_work_is_batched_and_queries_are_deterministic(monkeypatch):
    import json
    from app.agent import lead_qualifier, message_generator
    from app.agent.query_generator import generate_queries

    monkeypatch.setattr(lead_qualifier.settings, "mock_mode", False)
    monkeypatch.setattr(message_generator.settings, "mock_mode", False)
    monkeypatch.setattr(lead_qualifier.settings, "gemini_batch_size", 8)
    monkeypatch.setattr(message_generator.settings, "gemini_batch_size", 8)
    leads = [{
        "name": f"Cafe {index}", "company": f"Cafe {index}", "niche": "cafeterias",
        "location": "Fortaleza", "bio": "Cafeteria independente", "website": "https://cafe.example",
        "source_url": "https://maps.example/cafe", "phone": "+55 85 3000-0000",
        "email": "contato@cafe.example", "score": 80,
    } for index in range(20)]
    mission = {"niche": "cafeterias", "location": "Fortaleza", "min_score": 70, "language": "Portuguese"}
    qualification_calls = []

    async def fake_qualification(prompt, schema, _instruction, **_kwargs):
        assert "maxLength" not in str(schema) and "minLength" not in str(schema)
        compact_lead = json.loads(prompt)["leads"][0]
        assert compact_lead["website_host"] == "cafe.example"
        assert "phone" not in compact_lead and "email" not in compact_lead and "source_url" not in compact_lead
        count = schema["properties"]["qualifications"]["maxItems"]
        qualification_calls.append(count)
        return {"qualifications": [{
            "index": index, "score": 85, "niche_match": True, "location_match": True,
            "language_match": True, "business_match": True, "reason": "Dados comerciais correspondem.",
            "evidence": ["Cafeteria em Fortaleza"], "missing_information": [],
        } for index in range(count)]}

    monkeypatch.setattr(lead_qualifier, "generate_gemini_json", fake_qualification)
    qualifications = await lead_qualifier.qualify_leads(leads, mission, mission_id=123)
    assert len(qualifications) == 20
    assert all(item.qualified for item in qualifications)
    assert qualification_calls == [8, 8, 4]

    message_calls = []

    async def fake_messages(prompt, schema, _instruction, **_kwargs):
        assert "maxLength" not in str(schema) and "minLength" not in str(schema)
        compact_lead = json.loads(prompt)["leads"][0]
        assert compact_lead["website_host"] == "cafe.example"
        assert "phone" not in compact_lead and "email" not in compact_lead and "source_url" not in compact_lead
        count = schema["properties"]["messages"]["maxItems"]
        message_calls.append(count)
        return {"messages": [{
            "index": index, "message": "Ola, podemos conversar sobre solucoes comerciais?",
            "approach_reason": "Presenca no segmento.", "opportunity": "Conversa inicial.",
            "next_step": "Agendar contato.",
        } for index in range(count)]}

    monkeypatch.setattr(message_generator, "generate_gemini_json", fake_messages)
    messages = await message_generator.generate_messages(leads, mission, mission_id=123)
    assert len(messages) == 20
    assert message_calls == [8, 8, 4]

    queries = await generate_queries(mission)
    assert len(queries) == 5
    assert "Fortaleza" in queries[0]
    assert "empresas de" in (await generate_queries({**mission, "language": "Español"}))[1]
    assert "businesses in" in (await generate_queries({**mission, "language": "English"}))[1]


@pytest.mark.asyncio
async def test_gemini_persistent_cache_records_usage_without_second_api_call(monkeypatch):
    from app.services import gemini_service
    from app.models.entities import GeminiUsage

    monkeypatch.setattr(gemini_service.settings, "mock_mode", False)
    monkeypatch.setattr(gemini_service.settings, "gemini_api_key", "unit-test-key")
    monkeypatch.setattr(gemini_service.settings, "gemini_max_retries", 0)
    calls = []

    class Response:
        status_code = 200
        headers = {}

        def json(self):
            return {
                "candidates": [{"content": {"parts": [{"text": '{"answer":"ok"}'}]}}],
                "usageMetadata": {"promptTokenCount": 14, "candidatesTokenCount": 3, "thoughtsTokenCount": 2, "totalTokenCount": 19},
            }

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            calls.append(True)
            return Response()

    monkeypatch.setattr(gemini_service.httpx, "AsyncClient", Client)
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
    first = await gemini_service.generate_gemini_json("short prompt", schema, "test", operation="test")
    second = await gemini_service.generate_gemini_json("short prompt", schema, "test", operation="test")
    assert first == second == {"answer": "ok"}
    assert len(calls) == 1
    with SessionLocal() as db:
        rows = db.query(GeminiUsage).filter_by(operation="test").all()
        assert len(rows) == 2
        assert sum(row.cache_hit for row in rows) == 1
        measured = next(row for row in rows if not row.cache_hit)
        assert measured.prompt_tokens == 14
        assert measured.output_tokens == 5


@pytest.mark.asyncio
async def test_gemini_invalid_json_gets_one_schema_constrained_recovery(monkeypatch):
    from app.services import gemini_service
    from app.models.entities import GeminiUsage

    monkeypatch.setattr(gemini_service.settings, "mock_mode", False)
    monkeypatch.setattr(gemini_service.settings, "gemini_api_key", "unit-test-key")
    monkeypatch.setattr(gemini_service.settings, "gemini_max_retries", 0)
    monkeypatch.setattr(gemini_service.settings, "gemini_json_recovery_attempts", 1)
    requests = []

    class Response:
        status_code = 200
        headers = {}

        def __init__(self, response_text):
            self.response_text = response_text

        def json(self):
            return {"candidates": [{
                "finishReason": "STOP",
                "content": {"parts": [
                    {"text": "internal reasoning is not response JSON", "thought": True},
                    {"text": self.response_text},
                ]},
            }], "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 4}}

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, _url, **kwargs):
            requests.append(kwargs["json"])
            answer = 'prefix {"answer":"ok"}' if len(requests) == 1 else '{"answer":"ok"}'
            return Response(answer)

    monkeypatch.setattr(gemini_service.httpx, "AsyncClient", Client)
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    }
    result = await gemini_service.generate_gemini_json("small prompt", schema, "system", operation="repair")

    assert result == {"answer": "ok"}
    assert len(requests) == 2
    assert requests[0]["generationConfig"]["responseMimeType"] == "application/json"
    assert requests[0]["generationConfig"]["responseJsonSchema"] == schema
    assert "RECOVERY" in requests[1]["system_instruction"]["parts"][0]["text"]
    with SessionLocal() as db:
        attempts = db.query(GeminiUsage).filter_by(operation="repair").order_by(GeminiUsage.id).all()
        assert len(attempts) == 2
        assert [item.success for item in attempts] == [False, True]


@pytest.mark.asyncio
async def test_gemini_retries_transient_errors_only_within_configured_limit(monkeypatch):
    from app.services import gemini_service
    from app.models.entities import GeminiUsage

    monkeypatch.setattr(gemini_service.settings, "mock_mode", False)
    monkeypatch.setattr(gemini_service.settings, "gemini_api_key", "unit-test-key")
    monkeypatch.setattr(gemini_service.settings, "gemini_max_retries", 1)
    calls = []

    class Response:
        headers = {"Retry-After": "0"}

        def __init__(self, status_code):
            self.status_code = status_code

        def json(self):
            return {
                "candidates": [{"content": {"parts": [{"text": '{"answer":"ok"}'}]}}],
                "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 2, "totalTokenCount": 14},
            }

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    class Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            calls.append(True)
            return Response(503 if len(calls) == 1 else 200)

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(gemini_service.httpx, "AsyncClient", Client)
    monkeypatch.setattr(gemini_service.asyncio, "sleep", no_wait)
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
    result = await gemini_service.generate_gemini_json("retry prompt", schema, "test", operation="retry")
    assert result == {"answer": "ok"}
    assert len(calls) == 2
    with SessionLocal() as db:
        attempts = db.query(GeminiUsage).filter_by(operation="retry").order_by(GeminiUsage.id).all()
        assert len(attempts) == 2
        assert [item.retry_number for item in attempts] == [0, 1]
        assert [item.success for item in attempts] == [False, True]


@pytest.mark.asyncio
async def test_mission_retry_resumes_from_persisted_collection_checkpoint(monkeypatch):
    from app.agent.lead_qualifier import Qualification
    from app.models.entities import Lead, Mission, MissionCheckpoint, MissionLead

    monkeypatch.setattr(pipeline.settings, "mock_mode", False)
    db = SessionLocal()
    mission = Mission(
        name="Resume checkpoint",
        config={
            "niche": "Cafeterias", "location": "Fortaleza", "country": "Brasil",
            "language": "Portuguese", "sources": ["google_maps"], "max_results": 20,
            "min_score": 70, "min_followers": None, "max_followers": None,
        },
    )
    db.add(mission)
    db.commit()
    mission_id = mission.id
    db.close()

    collection_calls = []
    qualification_calls = []

    async def collect_once(_config, _queries, on_search=None, on_apify_status=None):
        collection_calls.append(True)
        on_search()
        return [{
            "name": f"Cafe Resume {index}", "company": f"Cafe Resume {index}", "niche": "Cafeterias",
            "location": "Fortaleza", "country": "Brasil", "source": "google_maps",
            "source_url": f"https://maps.example/cafe-resume-{index}", "website": "https://cafe.example",
            "bio": "Cafeteria comercial", "score": 80,
        } for index in range(20)]

    async def fail_qualification_once(_leads, _config, *, mission_id=None, on_batch=None):
        qualification_calls.append(True)
        if len(qualification_calls) == 1:
            raise RuntimeError("temporary qualification failure")
        if on_batch:
            on_batch(20, 20)
        qualification = Qualification(
            score=85, qualified=True, niche_match=True, location_match=True,
            language_match=True, business_match=True, reason="Empresa corresponde aos criterios.",
            evidence=["Cafeteria comercial em Fortaleza"], missing_information=[],
        )
        return [qualification for _ in range(20)]

    async def make_resume_message(_leads, _config, *, mission_id=None, on_batch=None):
        if on_batch:
            on_batch(20, 20)
        message = {
            "message": "Ola, gostaria de conversar sobre solucoes comerciais.",
            "approach_reason": "Presenca no segmento.", "opportunity": "Conversa inicial.",
            "next_step": "Agendar contato.",
        }
        return [message.copy() for _ in range(20)]

    monkeypatch.setattr(pipeline, "collect_leads", collect_once)
    monkeypatch.setattr(pipeline, "qualify_leads", fail_qualification_once)
    monkeypatch.setattr(pipeline, "generate_messages", make_resume_message)
    monkeypatch.setattr(pipeline, "verify_lead", lambda *_args: (True, []))

    await pipeline.run_pipeline(mission_id)
    failed_mission = client.get(f"/api/missions/{mission_id}").json()
    assert failed_mission["status"] == "failed"
    with SessionLocal() as db:
        preserved = db.query(Lead).join(MissionLead).filter(MissionLead.mission_id == mission_id).all()
        raw_checkpoint = db.query(MissionCheckpoint).filter_by(mission_id=mission_id, step="collection").one()
        assert len(preserved) == 20
        assert all(item.name.startswith("Cafe Resume ") for item in preserved)
        assert all(item.source == "google_maps" for item in preserved)
        assert all(item.qualification_status == "failed" for item in preserved)
        assert len(raw_checkpoint.result["found"]) == 20

    await pipeline.run_pipeline(mission_id)

    completed_mission = client.get(f"/api/missions/{mission_id}").json()
    assert completed_mission["status"] == "completed"
    assert completed_mission["found_count"] == 20
    assert completed_mission["qualified_count"] == 20
    assert len(collection_calls) == 1
    assert len(qualification_calls) == 2
    with SessionLocal() as db:
        preserved = db.query(Lead).join(MissionLead).filter(MissionLead.mission_id == mission_id).all()
        assert len(preserved) == 20
        assert all(item.qualification_status == "completed" for item in preserved)
        assert all(item.qualified is True for item in preserved)
        checkpoints = {item.step: item for item in db.query(MissionCheckpoint).filter_by(mission_id=mission_id).all()}
        assert checkpoints["collection"].attempts == 1
        assert checkpoints["qualifications"].attempts == 2
        assert checkpoints["qualifications"].status == "completed"
