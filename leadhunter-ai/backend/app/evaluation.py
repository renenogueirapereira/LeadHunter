import json
from pathlib import Path


def evaluate_golden_dataset() -> dict:
    path = Path(__file__).parent.parent / "tests" / "golden_dataset.json"
    cases = json.loads(path.read_text(encoding="utf-8"))
    passed = 0
    for case in cases:
        lead = case["lead"]
        mission = case["mission"]
        niche_ok = mission["niche"].lower() in lead["niche"].lower()
        location_ok = mission["location"].lower() in lead["location"].lower()
        followers_ok = lead["followers"] is None or (mission["min_followers"] <= lead["followers"] <= mission["max_followers"])
        predicted = niche_ok and location_ok and followers_ok
        passed += predicted == case["expected"]
    return {"cases":len(cases),"passed":passed,"accuracy":passed / len(cases)}
