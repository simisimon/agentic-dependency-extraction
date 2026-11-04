import json

import pytest

from cfgdep.taxonomy import load_taxonomy
from conftest import GROUND_TRUTH, REPO

TAXONOMY = REPO / "data" / "ontology.md"
POOL = REPO / "pool" / "examples.json"


def test_taxonomy_forms_match_ttl_and_data():
    taxonomy = load_taxonomy(TAXONOMY)
    ids = [f.id for f in taxonomy.forms]
    assert ids == [
        "ValueDependency",
        "ControlDependency",
        "OverwriteDependency",
        "DefaultValueDependency",
        "BehavioralDependency",
    ]
    assert [s.id for s in taxonomy.spans] == [
        "CrossTechnologyDependency",
        "IntraTechnologyDependency",
    ]
    ttl = (REPO / "data" / "ontology.ttl").read_text()
    assert all(f":{i} a owl:Class" in ttl for i in ids)
    used = {e["dependency_form"] for e in json.loads(POOL.read_text())}
    used |= {d["dependency_form"] for d in json.loads(GROUND_TRUTH.read_text())}
    assert used <= set(ids)
    assert "Configuration type" in taxonomy.concepts


def test_taxonomy_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_taxonomy(tmp_path / "ontology.md")


def test_taxonomy_unparseable(tmp_path):
    (tmp_path / "ontology.md").write_text("# nothing\n")
    with pytest.raises(ValueError):
        load_taxonomy(tmp_path / "ontology.md")
