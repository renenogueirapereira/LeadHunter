import hashlib
import re


def normalize_text(value: str | None) -> str | None:
    if not value:
        return None
    return re.sub(r"\s+", " ", value.strip())


def normalize_url(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    return value if value.startswith(("http://", "https://")) else f"https://{value}"


def normalize_phone(value: str | None) -> str | None:
    if not value:
        return None
    digits = re.sub(r"\D", "", value)
    return digits or None


def normalize_lead(raw: dict) -> dict:
    lead = dict(raw)
    lead["name"] = normalize_text(raw.get("name")) or normalize_text(raw.get("company")) or "Nome não informado"
    lead["company"] = normalize_text(raw.get("company"))
    lead["username"] = re.sub(r"[^a-zA-Z0-9_.-]", "", (raw.get("username") or "").lstrip("@")) or None
    lead["location"] = normalize_text(raw.get("location"))
    lead["country"] = normalize_text(raw.get("country"))
    lead["language"] = normalize_text(raw.get("language"))
    lead["website"] = normalize_url(raw.get("website"))
    lead["source_url"] = normalize_url(raw.get("source_url"))
    lead["profile_url"] = normalize_url(raw.get("profile_url"))
    lead["phone"] = normalize_phone(raw.get("phone"))
    email = normalize_text(raw.get("email"))
    lead["email"] = email.lower() if email else None
    lead["followers"] = raw.get("followers") if isinstance(raw.get("followers"), int) and raw.get("followers") >= 0 else None
    seed = f"{lead['source_url'] or ''}|{lead['profile_url'] or ''}|{lead['email'] or ''}|{lead['name'].lower()}|{(lead['location'] or '').lower()}"
    lead["dedupe_key"] = hashlib.sha256(seed.encode()).hexdigest()
    return lead


def normalize_and_dedupe(raw_leads: list[dict]) -> list[dict]:
    unique: dict[str, dict] = {}
    for raw in raw_leads:
        lead = normalize_lead(raw)
        unique.setdefault(lead["dedupe_key"], lead)
    return list(unique.values())
