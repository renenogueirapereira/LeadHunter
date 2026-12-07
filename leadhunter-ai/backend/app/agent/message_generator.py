import json
from ..config import settings
from ..services.gemini_service import generate_gemini_json


async def generate_message(lead: dict, mission: dict) -> dict:
    evidence = lead.get("evidence") or []
    if settings.mock_mode:
        name = lead["name"]
        niche = lead.get("niche") or mission["niche"]
        return {"message": f"Olá, equipe da {name}. Vi o trabalho de {niche.lower()} e gostaria de apresentar uma solução comercial alinhada às necessidades do seu segmento.", "approach_reason": "Identificamos uma presença profissional relevante no nicho.", "opportunity": "Uma conversa inicial pode revelar necessidades comerciais específicas.", "next_step": "Solicitar um breve contato para entender prioridades e contexto."}

    schema = {
        "type": "object",
        "properties": {
            "message": {"type": "string"},
            "approach_reason": {"type": "string"},
            "opportunity": {"type": "string"},
            "next_step": {"type": "string"},
        },
        "required": ["message", "approach_reason", "opportunity", "next_step"],
    }
    prompt = json.dumps({"lead": lead, "evidence": evidence, "mission": mission}, ensure_ascii=False)
    data = await generate_gemini_json(prompt, schema, "Gere apenas rascunho curto, profissional e editável. Use somente evidências reais fornecidas. Não invente relacionamento, cargo, estatística ou necessidade.")
    if len(data["message"].strip()) < 20:
        raise RuntimeError("Gemini gerou uma abordagem incompleta")
    return data
