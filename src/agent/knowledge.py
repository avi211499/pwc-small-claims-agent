"""Loads the knowledge layer: field catalog, playbooks, legal sources, procedure config.

Three kinds of knowledge are kept apart on purpose:
- procedure rules (ceiling, fee, limitation)  -> procedure_config.yaml, enforced in code
- substantive law (what may be cited)         -> legal_sources.yaml, a closed allowlist
- what to ask per claim type                  -> fields_common.yaml + playbooks/*.yaml
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

KNOWLEDGE_DIR = Path(__file__).resolve().parents[2] / "knowledge"

Priority = Literal["critical", "important", "optional"]
PRIORITY_RANK: dict[str, int] = {"critical": 0, "important": 1, "optional": 2}

CLAIM_TYPES = ["defective_product", "service_provider", "rental_deposit", "flight", "car_damage", "other"]


class FieldSpec(BaseModel):
    key: str
    label_he: str
    group: str
    priority: Priority
    hint_he: str
    why_he: str | None = None
    where_to_find_he: str | None = None
    kind: Literal["value", "list"] = "value"
    allowed_values: list[str] | None = None
    ask: bool = True          # False = passive: stored if the user mentions it, never asked

    @property
    def max_asks(self) -> int:
        # optional fields are asked once; others get one follow-up
        return 1 if self.priority == "optional" else 2


class LegalSource(BaseModel):
    id: str
    cite_he: str
    summary_he: str
    use_when: str
    url: str | None = None
    verified: bool = False
    verified_by: str | None = None


class ProcedureConfig(BaseModel):
    small_claims_ceiling_ils: int
    ceiling_effective_date: str
    fee_percent: float
    fee_min_ils: int
    max_claims_per_year_same_court: int
    limitation_years: int
    flight_limitation_years: int = 4
    online_attachments_max_mb: int
    service_days_before_hearing: int
    defense_days: int
    allow_unverified_legal_sources: bool = False


class Playbook(BaseModel):
    id: str
    title_he: str
    summary_line_hint_he: str
    fields: list[FieldSpec]          # common + extra, with overrides applied
    legal_source_ids: list[str]
    damage_hints_he: list[str]
    group_titles_he: dict[str, str] = {}

    def field(self, key: str) -> FieldSpec | None:
        return next((f for f in self.fields if f.key == key), None)


def _load_yaml(path: Path):
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@lru_cache
def procedure_config() -> ProcedureConfig:
    return ProcedureConfig(**_load_yaml(KNOWLEDGE_DIR / "procedure_config.yaml"))


@lru_cache
def legal_sources() -> dict[str, LegalSource]:
    items = _load_yaml(KNOWLEDGE_DIR / "legal_sources.yaml")
    return {item["id"]: LegalSource(**item) for item in items}


@lru_cache
def _common() -> dict:
    return _load_yaml(KNOWLEDGE_DIR / "fields_common.yaml")


def group_order() -> list[str]:
    return list(_common()["group_order"])


def group_title(group: str, pb: "Playbook | None" = None) -> str:
    if pb and group in pb.group_titles_he:
        return pb.group_titles_he[group]
    return _common()["group_titles_he"].get(group, group)


@lru_cache
def playbook(claim_type: str | None) -> Playbook:
    """Return the playbook for a claim type. Unknown / None -> 'other'."""
    pid = claim_type if claim_type in CLAIM_TYPES else "other"
    raw = _load_yaml(KNOWLEDGE_DIR / "playbooks" / f"{pid}.yaml")
    overrides: dict = raw.get("overrides") or {}

    fields: list[FieldSpec] = []
    for item in _common()["fields"]:
        merged = {**item, **overrides.get(item["key"], {})}
        fields.append(FieldSpec(**merged))
    for item in raw.get("extra_fields") or []:
        fields.append(FieldSpec(**item))

    return Playbook(
        id=raw["id"],
        title_he=raw["title_he"],
        summary_line_hint_he=raw["summary_line_hint_he"],
        fields=fields,
        legal_source_ids=raw.get("legal_sources") or [],
        damage_hints_he=raw.get("damage_hints_he") or [],
        group_titles_he=raw.get("group_titles_he") or {},
    )


def all_field_keys() -> set[str]:
    keys: set[str] = set()
    for ct in CLAIM_TYPES:
        keys.update(f.key for f in playbook(ct).fields)
    return keys
