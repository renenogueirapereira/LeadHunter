from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field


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
    sources: list[str] = Field(default_factory=lambda: ["google"])
    max_results: int = Field(default=20, ge=1, le=100)
    min_score: int = Field(default=70, ge=0, le=100)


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
