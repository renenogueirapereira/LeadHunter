import asyncio
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from ..config import settings
from ..database import SessionLocal
from ..models.entities import Lead, Mission, MissionCheckpoint, MissionEvent, MissionLead
from ..services.collector import collect_leads
from .lead_normalizer import normalize_and_dedupe
from .lead_qualifier import Qualification, qualify_leads
from .message_generator import generate_messages
from .query_generator import generate_queries
from .verification import verify_lead

running_tasks: dict[int, asyncio.Task] = {}
cancelled: set[int] = set()
semaphore = asyncio.Semaphore(settings.max_concurrent_tasks)
logger = logging.getLogger("leadhunter.missions")


def utcnow():
    return datetime.now(timezone.utc)


def event(db, mission_id: int, kind: str, message: str, data: dict | None = None):
    db.add(MissionEvent(mission_id=mission_id, type=kind, message=message, data=data or {}))
    db.commit()


def safe_error_message(error: Exception) -> str:
    message = str(error) or error.__class__.__name__
    for secret in (settings.gemini_api_key, settings.serper_api_key, settings.apify_api_token):
        if secret:
            message = message.replace(secret, "[redigido]")
    return message[:2000]


def log_mission(event_name: str, mission_id: int, **fields):
    logger.info(json.dumps({"event": event_name, "mission_id": mission_id, **fields}, ensure_ascii=False))


def _get_checkpoint(db, mission_id: int, step: str) -> MissionCheckpoint | None:
    return db.execute(select(MissionCheckpoint).where(
        MissionCheckpoint.mission_id == mission_id,
        MissionCheckpoint.step == step,
    )).scalar_one_or_none()


def _save_checkpoint(
    db,
    mission_id: int,
    step: str,
    status: str,
    *,
    result=None,
    error: str | None = None,
    increment_attempt: bool = False,
) -> None:
    checkpoint = _get_checkpoint(db, mission_id, step)
    if checkpoint is None:
        checkpoint = MissionCheckpoint(mission_id=mission_id, step=step, status=status, attempts=0)
        db.add(checkpoint)
    checkpoint.status = status
    checkpoint.error = error
    if result is not None:
        checkpoint.result = result
    if increment_attempt:
        checkpoint.attempts += 1
    db.commit()


def _completed_result(db, mission_id: int, step: str):
    checkpoint = _get_checkpoint(db, mission_id, step)
    return checkpoint.result if checkpoint and checkpoint.status == "completed" else None


def _persist_normalized_leads(db, mission_id: int, normalized: list[dict]) -> list[int]:
    lead_ids = []
    columns = set(Lead.__table__.columns.keys())
    classification_fields = {
        "score", "qualified", "qualification_status", "reason", "evidence",
        "missing_information", "message", "approach_reason", "opportunity", "next_step", "demo",
    }
    for raw in normalized:
        lead = db.execute(select(Lead).where(Lead.dedupe_key == raw["dedupe_key"])).scalar_one_or_none()
        if lead is None:
            values = {key: value for key, value in raw.items() if key in columns}
            values["qualified"] = False
            values["qualification_status"] = "pending"
            lead = Lead(**values)
            db.add(lead)
            db.flush()
        elif not lead.qualified:
            for key, value in raw.items():
                if key in columns and key not in classification_fields:
                    setattr(lead, key, value)
            lead.qualification_status = "pending"

        linked = db.execute(select(MissionLead).where(
            MissionLead.mission_id == mission_id,
            MissionLead.lead_id == lead.id,
        )).scalar_one_or_none()
        if linked is None:
            db.add(MissionLead(mission_id=mission_id, lead_id=lead.id))
        lead_ids.append(lead.id)
    db.commit()
    return lead_ids


def _set_lead_qualification_status(db, lead_ids: list[int], status: str) -> None:
    for lead_id in lead_ids:
        lead = db.get(Lead, lead_id)
        if lead is not None and not lead.qualified:
            lead.qualification_status = status
    db.commit()


