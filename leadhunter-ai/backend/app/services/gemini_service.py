import asyncio
import hashlib
import json
import logging
import math
import re
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import select

from ..config import settings
from ..database import SessionLocal
from ..models.entities import GeminiCache, GeminiUsage

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
logger = logging.getLogger("leadhunter.gemini")


async def list_gemini_models() -> list[dict[str, Any]]:
    if not settings.gemini_api_key:
        return []
    async with httpx.AsyncClient(timeout=settings.gemini_timeout_seconds) as client:
        response = await client.get(
            f"{BASE_URL}/models",
            headers={"x-goog-api-key": settings.gemini_api_key},
        )
        response.raise_for_status()
        return response.json().get("models", [])


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class GeminiResponseError(RuntimeError):
    def __init__(
        self,
        category: str,
        detail: str,
        *,
        line: int | None = None,
        column: int | None = None,
        recoverable: bool = True,
    ):
        self.category = category
        self.detail = detail
        self.line = line
        self.column = column
        self.recoverable = recoverable
        location = f" at line {line}, column {column}" if line is not None and column is not None else ""
        super().__init__(f"Gemini response {category}{location}: {detail}")


def _parse_json_response(text: str, *, finish_reason: str = "") -> Any:
    if finish_reason.upper() == "MAX_TOKENS":
        raise GeminiResponseError("truncated", "Gemini stopped at the output token limit")
    candidate = text.strip()
    if not candidate:
        raise GeminiResponseError("empty", "Gemini returned no text")

    if candidate.startswith("```"):
        fenced = re.fullmatch(r"```(?:json)?[ \t]*(?:\r?\n)?(.*?)(?:\r?\n)?```", candidate, re.IGNORECASE | re.DOTALL)
        if fenced:
            candidate = fenced.group(1).strip()
        elif not candidate.endswith("```"):
            raise GeminiResponseError("truncated", "Markdown JSON fence was not closed")
        else:
            raise GeminiResponseError("invalid_json", "Markdown fence does not contain a JSON block")

    try:
        return json.loads(candidate)
    except json.JSONDecodeError as exc:
        decoder = json.JSONDecoder()
        for match in re.finditer(r"[\[{]", candidate):
            try:
                _value, end = decoder.raw_decode(candidate, match.start())
            except json.JSONDecodeError:
                continue
            if candidate[:match.start()].strip() or candidate[end:].strip():
                raise GeminiResponseError("extra_text", "Non-JSON text appeared outside the JSON object") from exc

        is_truncated = "unterminated" in exc.msg.lower() or exc.pos >= max(0, len(candidate) - 1)
        category = "truncated" if is_truncated else "invalid_json"
        raise GeminiResponseError(
            category,
            f"JSON parser error: {exc.msg}",
            line=exc.lineno,
            column=exc.colno,
        ) from exc


def _validate_schema(value: Any, schema: dict, path: str = "result") -> None:
    expected = schema.get("type")
    type_ok = {
        "object": lambda item: isinstance(item, dict),
        "array": lambda item: isinstance(item, list),
        "string": lambda item: isinstance(item, str),
        "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
        "number": lambda item: isinstance(item, (int, float)) and not isinstance(item, bool),
        "boolean": lambda item: isinstance(item, bool),
    }
    if expected in type_ok and not type_ok[expected](value):
        raise GeminiResponseError("schema_mismatch", f"Expected {expected} at {path}")
    if "enum" in schema and value not in schema["enum"]:
        raise GeminiResponseError("schema_mismatch", f"Value is outside enum at {path}")
    if expected == "object":
        for key in schema.get("required", []):
            if key not in value:
                raise GeminiResponseError("schema_mismatch", f"Required field missing at {path}.{key}")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            unexpected = set(value) - set(properties)
            if unexpected:
                raise GeminiResponseError("schema_mismatch", f"Unexpected field at {path}.{sorted(unexpected)[0]}")
        for key, child_schema in properties.items():
            if key in value:
                _validate_schema(value[key], child_schema, f"{path}.{key}")
    elif expected == "array":
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", math.inf):
            raise GeminiResponseError("schema_mismatch", f"Unexpected item count at {path}")
        for index, item in enumerate(value):
            _validate_schema(item, schema.get("items", {}), f"{path}[{index}]")
    elif expected in {"integer", "number"}:
        if value < schema.get("minimum", -math.inf) or value > schema.get("maximum", math.inf):
            raise GeminiResponseError("schema_mismatch", f"Value is outside numeric bounds at {path}")
    elif expected == "string":
        if len(value) > schema.get("maxLength", math.inf):
            raise GeminiResponseError("schema_mismatch", f"Text is too long at {path}")
        if len(value) < schema.get("minLength", 0):
            raise GeminiResponseError("schema_mismatch", f"Text is too short at {path}")


