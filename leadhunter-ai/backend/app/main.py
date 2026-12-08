import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import and_, inspect, or_, select, text

from .api.leads import router as leads_router
from .api.missions import router as missions_router
from .config import settings
from .database import Base, SessionLocal, engine
from .models import entities

logger = logging.getLogger("leadhunter.api")
ACTIVE_STATUSES = [
    "running",
    "generating_queries",
    "collecting",
    "normalizing",
    "qualifying",
    "generating_messages",
    "verifying",
]


def recover_interrupted_missions(db):
    queued_missions = select(entities.MissionEvent.mission_id).where(
        entities.MissionEvent.type == "queued"
    )
    interrupted = db.execute(
        select(entities.Mission).where(or_(
            entities.Mission.status.in_(ACTIVE_STATUSES),
            and_(
                entities.Mission.status == "pending",
                entities.Mission.id.in_(queued_missions),
            ),
        ))
    ).scalars().all()
    for mission in interrupted:
        mission.status = "failed"
        mission.completed_at = entities.utcnow()
        mission.error = "Execução interrompida pela reinicialização do backend"
        db.add(entities.MissionEvent(
            mission_id=mission.id,
            type="error",
            message="Execução interrompida pela reinicialização do backend",
            data={"status": "failed", "reason": "backend_restart"},
        ))
        logger.warning(json.dumps({
            "event": "mission_interrupted_on_restart",
            "mission_id": mission.id,
        }, ensure_ascii=False))
    db.commit()
    return [mission.id for mission in interrupted]


def ensure_lead_qualification_status_column():
    if "leads" not in inspect(engine).get_table_names():
        return
    columns = {item["name"] for item in inspect(engine).get_columns("leads")}
    if "qualification_status" not in columns:
        with engine.begin() as connection:
            connection.execute(text(
                "ALTER TABLE leads ADD COLUMN qualification_status VARCHAR(20) NOT NULL DEFAULT 'pending'"
            ))
            connection.execute(text(
                "UPDATE leads SET qualification_status = 'completed' WHERE qualified = 1"
            ))


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_lead_qualification_status_column()
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    db = SessionLocal()
    try:
        recover_interrupted_missions(db)
    finally:
        db.close()
    logger.info(json.dumps({
        "event": "backend_started",
        "database": "connected",
        "mock_mode": settings.mock_mode,
    }))
    yield


app = FastAPI(title="LeadHunter AI", version="2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[value.strip() for value in settings.cors_origins.split(",") if value.strip()],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.include_router(missions_router)
app.include_router(leads_router)


@app.get("/api/health")
def health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        logger.exception(json.dumps({"event": "database_health_failed", "error_type": type(exc).__name__}))
        raise HTTPException(status_code=503, detail="Banco de dados indisponível") from exc
    return {"status": "ok", "database": "connected", "mock_mode": settings.mock_mode}


@app.get("/api/integrations/status")
def integrations_status():
    return {
        "mock_mode": settings.mock_mode,
        "gemini": {"configured": bool(settings.gemini_api_key), "model": settings.gemini_model},
        "serper": {"configured": bool(settings.serper_api_key)},
        "apify": {"configured": bool(settings.apify_api_token and settings.apify_actor_id)},
    }
