import csv
import io
import json
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from ..database import get_db
from ..models.entities import Lead, Mission
from ..schemas.api import LeadPatch

router = APIRouter(prefix="/api/leads", tags=["leads"])


@router.get("/stats")
def lead_stats(db: Session = Depends(get_db)):
    total_leads = db.scalar(select(func.count()).select_from(Lead)) or 0
    qualified_leads = db.scalar(select(func.count()).select_from(Lead).where(Lead.qualified.is_(True))) or 0
    mission_counts = db.execute(select(
        func.count(Mission.id),
        func.coalesce(func.sum(Mission.found_count), 0),
        func.coalesce(func.sum(Mission.qualified_count), 0),
        func.count(Mission.id).filter(Mission.status.in_(["pending", "generating_queries", "collecting", "normalizing", "qualifying"])),
    )).one()
    return {
        "total_leads": total_leads,
        "qualified_leads": qualified_leads,
        "total_missions": mission_counts[0],
        "found_leads": int(mission_counts[1]),
        "qualified_from_missions": int(mission_counts[2]),
        "active_missions": mission_counts[3],
    }


@router.get("/export/csv")
def export_csv(db: Session = Depends(get_db), qualified: bool | None = None):
    stmt = select(Lead)
    if qualified is not None:
        stmt = stmt.where(Lead.qualified == qualified)
    leads = db.execute(stmt.order_by(Lead.score.desc())).scalars().all()
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=["id","name","username","company","niche","location","country","followers","score","qualified","source","email","phone","message","source_url"])
    writer.writeheader()
    for lead in leads:
        writer.writerow({key:getattr(lead,key) for key in writer.fieldnames})
    stream.seek(0)
    return StreamingResponse(iter([stream.read()]), media_type="text/csv", headers={"Content-Disposition":"attachment; filename=leads.csv"})


@router.get("/export/json")
def export_json(db: Session = Depends(get_db), qualified: bool | None = None):
    stmt = select(Lead)
    if qualified is not None:
        stmt = stmt.where(Lead.qualified == qualified)
    leads = db.execute(stmt.order_by(Lead.score.desc())).scalars().all()
    payload = [lead_json(lead) for lead in leads]
    return Response(content=json.dumps(payload, ensure_ascii=False, indent=2), media_type="application/json", headers={"Content-Disposition":"attachment; filename=leads.json"})


@router.get("")
def list_leads(db: Session = Depends(get_db), page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), q: str = "", qualified: bool | None = None, source: str = "", sort: str = "score"):
    stmt = select(Lead)
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(Lead.name.ilike(pattern) | Lead.company.ilike(pattern) | Lead.username.ilike(pattern))
    if qualified is not None:
        stmt = stmt.where(Lead.qualified == qualified)
    if source:
        stmt = stmt.where(Lead.source == source)
    stmt = stmt.order_by(Lead.score.desc() if sort == "score" else Lead.discovered_at.desc())
    rows = db.execute(stmt).scalars().all()
    total = len(rows)
    start = (page - 1) * page_size
    return {"items":[lead_json(row) for row in rows[start:start+page_size]],"total":total,"page":page,"page_size":page_size}


@router.get("/{lead_id}")
def get_lead(lead_id: int, db: Session = Depends(get_db)):
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead não encontrado")
    return lead_json(lead)


@router.patch("/{lead_id}")
def patch_lead(lead_id: int, payload: LeadPatch, db: Session = Depends(get_db)):
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead não encontrado")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(lead, key, value)
    db.commit()
    db.refresh(lead)
    return lead_json(lead)


@router.delete("/{lead_id}")
def delete_lead(lead_id: int, db: Session = Depends(get_db)):
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead não encontrado")
    db.delete(lead)
    db.commit()
    return {"deleted":True}


def lead_json(lead: Lead) -> dict:
    return {"id":lead.id,"name":lead.name,"username":lead.username,"company":lead.company,"niche":lead.niche,"location":lead.location,"country":lead.country,"language":lead.language,"followers":lead.followers,"score":lead.score,"qualified":lead.qualified,"qualification_status":lead.qualification_status,"source":lead.source,"source_url":lead.source_url,"profile_url":lead.profile_url,"photo_url":lead.photo_url,"bio":lead.bio,"email":lead.email,"phone":lead.phone,"website":lead.website,"reason":lead.reason,"evidence":lead.evidence,"missing_information":lead.missing_information,"message":lead.message,"approach_reason":lead.approach_reason,"opportunity":lead.opportunity,"next_step":lead.next_step,"demo":lead.demo,"discovered_at":lead.discovered_at.isoformat()}