def _estimate_input_tokens(payload: dict) -> int:
    # Conservative local estimate for preflight; usageMetadata remains the measured value.
    encoded_bytes = len(_canonical_json(payload).encode("utf-8"))
    return max(1, math.ceil(encoded_bytes / 2))


def _cache_key(model: str, operation: str, payload: dict) -> str:
    material = _canonical_json({"model": model, "operation": operation, "payload": payload})
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _read_cache(cache_key: str) -> GeminiCache | None:
    with SessionLocal() as db:
        cached = db.get(GeminiCache, cache_key)
        if cached is None:
            return None
        created = cached.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - created).total_seconds()
        if age > settings.gemini_cache_ttl_days * 86400:
            db.delete(cached)
            db.commit()
            return None
        return GeminiCache(
            cache_key=cached.cache_key,
            operation=cached.operation,
            model=cached.model,
            result=cached.result,
            prompt_tokens=cached.prompt_tokens,
            output_tokens=cached.output_tokens,
            created_at=cached.created_at,
        )


def _usage_totals(mission_id: int) -> tuple[int, int]:
    with SessionLocal() as db:
        rows = db.execute(
            select(
                GeminiUsage.prompt_tokens,
                GeminiUsage.estimated_input_tokens,
                GeminiUsage.output_tokens,
            ).where(GeminiUsage.mission_id == mission_id, GeminiUsage.cache_hit.is_(False))
        ).all()
        reserved_tokens = sum(max(int(prompt or 0), int(estimate or 0)) + int(output or 0) for prompt, estimate, output in rows)
        return len(rows), reserved_tokens


def _record_usage(
    *,
    mission_id: int | None,
    operation: str,
    model: str,
    estimated_input_tokens: int,
    prompt_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
    cache_hit: bool = False,
    success: bool,
    retry_number: int = 0,
) -> None:
    estimated_cost = None
    if settings.gemini_input_price_per_million_usd is not None and settings.gemini_output_price_per_million_usd is not None:
        estimated_cost = (
            (prompt_tokens or estimated_input_tokens) * settings.gemini_input_price_per_million_usd
            + output_tokens * settings.gemini_output_price_per_million_usd
        ) / 1_000_000
    with SessionLocal() as db:
        db.add(GeminiUsage(
            mission_id=mission_id,
            operation=operation,
            model=model,
            estimated_input_tokens=estimated_input_tokens,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            cache_hit=cache_hit,
            success=success,
            retry_number=retry_number,
            estimated_cost_usd=estimated_cost,
        ))
        db.commit()
    logger.info(json.dumps({
        "event": "gemini_call",
        "mission_id": mission_id,
        "operation": operation,
        "model": model,
        "estimated_input_tokens": estimated_input_tokens,
        "prompt_tokens": prompt_tokens,
        "output_tokens": output_tokens,
        "latency_ms": latency_ms,
        "cache_hit": cache_hit,
        "success": success,
        "retry_number": retry_number,
        "estimated_cost_usd": estimated_cost,
    }, ensure_ascii=False))


def _write_cache(cache_key: str, operation: str, model: str, result: dict, prompt_tokens: int, output_tokens: int) -> None:
    with SessionLocal() as db:
        db.merge(GeminiCache(
            cache_key=cache_key,
            operation=operation,
            model=model,
            result=result,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
        ))
        db.commit()


def _check_mission_budget(mission_id: int | None, estimated_input_tokens: int, max_output_tokens: int) -> None:
    if mission_id is None:
        return
    calls, tokens = _usage_totals(mission_id)
    if calls >= settings.gemini_max_calls_per_mission:
        raise RuntimeError(
            f"Limite Gemini da missÃ£o atingido ({calls}/{settings.gemini_max_calls_per_mission} chamadas). Progresso parcial preservado."
        )
    if tokens + estimated_input_tokens + max_output_tokens > settings.gemini_max_tokens_per_mission:
        raise RuntimeError(
            f"Limite de tokens Gemini da missÃ£o seria excedido ({tokens}/{settings.gemini_max_tokens_per_mission} usados). Progresso parcial preservado."
        )


