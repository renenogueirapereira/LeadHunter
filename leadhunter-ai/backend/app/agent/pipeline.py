import asyncio
from datetime import datetime, timezone
from sqlalchemy import select
from ..database import SessionLocal
from ..models.entities import Lead, Mission, MissionEvent, MissionLead
from .query_generator import generate_queries
from .lead_normalizer import normalize_and_dedupe
from .lead_qualifier import qualify_lead
from .message_generator import generate_message
from .verification import verify_lead
from ..services.collector import collect_leads

running_tasks: dict[int, asyncio.Task] = {}
cancelled: set[int] = set()
semaphore = asyncio.Semaphore(2)


def utcnow():
    return datetime.now(timezone.utc)


def event(db, mission_id: int, kind: str, message: str, data: dict | None = None):
    mission = db.get(Mission, mission_id)
    db.add(MissionEvent(mission_id=mission_id, type=kind, message=message, data=data or {}))
    db.commit()


async def run_pipeline(mission_id: int):
    async with semaphore:
        db = SessionLocal()
        mission = db.get(Mission, mission_id)
        if not mission:
            db.close()
            return
        config = dict(mission.config)
        try:
            mission.status = "generating_queries"
            mission.started_at = utcnow()
            db.commit()
            event(db, mission_id, "stage", "Gerando consultas", {"stage":"generating_queries","progress":10})
            queries = await generate_queries(config)
            mission.status = "collecting"
            db.commit()
            event(db, mission_id, "queries", "Consultas preparadas", {"queries":queries,"progress":25})
            found = await collect_leads(config)
            mission.searched_count = len(queries)
            mission.found_count = len(found)
            mission.status = "normalizing"
            db.commit()
            event(db, mission_id, "stage", "Normalizando resultados", {"stage":"normalizing","progress":40,"found":len(found)})
            normalized = normalize_and_dedupe(found)
            mission.status = "qualifying"
            db.commit()
            event(db, mission_id, "stage", "Qualificando leads", {"stage":"qualifying","progress":55})
            qualified_count = 0
            discarded = 0
            for index, raw in enumerate(normalized):
                if mission_id in cancelled:
                    mission.status = "cancelled"
                    mission.completed_at = utcnow()
                    db.commit()
                    event(db, mission_id, "cancelled", "Missão cancelada pelo usuário")
                    return
                qualification = await qualify_lead(raw, config)
                raw.update(qualification.model_dump())
                raw["demo"] = bool(config.get("demo", False)) or config.get("demo") is True
                if settings_mock_demo():
                    raw["demo"] = True
                if qualification.qualified:
                    draft = await generate_message(raw, config)
                    raw.update(draft)
                    valid, verification_errors = verify_lead(raw, config)
                    if not valid:
                        discarded += 1
                        continue
                else:
                    discarded += 1
                existing = db.execute(select(Lead).where(Lead.dedupe_key == raw["dedupe_key"])).scalar_one_or_none()
                if existing:
                    if not existing.qualified and qualification.qualified:
                        existing.qualified = True
                        existing.score = raw["score"]
                        existing.message = raw.get("message")
                    lead = existing
                else:
                    lead = Lead(**{key:value for key,value in raw.items() if key in Lead.__table__.columns.keys()})
                    lead.qualified = qualification.qualified
                    db.add(lead)
                    db.flush()
                link = db.execute(select(MissionLead).where(MissionLead.mission_id == mission_id, MissionLead.lead_id == lead.id)).scalar_one_or_none()
                if not link:
                    db.add(MissionLead(mission_id=mission_id, lead_id=lead.id))
                if qualification.qualified:
                    qualified_count += 1
                db.commit()
                event(db, mission_id, "progress", f"Lead {index+1} processado", {"progress":55 + int(40*(index+1)/max(len(normalized),1)),"qualified":qualified_count,"discarded":discarded})
            mission.status = "completed"
            mission.completed_at = utcnow()
            mission.qualified_count = qualified_count
            mission.discarded_count = discarded
            db.commit()
            event(db, mission_id, "completed", "Missão concluída", {"progress":100,"qualified":qualified_count,"discarded":discarded})
        except Exception as exc:
            mission.status = "failed"
            mission.completed_at = utcnow()
            mission.error = str(exc)
            db.commit()
            event(db, mission_id, "error", "Falha na execução", {"error":str(exc)})
        finally:
            cancelled.discard(mission_id)
            running_tasks.pop(mission_id, None)
            db.close()


def settings_mock_demo() -> bool:
    from ..config import settings
    return settings.mock_mode
