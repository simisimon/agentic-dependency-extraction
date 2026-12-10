"""Build the knowledge layer of the dependency graph in memory.

Reads the technology catalogs (data/technologies/*.json) and the verified
dependencies (data/dependencies/dependencies_ontology.json) and turns them into
plain node and relationship records that mirror ontology/configuration-dependencies.ttl.
Nothing here talks to Neo4j; see load.py for that.

Dependencies only use concrete options. An option that the catalog does not list
must be a concrete key under a wildcard option, e.g. ENV.JAVA_TOOL_OPTIONS under ENV.*:
    -> Option {concrete: true} -[:INSTANCE_OF]-> wildcard option
Anything else (e.g. a group path such as ENV) is an error.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TECHNOLOGIES_DIR = REPO_ROOT / "data" / "technologies"
DEFAULT_DEPENDENCIES_FILE = REPO_ROOT / "data" / "dependencies" / "dependencies_ontology.json"

# Definitions of the dependency kinds (OWL class descriptions, see README / ontology).
DEFINITIONS = {
    "ValueRelationship": "The values of two or more options must satisfy a relation.",
    "Override": "When set, the value of the source option overrides the value of the target option.",
    "ControlDependency": "The value of the source option decides whether the target option takes effect.",
    "BehavioralDependency": "Two or more options together shape one behavior of the system due to an operation that is performed.",
}

# Role of each side, used as a property on SOURCE / TARGET relationships.
ROLES = {
    "less_than": ("lesser", "greater"),
    "less_or_equal": ("lesser", "greater"),
    "contains": ("part", "whole"),
    "derived_from": ("provider", "consumer"),
    "refers_to": ("provider", "consumer"),
    "Override": ("overriding", "overridden"),
    "ControlDependency": ("controller", "controlled"),
}
UNDIRECTED_RELATIONS = {"equal", "not_equal"}

FORMAT_BY_EXTENSION = {
    ".properties": "properties",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".xml": "xml",
}


def option_uid(technology: str, name: str) -> str:
    return f"{technology}::{name}"


def artifact_format(artifact_name: str) -> str:
    if artifact_name == "Dockerfile":
        return "dockerfile"
    return FORMAT_BY_EXTENSION.get(Path(artifact_name).suffix, "unknown")


@dataclass
class Graph:
    technologies: list[dict] = field(default_factory=list)
    artifacts: list[dict] = field(default_factory=list)
    options: dict[str, dict] = field(default_factory=dict)  # uid -> props
    instance_of: list[tuple[str, str]] = field(default_factory=list)  # (concrete uid, wildcard uid)
    dependencies: list[dict] = field(default_factory=list)
    involves: list[dict] = field(default_factory=list)  # {dependency, option, side, role, position}
    report: dict = field(default_factory=lambda: {"concrete": []})


def _load_technologies(graph: Graph, technologies_dir: Path) -> None:
    for path in sorted(technologies_dir.glob("*.json")):
        data = json.loads(path.read_text())
        tech = data["name"]
        patterns = data["artifact"] if isinstance(data["artifact"], list) else [data["artifact"]]
        # One artifact per technology: the first pattern is the default name,
        # all patterns are kept for matching project files.
        default_name = patterns[0]
        formats = sorted({artifact_format(p) for p in patterns})
        graph.technologies.append(
            {"name": tech, "version": data.get("version") or None, "description": data.get("description")}
        )
        graph.artifacts.append(
            {
                "uid": f"{tech}::{default_name}",
                "name": default_name,
                "technology": tech,
                "filePatterns": patterns,
                "format": artifact_format(default_name),
                "formats": formats,
            }
        )
        for opt in data["options"]:
            uid = option_uid(tech, opt["name"])
            graph.options[uid] = {
                "uid": uid,
                "technology": tech,
                "name": opt["name"],
                "defaultValue": opt.get("defaultValue") or None,
                "artifact": f"{tech}::{default_name}",
                "catalog": True,
                "concrete": False,
                "wildcard": opt["name"].endswith("*"),
            }


def _add_concrete(graph: Graph, tech: str, name: str) -> str:
    uid = option_uid(tech, name)
    artifact = next(a["uid"] for a in graph.artifacts if a["technology"] == tech)
    graph.options[uid] = {
        "uid": uid,
        "technology": tech,
        "name": name,
        "defaultValue": None,
        "artifact": artifact,
        "catalog": False,
        "concrete": True,
        "wildcard": name.endswith("*"),
    }
    return uid


def _wildcard_for(graph: Graph, tech: str, name: str) -> str | None:
    """Longest catalog wildcard option (ending in .*) whose prefix covers name."""
    best = None
    for opt in graph.options.values():
        if opt["technology"] != tech or not opt["catalog"] or not opt["name"].endswith(".*"):
            continue
        prefix = opt["name"][:-1]  # keep the trailing dot
        if name.startswith(prefix) and len(name) > len(prefix):
            if best is None or len(opt["name"]) > len(graph.options[best]["name"]):
                best = opt["uid"]
    return best


def _resolve_option(graph: Graph, tech: str, name: str) -> str:
    uid = option_uid(tech, name)
    if tech not in {t["name"] for t in graph.technologies}:
        raise ValueError(f"Unknown technology {tech!r} for option {name!r}")
    if uid in graph.options:
        return uid
    # Concrete key under a wildcard option, e.g. ENV.JAVA_TOOL_OPTIONS -> ENV.*
    wildcard = _wildcard_for(graph, tech, name)
    if wildcard is None:
        raise ValueError(
            f"Option {tech}: {name!r} is used by a dependency but is neither in the catalog "
            "nor a concrete key under a wildcard option (dependencies must use concrete options)."
        )
    _add_concrete(graph, tech, name)
    graph.instance_of.append((uid, wildcard))
    graph.report["concrete"].append(f"{tech}: {name} -> {graph.options[wildcard]['name']}")
    return uid


def _load_dependencies(graph: Graph, dependencies_file: Path) -> None:
    data = json.loads(dependencies_file.read_text())
    for dep in data["dependencies"]:
        kind = dep["kind"]
        if kind not in DEFINITIONS:
            raise ValueError(f"{dep['id']}: unknown dependency kind {kind!r}")
        relation = dep.get("relation")
        if kind == "ValueRelationship":
            directed = relation not in UNDIRECTED_RELATIONS
            roles = ROLES.get(relation, ("member", "member"))
        elif kind == "BehavioralDependency":
            directed = False
            roles = ("member", "member")
        else:
            directed = True
            roles = ROLES[kind]
        graph.dependencies.append(
            {
                "id": dep["id"],
                "kind": kind,
                "definition": DEFINITIONS[kind],
                "scope": dep["scope"],
                "relation": relation,
                "operation": dep.get("operation"),
                "directed": directed,
                "rationale": dep["rationale"],
                "references": dep.get("references", []),
                "verified": dep.get("verified"),
            }
        )
        for side, role in zip(("source", "target"), roles):
            for position, opt in enumerate(dep[side]):
                graph.involves.append(
                    {
                        "dependency": dep["id"],
                        "option": _resolve_option(graph, opt["technology"], opt["name"]),
                        "side": side,
                        "role": role,
                        "position": position,
                    }
                )


def build_graph(
    technologies_dir: Path = DEFAULT_TECHNOLOGIES_DIR,
    dependencies_file: Path = DEFAULT_DEPENDENCIES_FILE,
) -> Graph:
    graph = Graph()
    _load_technologies(graph, technologies_dir)
    _load_dependencies(graph, dependencies_file)
    return graph


def summary(graph: Graph) -> str:
    opts = graph.options.values()
    lines = [
        f"Technologies: {len(graph.technologies)}",
        f"Artifacts:    {len(graph.artifacts)}",
        f"Options:      {len(graph.options)} "
        f"(catalog {sum(o['catalog'] for o in opts)}, "
        f"concrete {sum(o['concrete'] for o in opts)})",
        f"INSTANCE_OF:  {len(graph.instance_of)}",
        f"Dependencies: {len(graph.dependencies)}",
        f"SOURCE/TARGET:{len(graph.involves)}",
        "",
        "Dependency options not in the catalog:",
        "  concrete keys (INSTANCE_OF wildcard):",
        *[f"    {x}" for x in graph.report["concrete"]],
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    print(summary(build_graph()))