def _int_or_zero(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


async def generate_gemini_json(
    prompt: str,
    schema: dict[str, Any],
    system_instruction: str,
    *,
    operation: str = "unspecified",
    mission_id: int | None = None,
    max_output_tokens: int | None = None,
) -> dict[str, Any]:
    if settings.mock_mode:
        raise RuntimeError("generate_gemini_json n?o deve ser chamado em MOCK_MODE")
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY n?o configurada")

    model = settings.gemini_model.strip() or "gemini-3.5-flash-lite"
    output_limit = min(max_output_tokens or settings.gemini_max_output_tokens_per_call, settings.gemini_max_output_tokens_per_call)
    payload = {
        "system_instruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": output_limit,
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
        },
    }
    initial_estimate = _estimate_input_tokens(payload)
    if initial_estimate > settings.gemini_max_input_tokens_per_call:
        raise RuntimeError(
            f"Entrada estimada para {operation} excede o limite configurado ({initial_estimate}/{settings.gemini_max_input_tokens_per_call} tokens)."
        )

    key = _cache_key(model, operation, payload)
    cached = _read_cache(key)
    if cached:
        _record_usage(
            mission_id=mission_id,
            operation=operation,
            model=model,
            estimated_input_tokens=0,
            cache_hit=True,
            success=True,
        )
        return cached.result

    headers = {"x-goog-api-key": settings.gemini_api_key}
    url = f"{BASE_URL}/models/{model}:generateContent"
    retryable_statuses = {408, 429, 500, 502, 503, 504}
    transient_limit = settings.gemini_max_retries
    recovery_limit = settings.gemini_json_recovery_attempts
    transient_retries = 0
    recovery_retries = 0
    attempt_number = 0
    current_payload = payload
    current_output_limit = output_limit

    while attempt_number < transient_limit + recovery_limit + 1:
        estimated_input_tokens = _estimate_input_tokens(current_payload)
        if estimated_input_tokens > settings.gemini_max_input_tokens_per_call:
            raise RuntimeError(
                f"Entrada de recuperacao para {operation} excede o limite configurado ({estimated_input_tokens}/{settings.gemini_max_input_tokens_per_call} tokens)."
            )
        _check_mission_budget(mission_id, estimated_input_tokens, current_output_limit)
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=settings.gemini_timeout_seconds) as client:
                response = await client.post(url, headers=headers, json=current_payload)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            _record_usage(
                mission_id=mission_id, operation=operation, model=model,
                estimated_input_tokens=estimated_input_tokens,
                latency_ms=latency_ms, success=False, retry_number=attempt_number,
            )
            if transient_retries >= transient_limit:
                raise RuntimeError(
                    f"Falha temporaria de comunicacao com Gemini apos {attempt_number + 1} tentativas"
                ) from exc
            await asyncio.sleep(settings.gemini_retry_base_seconds * (2 ** transient_retries))
            transient_retries += 1
            attempt_number += 1
            continue

        latency_ms = int((time.perf_counter() - started) * 1000)
        if response.status_code in retryable_statuses:
            _record_usage(
                mission_id=mission_id, operation=operation, model=model,
                estimated_input_tokens=estimated_input_tokens,
                latency_ms=latency_ms, success=False, retry_number=attempt_number,
            )
            if transient_retries >= transient_limit:
                raise RuntimeError(
                    f"Gemini indisponivel apos {attempt_number + 1} tentativas (HTTP {response.status_code})"
                )
            retry_after = response.headers.get("Retry-After", "")
            delay = (
                min(float(retry_after), 10)
                if retry_after.replace(".", "", 1).isdigit()
                else settings.gemini_retry_base_seconds * (2 ** transient_retries)
            )
            await asyncio.sleep(delay)
            transient_retries += 1
            attempt_number += 1
            continue
        if response.status_code == 404:
            _record_usage(
                mission_id=mission_id, operation=operation, model=model,
                estimated_input_tokens=estimated_input_tokens, latency_ms=latency_ms,
                success=False, retry_number=attempt_number,
            )
            raise RuntimeError(f"Modelo Gemini '{model}' indisponivel (HTTP 404)")
        if response.status_code in (401, 403):
            _record_usage(
                mission_id=mission_id, operation=operation, model=model,
                estimated_input_tokens=estimated_input_tokens, latency_ms=latency_ms,
                success=False, retry_number=attempt_number,
            )
            raise RuntimeError("Gemini rejeitou a chave ou a conta nao tem acesso ao modelo; confira GEMINI_API_KEY e GEMINI_MODEL")
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            _record_usage(
                mission_id=mission_id, operation=operation, model=model,
                estimated_input_tokens=estimated_input_tokens, latency_ms=latency_ms,
                success=False, retry_number=attempt_number,
            )
            raise RuntimeError(f"Gemini respondeu com HTTP {response.status_code}") from exc

        response_text = ""
        finish_reason = ""
        try:
            try:
                body = response.json()
            except ValueError as exc:
                raise GeminiResponseError("invalid_envelope", "Gemini HTTP response was not valid JSON") from exc
            if not isinstance(body, dict):
                raise GeminiResponseError("invalid_envelope", "Gemini HTTP response root was not an object")
            prompt_feedback = body.get("promptFeedback") or {}
            block_reason = prompt_feedback.get("blockReason") if isinstance(prompt_feedback, dict) else None
            if block_reason:
                raise GeminiResponseError("blocked", f"Prompt blocked ({block_reason})", recoverable=False)
            candidates = body.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                raise GeminiResponseError("empty", "Gemini returned no candidates")
            candidate = candidates[0]
            if not isinstance(candidate, dict):
                raise GeminiResponseError("invalid_envelope", "Gemini candidate had an unexpected type")
            finish_reason = str(candidate.get("finishReason") or "")
            if finish_reason.upper() in {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT"}:
                raise GeminiResponseError("blocked", f"Generation stopped ({finish_reason})", recoverable=False)
            content = candidate.get("content")
            if not isinstance(content, dict):
                raise GeminiResponseError("invalid_envelope", "Gemini candidate content was not an object")
            parts = content.get("parts", [])
            if not isinstance(parts, list):
                raise GeminiResponseError("invalid_envelope", "Gemini candidate parts were not an array")
            response_text = "".join(
                part.get("text", "") for part in parts
                if isinstance(part, dict)
                and not part.get("thought", False)
                and isinstance(part.get("text", ""), str)
            )
            result = _parse_json_response(response_text, finish_reason=finish_reason)
            if not isinstance(result, dict):
                raise GeminiResponseError("unexpected_structure", "Expected a JSON object at the response root")
            _validate_schema(result, schema)
        except GeminiResponseError as exc:
            _record_usage(
                mission_id=mission_id, operation=operation, model=model,
                estimated_input_tokens=estimated_input_tokens,
                latency_ms=latency_ms, success=False, retry_number=attempt_number,
            )
            logger.warning(json.dumps({
                "event": "gemini_output_invalid",
                "mission_id": mission_id,
                "operation": operation,
                "model": model,
                "category": exc.category,
                "line": exc.line,
                "column": exc.column,
                "response_chars": len(response_text),
                "finish_reason": finish_reason,
                "attempt": attempt_number,
            }, ensure_ascii=False))
            if not exc.recoverable or recovery_retries >= recovery_limit:
                raise RuntimeError(str(exc)) from exc

            recovery_retries += 1
            attempt_number += 1
            current_payload = json.loads(json.dumps(current_payload))
            instruction = current_payload["system_instruction"]["parts"][0]["text"]
            current_payload["system_instruction"]["parts"][0]["text"] = (
                instruction
                + "\n\nRECOVERY: return one complete JSON object matching the supplied schema. "
                + "Do not include Markdown fences or any text outside the JSON object."
            )
            current_payload["generationConfig"]["temperature"] = 0
            if exc.category == "truncated":
                current_output_limit = min(
                    settings.gemini_max_output_tokens_per_call,
                    max(current_output_limit + 128, current_output_limit * 2),
                )
                current_payload["generationConfig"]["maxOutputTokens"] = current_output_limit
            continue

        usage = body.get("usageMetadata")
        usage = usage if isinstance(usage, dict) else {}
        prompt_tokens = _int_or_zero(usage.get("promptTokenCount"))
        output_tokens = _int_or_zero(usage.get("candidatesTokenCount")) + _int_or_zero(usage.get("thoughtsTokenCount"))
        _record_usage(
            mission_id=mission_id, operation=operation, model=model,
            estimated_input_tokens=estimated_input_tokens,
            prompt_tokens=prompt_tokens, output_tokens=output_tokens,
            latency_ms=latency_ms, success=True, retry_number=attempt_number,
        )
        _write_cache(key, operation, model, result, prompt_tokens, output_tokens)
        return result

    raise RuntimeError("Gemini exceeded the bounded retry and recovery attempts")
