import asyncio
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..database import get_db
from ..models.entities import Mission, MissionEvent
from ..schemas.api import MissionCreate
from ..agent.pipeline import run_pipeline, running_tasks, cancelled

router = APIRouter(prefix="/api/missions", tags=["missions"])


@router.post("")
def create_mission(payload: MissionCreate, db: Session = Depends(get_db)):
    mission = Mission(name=payload.name, config=payload.model_dump(), status="pending")
    db.add(mission)
    db.commit()
    db.refresh(mission)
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
async def start_mission(mission_id: int, db: Session = Depends(get_db)):
    mission = db.get(Mission, mission_id)
    if not mission:
        raise HTTPException(404, "Missão não encontrada")
    if mission_id in running_tasks:
        raise HTTPException(409, "Missão já está em execução")
    mission.status = "pending"
    mission.error = None
    db.commit()
    task = asyncio.create_task(run_pipeline(mission_id))
    running_tasks[mission_id] = task
    return mission_json(mission)


@router.post("/{mission_id}/cancel")
def cancel_mission(mission_id: int, db: Session = Depends(get_db)):
    mission = db.get(Mission, mission_id)
    if not mission:
        raise HTTPException(404, "Missão não encontrada")
    cancelled.add(mission_id)
    task = running_tasks.get(mission_id)
    if task:
        task.cancel()
    mission.status = "cancelled"
    mission.completed_at = mission.completed_at or __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    db.commit()
    return mission_json(mission)


@router.get("/{mission_id}/events")
def mission_events(mission_id: int, db: Session = Depends(get_db)):
    if not db.get(Mission, mission_id):
        raise HTTPException(404, "Missão não encontrada")
    events = db.execute(select(MissionEvent).where(MissionEvent.mission_id == mission_id).order_by(MissionEvent.created_at.asc())).scalars().all()
    return [{"id":e.id,"type":e.type,"message":e.message,"data":e.data,"created_at":e.created_at.isoformat()} for e in events]


def mission_json(mission: Mission) -> dict:
    return {"id":mission.id,"name":mission.name,"config":mission.config,"status":mission.status,"started_at":mission.started_at.isoformat() if mission.started_at else None,"completed_at":mission.completed_at.isoformat() if mission.completed_at else None,"searched_count":mission.searched_count,"found_count":mission.found_count,"qualified_count":mission.qualified_count,"discarded_count":mission.discarded_count,"estimated_cost":mission.estimated_cost,"error":mission.error,"created_at":mission.created_at.isoformat()}
