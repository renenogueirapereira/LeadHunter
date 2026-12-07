import httpx
from ..config import settings


async def collect_serper(mission: dict) -> list[dict]:
    if settings.mock_mode:
        from ..mocks.mock_data import MOCK_LEADS
        return [dict(item) for item in MOCK_LEADS if item["source"] in ("google", "instagram")][:mission["max_results"]]
    if not settings.serper_api_key:
        raise RuntimeError("SERPER_API_KEY não configurada")
    query = f'{mission["niche"]} {mission["location"]} {mission["country"]}'
    async with httpx.AsyncClient(timeout=settings.api_timeout) as client:
        response = await client.post("https://google.serper.dev/search", headers={"X-API-KEY":settings.serper_api_key}, json={"q":query,"gl":"br","hl":"pt"})
        response.raise_for_status()
        organic = response.json().get("organic", [])
    return [{"name":r.get("title","Nome não informado"),"company":r.get("title"),"niche":mission["niche"],"location":mission["location"],"country":mission["country"],"language":mission["language"],"source":"google","source_url":r.get("link"),"website":r.get("link"),"profile_url":r.get("link"),"bio":r.get("snippet"),"followers":None,"score":50} for r in organic[:mission["max_results"]]]
