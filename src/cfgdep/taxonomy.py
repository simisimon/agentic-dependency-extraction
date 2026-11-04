"""Schema and loader for the dependency taxonomy in data/ontology.md."""

import re
from pathlib import Path

from pydantic import BaseModel

SPAN_SECTION = "Classification by technology span"
FORM_SECTION = "Classification by form"
BULLET = re.compile(r"^- \*\*(?P<name>.+?)\*\*: (?P<definition>.+)$")


class TaxonomyEntry(BaseModel):
    id: str  # matches the ontology.ttl class name, e.g. "ValueDependency"
    name: str
    definition: str
    # Not yet present in ontology.md; stay empty until the file provides them.
    positive_examples: list[str] = []
    negative_examples: list[str] = []
    typical_technology_pairs: list[tuple[str, str]] = []


class Taxonomy(BaseModel):
    version: str
    concepts: dict[str, str]  # concept name -> definition
    spans: list[TaxonomyEntry]
    forms: list[TaxonomyEntry]  # the dependency types agents classify into


def load_taxonomy(path: Path) -> Taxonomy:
    version, section = "", None
    concepts: dict[str, str] = {}
    entries: dict[str, list[TaxonomyEntry]] = {SPAN_SECTION: [], FORM_SECTION: []}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("Version "):
            version = line.removeprefix("Version ").strip()
        elif line.startswith("### "):
            section = line.removeprefix("### ").strip()
        elif section in entries and (match := BULLET.match(line)):
            name = match["name"].strip()
            entries[section].append(
                TaxonomyEntry(id=_id(name), name=name, definition=match["definition"].strip())
            )
        elif section and section not in entries and line and not line.startswith("#"):
            concepts[section] = f"{concepts[section]} {line}" if section in concepts else line
    if not version or not entries[FORM_SECTION]:
        raise ValueError(f"{path}: no version or no '{FORM_SECTION}' entries found")
    return Taxonomy(
        version=version, concepts=concepts, spans=entries[SPAN_SECTION], forms=entries[FORM_SECTION]
    )


def _id(name: str) -> str:
    """'Default-value dependency' -> 'DefaultValueDependency' (ontology.ttl naming)."""
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[\s-]+", name))
