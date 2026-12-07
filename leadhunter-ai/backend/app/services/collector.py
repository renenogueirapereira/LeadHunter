from .serper_service import collect_serper
from .apify_service import collect_apify


async def collect_leads(mission: dict) -> list[dict]:
    sources = set(mission.get("sources") or ["google"])
    found = []
    if "google" in sources:
        found.extend(await collect_serper(mission))
    if "instagram" in sources:
        found.extend(await collect_apify(mission))
    return found
