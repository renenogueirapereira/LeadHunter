from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from .database import Base, engine, SessionLocal
from .models import entities
from .api.missions import router as missions_router
from .api.leads import router as leads_router
from .config import settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    for mission in db.execute(select(entities.Mission).where(entities.Mission.status.in_(["running","generating_queries","collecting","normalizing","qualifying","generating_messages","verifying"]))).scalars():
        mission.status = "failed"
        mission.error = "Interrompida por reinicialização do servidor"
    db.commit()
    db.close()
    yield


app = FastAPI(title="LeadHunter AI", version="2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[value.strip() for value in settings.cors_origins.split(",")], allow_credentials=False, allow_methods=["GET","POST","PATCH","DELETE","OPTIONS"], allow_headers=["*"])
app.include_router(missions_router)
app.include_router(leads_router)


@app.get("/api/health")
def health():
    return {"status":"ok","mock_mode":settings.mock_mode}


@app.get("/api/integrations/status")
def integrations_status():
    return {"mock_mode":settings.mock_mode,"gemini":{"configured":bool(settings.gemini_api_key),"model":settings.gemini_model},"serper":{"configured":bool(settings.serper_api_key)},"apify":{"configured":bool(settings.apify_api_token and settings.apify_actor_id)}}
