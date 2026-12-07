import httpx
from typing import Any

from ..config import settings


BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


async def list_gemini_models() -> list[dict[str, Any]]:
    if not settings.gemini_api_key:
        return []
    async with httpx.AsyncClient(timeout=settings.api_timeout) as client:
        response = await client.get(
            f"{BASE_URL}/models",
            headers={"x-goog-api-key": settings.gemini_api_key},
        )
        response.raise_for_status()
        return response.json().get("models", [])


async def generate_gemini_json(
    prompt: str,
    schema: dict[str, Any],
    system_instruction: str,
) -> dict[str, Any]:
    if settings.mock_mode:
        raise RuntimeError("generate_gemini_json não deve ser chamado em MOCK_MODE")
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY não configurada")

    model = settings.gemini_model.strip() or "gemini-2.5-flash"
    payload = {
        "system_instruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
        },
    }

    async with httpx.AsyncClient(timeout=settings.api_timeout) as client:
        response = await client.post(
            f"{BASE_URL}/models/{model}:generateContent",
            headers={"x-goog-api-key": settings.gemini_api_key},
            json=payload,
        )
        if response.status_code == 404:
            raise RuntimeError(
                f"Modelo Gemini '{model}' indisponível para esta conta. Configure GEMINI_MODEL para um modelo disponível."
            )
        if response.status_code in (429, 503):
            raise RuntimeError("Limite de requisições ou indisponibilidade temporária do Gemini")
        response.raise_for_status()

    candidates = response.json().get("candidates", [])
    if not candidates:
        raise RuntimeError("Gemini não retornou candidatos")

    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    if not text:
        raise RuntimeError("Gemini não retornou conteúdo estruturado")

    import json

    try:
        result = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Gemini retornou JSON inválido") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Gemini retornou uma estrutura inesperada")
    return result
