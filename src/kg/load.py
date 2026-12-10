"""Load the dependency knowledge graph into Neo4j.

Usage:
    python -m src.kg.load              # MERGE into the database (idempotent)
    python -m src.kg.load --reset      # first delete the knowledge layer, then load
    python -m src.kg.load --dry-run    # only build and print the summary

Connection settings come from NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD
(defaults: bolt://localhost:7687, neo4j, password; see neo4j.compose.yml).

--reset only deletes Technology, Artifact, Option and Dependency nodes. Extracted
project instances (Project, File, OptionValue, DependencyInstance) are kept.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from neo4j import GraphDatabase

from .build import DEFAULT_DEPENDENCIES_FILE, DEFAULT_TECHNOLOGIES_DIR, Graph, build_graph, summary

KIND_LABELS = ["ValueRelationship", "Override", "ControlDependency", "BehavioralDependency"]

CONSTRAINTS = [
    "CREATE CONSTRAINT technology_name IF NOT EXISTS FOR (n:Technology) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT artifact_uid IF NOT EXISTS FOR (n:Artifact) REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT option_uid IF NOT EXISTS FOR (n:Option) REQUIRE n.uid IS UNIQUE",
    "CREATE CONSTRAINT dependency_id IF NOT EXISTS FOR (n:Dependency) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT project_name IF NOT EXISTS FOR (n:Project) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT dependency_instance_uid IF NOT EXISTS FOR (n:DependencyInstance) REQUIRE n.uid IS UNIQUE",
    "CREATE INDEX option_name IF NOT EXISTS FOR (n:Option) ON (n.name)",
]

RESET = "MATCH (n) WHERE n:Technology OR n:Artifact OR n:Option OR n:Dependency DETACH DELETE n"


def _batches(rows: list, size: int = 1000):
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def write_graph(session, graph: Graph) -> None:
    session.run(
        """
        UNWIND $rows AS row
        MERGE (t:Technology {name: row.name})
        SET t.version = row.version, t.description = row.description
        """,
        rows=graph.technologies,
    )
    session.run(
        """
        UNWIND $rows AS row
        MERGE (a:Artifact {uid: row.uid})
        SET a.name = row.name, a.filePatterns = row.filePatterns,
            a.format = row.format, a.formats = row.formats
        WITH a, row
        MATCH (t:Technology {name: row.technology})
        MERGE (a)-[:OF]->(t)
        """,
        rows=graph.artifacts,
    )
    for rows in _batches(list(graph.options.values())):
        session.run(
            """
            UNWIND $rows AS row
            MERGE (o:Option {uid: row.uid})
            SET o.name = row.name, o.technology = row.technology,
                o.defaultValue = row.defaultValue, o.catalog = row.catalog,
                o.concrete = row.concrete, o.wildcard = row.wildcard
            WITH o, row
            MATCH (t:Technology {name: row.technology})
            MATCH (a:Artifact {uid: row.artifact})
            MERGE (o)-[:OF]->(t)
            MERGE (o)-[:APPEARS_IN]->(a)
            """,
            rows=rows,
        )
    for rel, pairs in (("INSTANCE_OF", graph.instance_of),):
        for rows in _batches([{"a": a, "b": b} for a, b in pairs]):
            session.run(
                f"""
                UNWIND $rows AS row
                MATCH (a:Option {{uid: row.a}}), (b:Option {{uid: row.b}})
                MERGE (a)-[:{rel}]->(b)
                """,
                rows=rows,
            )
    for kind in KIND_LABELS:
        session.run(
            f"""
            UNWIND $rows AS row
            MERGE (d:Dependency {{id: row.id}})
            SET d:{kind}, d += row
            """,
            rows=[d for d in graph.dependencies if d["kind"] == kind],
        )
    for side in ("source", "target"):
        session.run(
            f"""
            UNWIND $rows AS row
            MATCH (d:Dependency {{id: row.dependency}}), (o:Option {{uid: row.option}})
            MERGE (d)-[r:{side.upper()}]->(o)
            SET r.role = row.role, r.position = row.position
            """,
            rows=[r for r in graph.involves if r["side"] == side],
        )


def connect():
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ.get("NEO4J_PASSWORD", "password")
    return GraphDatabase.driver(uri, auth=(user, password))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--technologies", type=Path, default=DEFAULT_TECHNOLOGIES_DIR)
    parser.add_argument("--dependencies", type=Path, default=DEFAULT_DEPENDENCIES_FILE)
    parser.add_argument("--reset", action="store_true", help="delete the knowledge layer before loading")
    parser.add_argument("--dry-run", action="store_true", help="build and print the summary only")
    args = parser.parse_args()

    graph = build_graph(args.technologies, args.dependencies)
    print(summary(graph))
    if args.dry_run:
        return

    with connect() as driver, driver.session() as session:
        for statement in CONSTRAINTS:
            session.run(statement)
        if args.reset:
            session.run(RESET)
        write_graph(session, graph)
    print("\nLoaded into Neo4j.")


if __name__ == "__main__":
    main()
