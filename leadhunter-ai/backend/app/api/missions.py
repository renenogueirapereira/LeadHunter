import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agent.pipeline import cancelled, run_pipeline, running_tasks
from ..database import get_db
from ..models.entities import Mission, MissionCheckpoint, MissionEvent, utcnow
from ..schemas.api import MissionCreate

router = APIRouter(prefix="/api/missions", tags=["missions"])
logger = logging.getLogger("leadhunter.api.missions")


@router.post("")
def create_mission(payload: MissionCreate, db: Session = Depends(get_db)):
    mission = Mission(name=payload.name, config=payload.model_dump(), status="pending")
    db.add(mission)
    db.flush()
    db.add(MissionEvent(
        mission_id=mission.id,
        type="created",
        message="Missão criada e salva",
        data={"status": "pending"},
    ))
    db.commit()
    db.refresh(mission)
    logger.info(json.dumps({"event": "mission_created", "mission_id": mission.id}, ensure_ascii=False))
    return mission_json(mission)


@router.get("")
def list_missions(db: Session = Depends(get_db)):
    missions = db.execute(select(Mission).order_by(Mission.created_at.desc())).scalars().all()
    return [mission_json(item) for item in missions]


@router.get("/{mission_id}")
def get_mission(mission_id: int, db: Session = Depends(get_db)):
    mission = db.get(Mission, mission_id)
    if not mission:
        raise HTTPException(404, "Missão não encontrada")
    return mission_json(mission)


@router.post("/{mission_id}/start")
async def start_mission(
    mission_id: int,
    apify_cost_confirmed: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    mission = db.get(Mission, mission_id)
    if not mission:
        raise HTTPException(404, "Missão não encontrada")
    if mission_id in running_tasks:
        raise HTTPException(409, "Missão já está em execução")
    if mission.status not in {"pending", "failed", "cancelled"}:
        raise HTTPException(409, "Esta missão já foi iniciada")
    collection_checkpoint = db.execute(select(MissionCheckpoint).where(
        MissionCheckpoint.mission_id == mission_id,
        MissionCheckpoint.step == "collection",
        MissionCheckpoint.status == "completed",
    )).scalar_one_or_none()
    reusable_collection = (
        collection_checkpoint is not None
        and isinstance(collection_checkpoint.result, dict)
        and isinstance(collection_checkpoint.result.get("found"), list)
    )
    needs_new_apify_run = bool(set(mission.config.get("sources") or []) & {"google_maps", "instagram"}) and not reusable_collection
    if needs_new_apify_run and not apify_cost_confirmed:
        raise HTTPException(428, "Confirme o limite de custo de até US$ 0,50 para iniciar a busca Google Maps")

    mission.status = "pending"
    mission.error = None
    mission.completed_at = None
    mission.searched_count = 0
    mission.found_count = 0
    mission.qualified_count = 0
    mission.discarded_count = 0
    if needs_new_apify_run:
        mission.estimated_cost = 0.5
    elif reusable_collection:
        mission.estimated_cost = 0.0
    db.add(MissionEvent(
        mission_id=mission_id,
        type="queued",
        message="Missão adicionada à fila",
        data={"status": "pending"},
    ))
    db.commit()

    task = asyncio.create_task(run_pipeline(mission_id), name=f"leadhunter-mission-{mission_id}")
    running_tasks[mission_id] = task
    task.add_done_callback(lambda _finished, current_id=mission_id: _cleanup_task(current_id))
    logger.info(json.dumps({"event": "mission_queued", "mission_id": mission_id}))
    return mission_json(mission)


@router.post("/{mission_id}/cancel")
async def cancel_mission(mission_id: int, db: Session = Depends(get_db)):
    mission = db.get(Mission, mission_id)
    if not mission:
        raise HTTPException(404, "Missão não encontrada")
    if mission.status in {"completed", "completed_empty", "failed", "cancelled"}:
        raise HTTPException(409, "A missão já foi finalizada")

    mission.status = "cancelled"
    mission.completed_at = utcnow()
    cancelled.add(mission_id)
    db.add(MissionEvent(
        mission_id=mission_id,
        type="cancelled",
        message="Missão cancelada pelo usuário",
        data={"status": "cancelled"},
    ))
    db.commit()
    task = running_tasks.get(mission_id)
    if task:
        task.cancel()
    logger.info(json.dumps({"event": "mission_cancelled", "mission_id": mission_id}))
    return mission_json(mission)


@router.get("/{mission_id}/events")
def mission_events(mission_id: int, db: Session = Depends(get_db)):
    if not db.get(Mission, mission_id):
        raise HTTPException(404, "Missão não encontrada")
    events = db.execute(
        select(MissionEvent)
        .where(MissionEvent.mission_id == mission_id)
        .order_by(MissionEvent.created_at.asc(), MissionEvent.id.asc())
    ).scalars().all()
    return [{
        "id": item.id,
        "type": item.type,
        "message": item.message,
        "data": item.data,
        "created_at": item.created_at.isoformat(),
    } for item in events]


def mission_json(mission: Mission) -> dict:
    return {
        "id": mission.id,
        "name": mission.name,
        "config": mission.config,
        "status": mission.status,
        "started_at": mission.started_at.isoformat() if mission.started_at else None,
        "completed_at": mission.completed_at.isoformat() if mission.completed_at else None,
        "searched_count": mission.searched_count,
        "found_count": mission.found_count,
        "qualified_count": mission.qualified_count,
        "discarded_count": mission.discarded_count,
        "estimated_cost": mission.estimated_cost,
        "error": mission.error,
        "created_at": mission.created_at.isoformat(),
    }


def _cleanup_task(mission_id: int):
    running_tasks.pop(mission_id, None)
    cancelled.discard(mission_id)
