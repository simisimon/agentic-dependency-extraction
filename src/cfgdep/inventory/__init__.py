"""Deterministic inventory: artifacts, options, references, variable resolution."""

from pathlib import Path

from cfgdep import cfgnet_adapter
from cfgdep.inventory import references, variables
from cfgdep.models import Inventory


def build_inventory(root: Path) -> Inventory:
    root = root.resolve()
    artifacts, options = cfgnet_adapter.scan(root)
    options = variables.resolve(root, artifacts, options)
    refs = references.extract(artifacts, options)
    return Inventory(
        root=str(root),
        artifacts=artifacts,
        options=options,
        references=refs,
    )
