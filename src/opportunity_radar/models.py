from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Company:
    name: str
    source: str
    source_id: str = ""
    website: str = ""
    category: str = ""
    address: str = ""
    latitude: float | None = None
    longitude: float | None = None
    distance_km: float | None = None
    country: str = ""
    careers_url: str = ""
    ats: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)


@dataclass
class Opportunity:
    title: str
    opportunity_type: str
    source: str
    canonical_url: str
    description: str = ""
    company: str = ""
    location: str = ""
    country: str = ""
    posted_at: str = ""
    deadline: str = ""
    work_type: str = ""
    seniority: str = ""
    remote_eligibility: str = ""
    language: str = ""
    rate: str = ""
    application_cost: str = ""
    source_evidence_url: str = ""
    status: str = "open"
    score: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)
