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
    # Extra dollars above the stated maximum. None means exact maximum — no hidden slack.
    tolerance: float | None = Field(default=None, ge=0)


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
    laundry: Literal['in_unit_required', 'in_unit_preferred', 'shared_acceptable', 'no_preference', 'unspecified']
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


class ScanInventoryInput(Model):
    criteria: SearchCriteria
    # Batch size for progressive full-shortlist scans (UI loops until done).
    property_limit: int = Field(default=8, ge=1, le=40)
    property_offset: int = Field(default=0, ge=0, le=5000)


class ScanJobInput(Model):
    criteria: SearchCriteria
    # None = full shortlist. Cap keeps accidental huge runs bounded.
    property_limit: int | None = Field(default=None, ge=1, le=5000)


class GeocodeInput(Model):
    addresses: list[str] = Field(default_factory=list, max_length=40)


class ExportXlsxInput(Model):
    model_config = ConfigDict(extra='allow', allow_inf_nan=False)
    matches: list[dict[str, Any]] = Field(default_factory=list)
