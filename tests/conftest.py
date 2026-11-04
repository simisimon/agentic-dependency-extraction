from pathlib import Path

import pytest

from cfgdep.inventory import build_inventory

REPO = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "cfgdep-mini"
GROUND_TRUTH = REPO / "data" / "cfgdep-mini.ground-truth.json"


@pytest.fixture(scope="session")
def mini():
    return build_inventory(FIXTURE)


def option(inventory, artifact, key):
    matches = [o for o in inventory.options if o.artifact == artifact and o.key_path == key]
    assert len(matches) == 1, (artifact, key, matches)
    return matches[0]


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root
