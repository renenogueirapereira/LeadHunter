

def verify_lead(lead: dict, mission: dict) -> tuple[bool, list[str]]:
    errors = []
    if not lead.get("source") or not lead.get("source_url"):
        errors.append("Lead sem origem identificável")
    if not lead.get("evidence"):
        errors.append("Lead sem evidências verificáveis")
    if lead.get("score", -1) < 0 or lead.get("score", 101) > 100:
        errors.append("Score fora do intervalo")
    if lead.get("followers") is not None:
        if mission.get("min_followers") is not None and lead["followers"] < mission["min_followers"]:
            errors.append("Seguidores abaixo do mínimo")
        if mission.get("max_followers") is not None and lead["followers"] > mission["max_followers"]:
            errors.append("Seguidores acima do máximo")
    if lead.get("score", 0) < mission["min_score"]:
        errors.append("Score abaixo do mínimo")
    if not lead.get("message"):
        errors.append("Abordagem não gerada")
    return not errors, errors
