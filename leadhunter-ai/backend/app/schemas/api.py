from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator
import math


class GeographicSelection(BaseModel):
    id: str = Field(min_length=3, max_length=120)
    kind: Literal["country"]
    name: str = Field(min_length=1, max_length=240)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    geometry: dict

    @field_validator("geometry")
    @classmethod
    def valid_geojson_geometry(cls, value: dict) -> dict:
        kind = value.get("type")
        if kind not in {"Polygon", "MultiPolygon"}:
            raise ValueError("A geometria deve ser Polygon ou MultiPolygon")
        coordinates = value.get("coordinates")
        count = 0
        rings = []

        def walk(item):
            nonlocal count
            if isinstance(item, (list, tuple)) and len(item) >= 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in item[:2]):
                lon, lat = item[:2]
                if not -180 <= lon <= 180 or not -90 <= lat <= 90:
                    raise ValueError("Coordenada fora dos limites geográficos")
                count += 1
                return
            if isinstance(item, (list, tuple)):
                if len(item) >= 4 and all(
                    isinstance(point, (list, tuple))
                    and len(point) >= 2
                    and all(isinstance(v, (int, float)) for v in point[:2])
                    for point in item
                ):
                    rings.append(item)
                for child in item:
                    walk(child)
                return
            raise ValueError("Coordenadas GeoJSON inválidas")

        walk(coordinates)
        if count < 4 or count > 10000:
            raise ValueError("A geometria precisa conter entre 4 e 10.000 pontos")
        def ring_area(ring) -> float:
            return abs(sum(
                ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
                for i in range(len(ring) - 1)
            )) / 2

        if not rings or any(
            tuple(ring[0][:2]) != tuple(ring[-1][:2]) or ring_area(ring) <= 1e-10
            for ring in rings
        ):
            raise ValueError("Cada anel GeoJSON precisa ter área, ao menos 4 pontos e ser fechado")
        return value


class MissionCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    niche: str = Field(min_length=2, max_length=200)
    location: str = Field(min_length=2, max_length=200)
    country: str = Field(default="Brasil", max_length=100)
    min_followers: int | None = Field(default=None, ge=0)
    max_followers: int | None = Field(default=None, ge=0)
    language: str = "Português"
    cultural_criteria: str = ""
    business_type: str = ""
    sources: list[str] = Field(default_factory=lambda: ["google"], min_length=1, max_length=2)
    max_results: int = Field(default=20, ge=1, le=100)
    min_score: int = Field(default=70, ge=0, le=100)
    geographic_selections: list[GeographicSelection] = Field(default_factory=list, max_length=50)

    @field_validator("sources")
    @classmethod
    def supported_sources(cls, value: list[str]) -> list[str]:
        supported = {"google", "google_maps"}
        if any(source not in supported for source in value):
            raise ValueError("Fonte de prospecção não suportada")
        if len(set(value)) != len(value):
            raise ValueError("As fontes não podem se repetir")
        return value


class LeadPatch(BaseModel):
    name: str | None = None
    company: str | None = None
    niche: str | None = None
    location: str | None = None
    email: str | None = None
    phone: str | None = None
    score: int | None = Field(default=None, ge=0, le=100)
    qualified: bool | None = None


class LeadOut(BaseModel):
    id: int
    name: str
    username: str | None = None
    company: str | None = None
    niche: str | None = None
    location: str | None = None
    country: str | None = None
    language: str | None = None
    followers: int | None = None
    score: int
    qualified: bool
    qualification_status: str = "pending"
    source: str
    source_url: str | None = None
    profile_url: str | None = None
    photo_url: str | None = None
    bio: str | None = None
    email: str | None = None
    phone: str | None = None
    website: str | None = None
    reason: str | None = None
    evidence: list[Any] = []
    missing_information: list[Any] = []
    message: str | None = None
    approach_reason: str | None = None
    opportunity: str | None = None
    next_step: str | None = None
    demo: bool
    discovered_at: datetime

    model_config = {"from_attributes": True}
