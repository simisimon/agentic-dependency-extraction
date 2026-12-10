"""The ontology as prompt text, and SHACL validation of the agent's reports."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from pyshacl import validate
from rdflib import RDF, RDFS, SH, Graph, Literal, Namespace, URIRef

ROOT = Path(__file__).resolve().parents[2]
ONTOLOGY_FILE = ROOT / "ontology" / "configuration-dependencies.ttl"
SHAPES_FILE = ROOT / "ontology" / "shapes.ttl"

CDO = Namespace("https://example.org/cdo#")
RUN = Namespace("https://example.org/cdo/run/")


def _label(g: Graph, node) -> str:
    return str(g.value(node, RDFS.label) or str(node).split("#")[-1])


def _comment(g: Graph, node) -> str:
    return str(g.value(node, RDFS.comment) or "")


class Ontology:
    def __init__(self, ontology_file: Path = ONTOLOGY_FILE, shapes_file: Path = SHAPES_FILE):
        self.graph = Graph().parse(ontology_file)
        self.shapes = Graph().parse(shapes_file)
        g = self.graph
        self.kinds = sorted(str(c).split("#")[-1] for c in g.subjects(RDFS.subClassOf, CDO.Dependency))
        self.relations = sorted(str(i).split("#")[-1] for i in g.subjects(RDF.type, CDO.Relation))
        self.operations = sorted(str(i).split("#")[-1] for i in g.subjects(RDF.type, CDO.Operation))

    # -- prompt -------------------------------------------------------------------
    def describe(self) -> str:
        """Render classes, relations, operations and source/target rules from the TTL."""
        g = self.graph
        out = ["Dependency kinds (every dependency is exactly one of them):"]
        for kind in self.kinds:
            out.append(f"- {kind}: {_comment(g, CDO[kind])}")
        out.append("\nRelations (only for ValueRelationship, field `relation`):")
        for name in self.relations:
            out.append(f"- {name}: {_comment(g, CDO[name])}")
        out.append("\nOperations (only for the behavioral kind, field `operation`):")
        for name in self.operations:
            out.append(f"- {name}: {_comment(g, CDO[name])}")
        out.append("\nSource and target:")
        for prop in ("source", "target"):
            out.append(f"- {prop}: {_comment(g, CDO[prop])}")
        out.append("\nScope:")
        for name in ("intra-technology", "cross-technology"):
            out.append(f"- {name}: {_comment(g, CDO[name])}")
        return "\n".join(out)

    # -- validation ---------------------------------------------------------------
    def validate(self, report: dict, options: dict[str, list]) -> list[str]:
        """Validate one report against shapes.ttl.

        options: {"source": [OptionValue, ...], "target": [...]} as resolved from the network.
        Returns the SHACL violation messages (empty list = valid).
        """
        data = Graph()
        dep = RUN["dependency"]
        kind = report["kind"]
        data.add((dep, RDF.type, CDO[kind]))
        data.add((dep, CDO.rationale, Literal(report.get("rationale") or "")))
        data.add((dep, CDO.scope, CDO[report["scope"]]))
        if report.get("relation"):
            data.add((dep, CDO.relation, CDO[report["relation"]]))
        if report.get("operation"):
            data.add((dep, CDO.operation, CDO[report["operation"]]))

        for side in ("source", "target"):
            for o in options[side]:
                tech = RUN["tech/" + quote(o.technology)]
                artifact = RUN["artifact/" + quote(o.path, safe="")]
                option = RUN["option/" + quote(f"{o.path}::{o.key}::{o.line}", safe="")]
                data.add((tech, RDF.type, CDO.Technology))
                data.add((tech, CDO["name"], Literal(o.technology)))
                data.add((artifact, RDF.type, CDO.Artifact))
                data.add((artifact, CDO["name"], Literal(Path(o.path).name)))
                data.add((artifact, CDO["format"], Literal(Path(o.path).suffix.lstrip(".") or Path(o.path).name)))
                data.add((artifact, CDO.filePattern, Literal(o.path)))
                data.add((artifact, CDO.technology, tech))
                data.add((option, RDF.type, CDO.Option))
                data.add((option, CDO["name"], Literal(o.key)))
                data.add((option, CDO.technology, tech))
                data.add((option, CDO.artifacts, artifact))
                data.add((dep, CDO[side], option))

        conforms, results, _ = validate(
            data, shacl_graph=self.shapes, ont_graph=self.graph, inference="rdfs", advanced=True
        )
        if conforms:
            return []
        messages = []
        for result in results.subjects(RDF.type, SH.ValidationResult):
            message = results.value(result, SH.resultMessage)
            path = results.value(result, SH.resultPath)
            text = str(message) if message else "Constraint violated"
            if path is not None and isinstance(path, URIRef):
                text += f" (property: {str(path).split('#')[-1]})"
            messages.append(text)
        return sorted(set(messages))
