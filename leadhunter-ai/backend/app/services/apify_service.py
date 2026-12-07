import httpx
from ..config import settings


async def collect_apify(mission: dict) -> list[dict]:
    if settings.mock_mode:
        from ..mocks.mock_data import MOCK_LEADS
        return [dict(item) for item in MOCK_LEADS if item["source"] == "instagram"][:mission["max_results"]]
    if not settings.apify_api_token:
        raise RuntimeError("APIFY_API_TOKEN não configurada")
    if not settings.apify_actor_id:
        raise RuntimeError("APIFY_ACTOR_ID não configurado")
    url = f"https://api.apify.com/v2/acts/{settings.apify_actor_id}/run-sync-get-dataset-items"
    payload = {"search":f'{mission["niche"]} {mission["location"]}',"maxItems":mission["max_results"]}
    async with httpx.AsyncClient(timeout=settings.api_timeout) as client:
        response = await client.post(url, params={"token":settings.apify_api_token}, json=payload)
        response.raise_for_status()
        items = response.json()
    return [{"name":i.get("fullName") or i.get("name") or i.get("username") or "Nome não informado","username":i.get("username"),"company":i.get("fullName"),"niche":mission["niche"],"location":i.get("location") or mission["location"],"country":mission["country"],"language":mission["language"],"followers":i.get("followersCount") or i.get("followers"),"source":"instagram","source_url":i.get("url"),"profile_url":i.get("url"),"photo_url":i.get("profilePicUrl"),"website":i.get("externalUrl"),"email":i.get("email"),"phone":i.get("phone"),"bio":i.get("biography"),"score":50} for i in items]
