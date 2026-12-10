"""Query tools an LLM agent uses to traverse the dependency knowledge graph.

Each tool is a plain function returning JSON-serialisable data, so it can be
exposed as a tool (function calling / MCP) without changes. TOOL_SPECS holds
the matching tool descriptions and input schemas.

Typical traversal for one project:
  1. detect_technologies(files)            -> which technologies / artifacts are present
  2. candidate_dependencies(technologies)  -> dependencies whose options all belong to them
  3. dependency_details(id)                -> options, roles, artifacts, defaults, rationale
     (option_details / search_options when the agent needs to look around an option)
  4. record_dependency_instance(...)       -> store a concrete instance with evidence
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
from pathlib import PurePosixPath

from .load import connect


class DependencyGraphTools:
    def __init__(self, driver=None):
        self.driver = driver or connect()

    def close(self) -> None:
        self.driver.close()

    def _read(self, query: str, **params) -> list[dict]:
        with self.driver.session() as session:
            return [record.data() for record in session.run(query, **params)]

    # 1 ------------------------------------------------------------------
    def detect_technologies(self, files: list[str]) -> list[dict]:
        """Match project file paths against the artifact file patterns."""
        artifacts = self._read(
            "MATCH (a:Artifact)-[:OF]->(t:Technology) "
            "RETURN t.name AS technology, a.name AS artifact, a.filePatterns AS filePatterns"
        )
        result = []
        for art in artifacts:
            matched = [
                f for f in files
                if any(fnmatch.fnmatch(PurePosixPath(f).name, p) for p in art["filePatterns"])
            ]
            if matched:
                result.append({"technology": art["technology"], "artifact": art["artifact"], "files": sorted(matched)})
        return result

    # 2 ------------------------------------------------------------------
    def candidate_dependencies(self, technologies: list[str], scope: str | None = None) -> list[dict]:
        """Dependencies whose options all belong to the given technologies."""
        return self._read(
            """
            MATCH (d:Dependency)-[:SOURCE|TARGET]->(o:Option)
            WITH d, collect(DISTINCT o.technology) AS techs, collect(DISTINCT o.name) AS options
            WHERE all(t IN techs WHERE t IN $technologies)
              AND ($scope IS NULL OR d.scope = $scope)
            RETURN d.id AS id, d.kind AS kind, d.relation AS relation, d.operation AS operation,
                   d.scope AS scope, techs AS technologies, options
            ORDER BY d.id
            """,
            technologies=technologies,
            scope=scope,
        )

    # 3 ------------------------------------------------------------------
    def dependency_details(self, dependency_id: str) -> dict | None:
        """Everything needed to look for instances of one dependency."""
        rows = self._read(
            """
            MATCH (d:Dependency {id: $id})
            OPTIONAL MATCH (d)-[r:SOURCE|TARGET]->(o:Option)-[:APPEARS_IN]->(a:Artifact)
            OPTIONAL MATCH (o)-[:INSTANCE_OF]->(w:Option)
            WITH d, r, o, a, w
            ORDER BY type(r) DESC, r.position
            RETURN d {.*} AS dependency,
                   collect({side: toLower(type(r)), role: r.role, technology: o.technology, name: o.name,
                            defaultValue: o.defaultValue, artifact: a.name, filePatterns: a.filePatterns,
                            concrete: o.concrete, instanceOf: w.name}) AS options
            """,
            id=dependency_id,
        )
        if not rows:
            return None
        return {**rows[0]["dependency"], "options": rows[0]["options"]}

    def option_details(self, technology: str, name: str) -> dict | None:
        """An option with its wildcard (for concrete keys), its concrete keys (for wildcards) and the dependencies it takes part in."""
        rows = self._read(
            """
            MATCH (o:Option {technology: $technology, name: $name})-[:APPEARS_IN]->(a:Artifact)
            OPTIONAL MATCH (o)-[:INSTANCE_OF]->(w:Option)
            OPTIONAL MATCH (c:Option)-[:INSTANCE_OF]->(o)
            OPTIONAL MATCH (d:Dependency)-[r:SOURCE|TARGET]->(o)
            RETURN o {.*} AS option, a.name AS artifact, w.name AS instanceOf,
                   collect(DISTINCT c.name) AS concreteKeys,
                   collect(DISTINCT {id: d.id, kind: d.kind, side: toLower(type(r)), role: r.role}) AS dependencies
            """,
            technology=technology,
            name=name,
        )
        if not rows:
            return None
        row = rows[0]
        row["dependencies"] = [d for d in row["dependencies"] if d["id"] is not None]
        return row

    def search_options(self, technology: str, text: str, limit: int = 25) -> list[dict]:
        """Catalog options of a technology whose name contains text (case-insensitive)."""
        return self._read(
            """
            MATCH (o:Option {technology: $technology})
            WHERE toLower(o.name) CONTAINS toLower($text)
            OPTIONAL MATCH (d:Dependency)-[:SOURCE|TARGET]->(o)
            RETURN o.name AS name, o.defaultValue AS defaultValue,
                   count(d) AS dependencies
            ORDER BY dependencies DESC, size(o.name)
            LIMIT $limit
            """,
            technology=technology,
            text=text,
            limit=limit,
        )

    # 4 ------------------------------------------------------------------
    def record_dependency_instance(
        self, project: str, dependency_id: str, values: list[dict], holds: bool, explanation: str = ""
    ) -> dict:
        """Store a concrete instance of a dependency found in a project.

        values: one entry per involved option, e.g.
            {"technology": "Spring Boot", "option": "server.port", "key": "server.port",
             "value": "8081", "file": "src/main/resources/application.yml", "line": 3}
        `key` is the concrete key in the file (placeholders and * resolved);
        `value` may be null if the option is not set and the default applies.
        holds: whether the dependency is satisfied in the project (False = misconfiguration).
        """
        canonical = json.dumps(sorted(values, key=lambda v: json.dumps(v, sort_keys=True)), sort_keys=True)
        uid = f"{project}::{dependency_id}::{hashlib.sha1(canonical.encode()).hexdigest()[:12]}"
        with self.driver.session() as session:
            session.run(
                """
                MATCH (d:Dependency {id: $dependency_id})
                MERGE (p:Project {name: $project})
                MERGE (i:DependencyInstance {uid: $uid})
                SET i.holds = $holds, i.explanation = $explanation
                MERGE (i)-[:INSTANCE_OF]->(d)
                MERGE (i)-[:IN_PROJECT]->(p)
                WITH i, p
                UNWIND $values AS v
                MATCH (o:Option {technology: v.technology, name: v.option})
                MERGE (f:File {project: $project, path: coalesce(v.file, '<default>')})
                MERGE (f)-[:IN_PROJECT]->(p)
                MERGE (ov:OptionValue {project: $project, file: coalesce(v.file, '<default>'), key: v.key})
                SET ov.value = v.value, ov.line = v.line
                MERGE (ov)-[:INSTANCE_OF]->(o)
                MERGE (ov)-[:IN_FILE]->(f)
                MERGE (i)-[:INVOLVES]->(ov)
                """,
                project=project,
                dependency_id=dependency_id,
                uid=uid,
                holds=holds,
                explanation=explanation,
                values=values,
            )
        return {"uid": uid, "stored": True}


def _schema(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required}


TOOL_SPECS = [
    {
        "name": "detect_technologies",
        "description": "Given the file paths of a project, return the technologies and artifacts present and which files belong to each.",
        "input_schema": _schema({"files": {"type": "array", "items": {"type": "string"}}}, ["files"]),
    },
    {
        "name": "candidate_dependencies",
        "description": "List known dependencies whose options all belong to the given technologies. Optionally filter by scope (intra-technology or cross-technology).",
        "input_schema": _schema(
            {
                "technologies": {"type": "array", "items": {"type": "string"}},
                "scope": {"type": "string", "enum": ["intra-technology", "cross-technology"]},
            },
            ["technologies"],
        ),
    },
    {
        "name": "dependency_details",
        "description": "Full description of one dependency: kind, relation or operation, rationale, and each involved option with its side, role, artifact, file patterns, default value and, for concrete keys, the wildcard option.",
        "input_schema": _schema({"dependency_id": {"type": "string"}}, ["dependency_id"]),
    },
    {
        "name": "option_details",
        "description": "One option of a technology with its wildcard (for concrete keys), its concrete keys (for wildcard options) and the dependencies it takes part in.",
        "input_schema": _schema({"technology": {"type": "string"}, "name": {"type": "string"}}, ["technology", "name"]),
    },
    {
        "name": "search_options",
        "description": "Find options of a technology whose name contains a text.",
        "input_schema": _schema(
            {"technology": {"type": "string"}, "text": {"type": "string"}, "limit": {"type": "integer"}},
            ["technology", "text"],
        ),
    },
    {
        "name": "record_dependency_instance",
        "description": "Store a concrete instance of a dependency found in the project, with the concrete key, value, file and line of each involved option, and whether the dependency holds.",
        "input_schema": _schema(
            {
                "project": {"type": "string"},
                "dependency_id": {"type": "string"},
                "values": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "technology": {"type": "string"},
                            "option": {"type": "string", "description": "Option name as in the graph, e.g. services.<service>.ports.target"},
                            "key": {"type": "string", "description": "Concrete key in the file, e.g. services.app.ports.target"},
                            "value": {"type": ["string", "null"]},
                            "file": {"type": ["string", "null"]},
                            "line": {"type": ["integer", "null"]},
                        },
                        "required": ["technology", "option", "key", "value"],
                    },
                },
                "holds": {"type": "boolean"},
                "explanation": {"type": "string"},
            },
            ["project", "dependency_id", "values", "holds"],
        ),
    },
]


def call_tool(tools: DependencyGraphTools, name: str, arguments: dict):
    """Dispatch a tool call from the agent loop."""
    if name not in {spec["name"] for spec in TOOL_SPECS}:
        raise ValueError(f"Unknown tool {name!r}")
    return getattr(tools, name)(**arguments)