def _persist_qualifications(db, lead_ids: list[int], qualifications: list[Qualification]) -> None:
    if len(lead_ids) != len(qualifications):
        raise RuntimeError(
            f"Gemini qualificou {len(qualifications)} de {len(lead_ids)} leads; nenhum resultado parcial foi descartado."
        )
    for lead_id, qualification in zip(lead_ids, qualifications):
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise RuntimeError(f"Lead {lead_id} desapareceu antes da persistencia da qualificacao")
        if not lead.qualified or qualification.qualified:
            lead.score = qualification.score
            lead.qualified = qualification.qualified
            lead.reason = qualification.reason
            lead.evidence = qualification.evidence
            lead.missing_information = qualification.missing_information
            lead.demo = settings.mock_mode
        lead.qualification_status = "completed"
    db.commit()


async def run_pipeline(mission_id: int):
    async with semaphore:
        db = SessionLocal()
        try:
            mission = db.get(Mission, mission_id)
            if not mission:
                return
            config = dict(mission.config)
            sources = set(config.get("sources") or ["google"])
            mission.error = None
            mission.started_at = utcnow()
            db.commit()
            log_mission("mission_started", mission_id, sources=sorted(sources))

            queries = []
            if "google" in sources:
                mission.status = "generating_queries"
                db.commit()
                event(db, mission_id, "stage", "Gerando consultas", {"stage": "generating_queries", "progress": 10})
                queries = await generate_queries(config)
            else:
                event(db, mission_id, "stage", "Preparando a busca", {"stage": "collecting", "progress": 15})

            mission.status = "collecting"
            db.commit()
            planned_search_count = len(queries) + (1 if sources & {"google_maps", "instagram"} else 0)
            event(db, mission_id, "queries", "Consultas preparadas", {
                "queries": queries,
                "planned_search_count": planned_search_count,
                "progress": 25,
            })
            attempted_search_count = 0

            def count_search():
                nonlocal attempted_search_count
                attempted_search_count += 1

            def report_apify_status(details: dict):
                status = details.get("status", "UNKNOWN")
                event(db, mission_id, "progress", f"Apify: {status}", {
                    "stage": "collecting",
                    "apify_run_id": details.get("run_id"),
                    "apify_status": status,
                })

            collection_checkpoint = _completed_result(db, mission_id, "collection")
            if isinstance(collection_checkpoint, dict) and isinstance(collection_checkpoint.get("found"), list):
                found = collection_checkpoint["found"]
                search_count = int(collection_checkpoint.get("searched_count", 0))
                event(db, mission_id, "progress", "Resultados de busca recuperados do checkpoint", {
                    "stage": "collecting", "progress": 35, "resumed": True,
                })
            else:
                _save_checkpoint(db, mission_id, "collection", "running", increment_attempt=True)
                try:
                    found = await collect_leads(
                        config,
                        queries,
                        on_search=count_search,
                        on_apify_status=report_apify_status,
                    )
                except Exception as exc:
                    _save_checkpoint(db, mission_id, "collection", "failed", error=safe_error_message(exc))
                    raise
                search_count = planned_search_count if settings.mock_mode else attempted_search_count
                _save_checkpoint(db, mission_id, "collection", "completed", result={
                    "found": found,
                    "searched_count": search_count,
                })

            mission.searched_count = search_count
            mission.found_count = len(found)
            mission.status = "normalizing"
            db.commit()
            event(db, mission_id, "stage", "Normalizando resultados", {
                "stage": "normalizing", "progress": 40, "found": len(found),
            })

            normalized = normalize_and_dedupe(found)
            # Persist each normalized source record before any Gemini work.
            lead_ids = _persist_normalized_leads(db, mission_id, normalized)
            event(db, mission_id, "progress", "Resultados brutos persistidos antes da qualificacao", {
                "stage": "qualifying",
                "progress": 48,
                "found": len(found),
                "normalized": len(normalized),
                "persisted": len(lead_ids),
            })
            mission.status = "qualifying"
            db.commit()
            event(db, mission_id, "stage", "Qualificando leads", {"stage": "qualifying", "progress": 55})

            qualification_checkpoint = _completed_result(db, mission_id, "qualifications")
            if isinstance(qualification_checkpoint, list) and len(qualification_checkpoint) == len(normalized):
                try:
                    qualifications = [Qualification(**item) for item in qualification_checkpoint]
                except Exception as exc:
                    _set_lead_qualification_status(db, lead_ids, "failed")
                    _save_checkpoint(db, mission_id, "qualifications", "failed", error="Stored qualification checkpoint failed validation")
                    raise RuntimeError("Stored qualification checkpoint does not match the qualification schema") from exc
                event(db, mission_id, "progress", "Qualificacoes recuperadas do checkpoint", {
                    "stage": "qualifying", "progress": 68, "resumed": True,
                })
            else:
                _save_checkpoint(db, mission_id, "qualifications", "running", increment_attempt=True)

                def report_qualification_progress(completed: int, total: int):
                    event(db, mission_id, "progress", f"Qualificacao: {completed}/{total}", {
                        "stage": "qualifying",
                        "progress": 55 + int(13 * completed / max(total, 1)),
                        "completed": completed,
                        "total": total,
                    })

                try:
                    qualifications = await qualify_leads(
                        normalized,
                        config,
                        mission_id=mission_id,
                        on_batch=report_qualification_progress,
                    )
                except Exception as exc:
                    _set_lead_qualification_status(db, lead_ids, "failed")
                    _save_checkpoint(db, mission_id, "qualifications", "failed", error=safe_error_message(exc))
                    event(db, mission_id, "qualification_failed", "Qualificacao Gemini falhou; resultados do Apify foram preservados", {
                        "stage": "qualifying",
                        "qualification_status": "failed",
                        "preserved_leads": len(lead_ids),
                        "error": safe_error_message(exc),
                    })
                    raise

                if len(qualifications) != len(normalized) or any(not isinstance(item, Qualification) for item in qualifications):
                    _set_lead_qualification_status(db, lead_ids, "failed")
                    _save_checkpoint(db, mission_id, "qualifications", "failed", error="Gemini returned a result count or type mismatch")
                    raise RuntimeError(
                        f"Qualificacao incompleta: recebidos {len(qualifications)} resultados para {len(normalized)} leads."
                    )
                _save_checkpoint(db, mission_id, "qualifications", "completed", result=[
                    item.model_dump() for item in qualifications
                ])

            if len(qualifications) != len(normalized) or any(not isinstance(item, Qualification) for item in qualifications):
                _set_lead_qualification_status(db, lead_ids, "failed")
                _save_checkpoint(db, mission_id, "qualifications", "failed", error="Gemini returned a result count or type mismatch")
                raise RuntimeError(
                    f"Qualificacao incompleta: recebidos {len(qualifications)} resultados para {len(normalized)} leads."
                )
            try:
                _persist_qualifications(db, lead_ids, qualifications)
            except Exception as exc:
                _set_lead_qualification_status(db, lead_ids, "failed")
                _save_checkpoint(db, mission_id, "qualifications", "failed", error=safe_error_message(exc))
                raise

            qualified_indices = [index for index, item in enumerate(qualifications) if item.qualified]
            message_inputs = []
            for index in qualified_indices:
                normalized[index].update(qualifications[index].model_dump())
                message_inputs.append(normalized[index])

            message_checkpoint = _completed_result(db, mission_id, "messages")
            if isinstance(message_checkpoint, list) and len(message_checkpoint) == len(message_inputs):
                generated_messages = message_checkpoint
                event(db, mission_id, "progress", "Mensagens recuperadas do checkpoint", {
                    "stage": "generating_messages", "progress": 82, "resumed": True,
                })
            else:
                _save_checkpoint(db, mission_id, "messages", "running", increment_attempt=True)

                def report_message_progress(completed: int, total: int):
                    event(db, mission_id, "progress", f"Mensagens: {completed}/{total}", {
                        "stage": "generating_messages",
                        "progress": 70 + int(12 * completed / max(total, 1)),
                        "completed": completed,
                        "total": total,
                    })

                mission.status = "generating_messages"
                db.commit()
                try:
                    generated_messages = await generate_messages(
                        message_inputs,
                        config,
                        mission_id=mission_id,
                        on_batch=report_message_progress,
                    )
                except Exception as exc:
                    _save_checkpoint(db, mission_id, "messages", "failed", error=safe_error_message(exc))
                    raise
                _save_checkpoint(db, mission_id, "messages", "completed", result=generated_messages)

            required_message_fields = {"message", "approach_reason", "opportunity", "next_step"}
            if len(generated_messages) != len(qualified_indices) or any(
                not isinstance(item, dict)
                or not required_message_fields.issubset(item)
                or any(not isinstance(item[key], str) for key in required_message_fields)
                for item in generated_messages
            ):
                _save_checkpoint(db, mission_id, "messages", "failed", error="Gemini returned an incomplete message list")
                raise RuntimeError("Gemini returned messages that do not match the required schema")

            message_by_index = dict(zip(qualified_indices, generated_messages))
            qualified_count = 0
            discarded = 0
            for index, raw in enumerate(normalized):
                if mission_id in cancelled:
                    mission.status = "cancelled"
                    mission.completed_at = utcnow()
                    db.commit()
                    return

                qualification = qualifications[index]
                raw.update(qualification.model_dump())
                raw["demo"] = settings.mock_mode
                lead = db.get(Lead, lead_ids[index])
                if lead is None:
                    raise RuntimeError(f"Lead {lead_ids[index]} disappeared before final persistence")

                if qualification.qualified:
                    raw.update(message_by_index[index])
                    valid, verification_errors = verify_lead(raw, config)
                    if not valid:
                        discarded += 1
                        lead.qualified = False
                        lead.qualification_status = "completed"
                        lead.reason = "Lead descartado na verificacao: " + "; ".join(verification_errors)
                        lead.evidence = qualification.evidence
                        lead.missing_information = qualification.missing_information
                        db.commit()
                        event(db, mission_id, "lead_discarded", "Lead descartado na verificacao", {
                            "index": index + 1,
                            "reasons": verification_errors,
                            "discarded": discarded,
                        })
                    else:
                        lead.qualified = True
                        lead.qualification_status = "completed"
                        lead.score = qualification.score
                        lead.reason = qualification.reason
                        lead.evidence = qualification.evidence
                        lead.missing_information = qualification.missing_information
                        lead.message = raw["message"]
                        lead.approach_reason = raw["approach_reason"]
                        lead.opportunity = raw["opportunity"]
                        lead.next_step = raw["next_step"]
                        lead.demo = settings.mock_mode
                        qualified_count += 1
                else:
                    discarded += 1
                    lead.qualification_status = "completed"

                db.commit()
                progress = 55 + int(40 * (index + 1) / max(len(normalized), 1))
                event(db, mission_id, "progress", f"Lead {index + 1} processado", {
                    "progress": progress,
                    "qualified": qualified_count,
                    "discarded": discarded,
                })

            pending_lead_ids = db.execute(
                select(Lead.id)
                .join(MissionLead, MissionLead.lead_id == Lead.id)
                .where(
                    MissionLead.mission_id == mission_id,
                    Lead.qualification_status != "completed",
                )
            ).scalars().all()
            if pending_lead_ids:
                raise RuntimeError(
                    f"Missao nao pode ser concluida: {len(pending_lead_ids)} leads ainda estao sem qualificacao concluida."
                )

            mission.status = "completed_empty" if not normalized else "completed"
            mission.completed_at = utcnow()
            mission.qualified_count = qualified_count
            mission.discarded_count = discarded
            completion_kind = "completed_empty" if not normalized else "completed"
            completion_message = "Busca concluida sem resultados" if not normalized else "Missao concluida"
            event(db, mission_id, completion_kind, completion_message, {
                "progress": 100,
                "found": len(found),
                "persisted": len(lead_ids),
                "qualified": qualified_count,
                "discarded": discarded,
            })
            log_mission(completion_kind, mission_id, found=len(found), persisted=len(lead_ids), qualified=qualified_count, discarded=discarded)
        except asyncio.CancelledError:
            db.rollback()
            mission = db.get(Mission, mission_id)
            if mission:
                mission.status = "cancelled"
                mission.completed_at = utcnow()
                db.commit()
            log_mission("mission_cancelled", mission_id)
        except Exception as exc:
            safe_message = safe_error_message(exc)
            db.rollback()
            mission = db.get(Mission, mission_id)
            if mission:
                mission.status = "failed"
                mission.completed_at = utcnow()
                mission.error = safe_message
                event(db, mission_id, "error", "Falha na execucao", {"error": safe_message})
            logger.exception(json.dumps({"event": "mission_failed", "mission_id": mission_id, "error": safe_message}, ensure_ascii=False))
        finally:
            cancelled.discard(mission_id)
            running_tasks.pop(mission_id, None)
            db.close()
