"""Search criteria are separate from researched, verified apartment facts."""
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Priority = Literal['required', 'preferred', 'optional', 'avoid', 'context', 'unclear']


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class InterpretInput(Model):
    blurb: str = Field(min_length=10, max_length=10000)


class Evidence(Model):
    text: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class Value(Model):
    value: str | float | None = None
    evidence: Evidence | None = None
    confidence: float = Field(default=0, ge=0, le=1)
    needs_review: bool = True


class Budget(Model):
    currency: str = 'USD'
    target: Value = Field(default_factory=Value)
    maximum: Value = Field(default_factory=Value)
    flexibility: Literal['fixed', 'flexible', 'unspecified'] = 'unspecified'
    flexibility_needs_review: bool = True
    basis: Literal['base', 'total_monthly', 'unspecified'] = 'unspecified'
    basis_needs_review: bool = True


class MoveIn(Model):
    date: str | None = None
    relation: Literal['by', 'on', 'from', 'flexible', 'unspecified'] = 'unspecified'
    evidence: Evidence | None = None
    confidence: float = Field(default=0, ge=0, le=1)
    needs_review: bool = True
    year_inferred: bool = False


class UnitOption(Model):
    bedrooms: int = Field(ge=0, le=20)
    bathrooms: float | None = Field(default=None, ge=0, le=20)
    evidence: Evidence
    confidence: float = Field(ge=0, le=1)
    needs_review: bool


class Location(Model):
    name: str
    role: Literal['desired', 'avoid', 'context', 'unclear']
    evidence: Evidence
    confidence: float = Field(ge=0, le=1)
    needs_review: bool


class Requirement(Model):
    id: str
    description: str
    topic: str
    priority: Priority
    importance: float = Field(ge=0, le=3)
    weight: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    evidence: Evidence
    needs_review: bool


class Feature(Model):
    id: str
    description: str
    priority: Priority
    confidence: float = Field(ge=0, le=1)
    importance: float = Field(ge=0, le=3)
    evidence: Evidence | None = None
    needs_review: bool


class SearchCriteria(Model):
    schema_version: Literal['0.1.0'] = '0.1.0'
    kind: Literal['search_criteria'] = 'search_criteria'
    generated_at: str
    reference_date: date
    timezone: str = 'America/Chicago'
    original_blurb: str
    provider: str
    model: str
    budget: Budget
    move_in: MoveIn
    unit_options: list[UnitOption]
    locations: list[Location]
    requirements: list[Requirement]
    features: list[Feature]
    laundry: Literal['in_unit_required', 'shared_acceptable', 'no_preference', 'unspecified']
    laundry_needs_review: bool
    scoring_policy: dict[str, Any]
    review_notes: list[str]
    usage: dict[str, int]
    judgments: dict[str, Any]


class Assessment(Model):
    requirement_id: str
    status: Literal['matched', 'unmet', 'unknown', 'conflicting']
    source_ids: list[str] = Field(default_factory=list)


class ScoreInput(Model):
    criteria: SearchCriteria
    assessments: list[Assessment]


class SearchRequest(Model):
    criteria: SearchCriteria
    mode: Literal['CLIENT_READY', 'INTERNAL_REVIEW'] = 'INTERNAL_REVIEW'
    limit: int | None = Field(default=None, ge=1, le=2000)
    offset: int = Field(default=0, ge=0)
