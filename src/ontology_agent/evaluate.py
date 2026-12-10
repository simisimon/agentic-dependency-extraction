"""Score one agent run against the verified dependencies.

Usage:
    python -m src.ontology_agent.evaluate results/<project>/<run id> [--gold data/dependencies/dependencies_ontology.json]

The gold set is type-level (option names with placeholders such as services.<service>.ports),
while the agent reports concrete options of one project. The script therefore
1. lifts every concrete key to the gold option names it matches,
2. counts a gold dependency as applicable when each of its options matches some key in the project,
3. matches reports to gold dependencies by kind, relation/operation and options per side
   (equal, not_equal and behavioral dependencies have no direction: both sides are compared as one set).

Reports that match no gold dependency are not necessarily wrong, because the gold set is not
complete. They go to unmatched.json; label them in labels.json ({"R001": true, ...}) and run the
script again to also get precision with those labels.

Writes eval.json into the run directory and prints it.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from functools import cache
from pathlib import Path

from .ontology import ROOT

GOLD_FILE = ROOT / "data" / "dependencies" / "dependencies_ontology.json"

# CfgNet concept name -> technology name in the gold set.
TECHNOLOGIES = {"spring": "Spring Boot", "docker": "Docker", "docker-compose": "Docker Compose", "maven": "Maven"}

# CfgNet key segments that the gold set names differently (Docker Compose long port syntax).
KEY_ALIASES = [
    (re.compile(r"\.ports\.container$"), ".ports.target"),
    (re.compile(r"\.ports\.host$"), ".ports.published"),
]


@cache
def _pattern(name: str) -> re.Pattern:
    """Gold option name -> regex. <x> is one key segment, * is any text."""
    parts = re.split(r"(<[^>]+>|\*)", name)
    regex = "".join("[^.]+" if p.startswith("<") else ".*" if p == "*" else re.escape(p) for p in parts)
    # A parent path stands for the option group below it.
    return re.compile(rf"{regex}(\..+)?")


def lift(technology: str, key: str, gold_names: dict[str, set[str]]) -> set[str]:
    """Gold option names (as 'Technology::name') that a concrete key matches."""
    tech = TECHNOLOGIES.get(technology, technology)
    for regex, replacement in KEY_ALIASES:
        key = regex.sub(replacement, key)
    return {f"{tech}::{name}" for name in gold_names.get(tech, ()) if _pattern(name).fullmatch(key)}


def undirected(dep: dict) -> bool:
    return dep.get("relation") in ("equal", "not_equal") or dep["kind"].startswith("Behavio")


def gold_sides(dep: dict) -> tuple[frozenset, frozenset]:
    names = {
        side: frozenset(f"{o['technology']}::{o['name']}" for o in dep.get(side) or []) for side in ("source", "target")
    }
    if undirected(dep):
        return names["source"] | names["target"], frozenset()
    return names["source"], names["target"]


def same_type(a: dict, b: dict) -> bool:
    return (
        a["kind"] == b["kind"] and a.get("relation") == b.get("relation") and a.get("operation") == b.get("operation")
    )


def options_match(report_sides: tuple[list[set], list[set]], gold: tuple[frozenset, frozenset]) -> bool:
    """Every reported option lifts into the gold side and every gold option is covered."""
    for lifted, names in zip(report_sides, gold):
        if any(not (l & names) for l in lifted):
            return False
        covered = set().union(*lifted) if lifted else set()
        if not names <= covered:
            return False
    return True


def evaluate(run_dir: Path, gold_file: Path = GOLD_FILE) -> dict:
    gold = json.loads(gold_file.read_text())["dependencies"]
    reports = json.loads((run_dir / "dependencies.json").read_text())["dependencies"]
    coverage = json.loads((run_dir / "coverage.json").read_text())
    summary = json.loads((run_dir / "summary.json").read_text())
    labels_file = run_dir / "labels.json"
    labels = json.loads(labels_file.read_text()) if labels_file.exists() else {}

    gold_names: dict[str, set[str]] = {}
    for dep in gold:
        for o in (dep.get("source") or []) + (dep.get("target") or []):
            gold_names.setdefault(o["technology"], set()).add(o["name"])

    # Which gold option names occur in the project, and which of them the agent saw.
    from .project import Project  # CfgNet import only needed here

    project = Project.from_path(summary["project_root"])
    present, seen = set(), set()
    seen_keys = set(coverage["seen"])
    for path, options in project.options.items():
        for o in options:
            names = lift(o.technology, o.key, gold_names)
            present |= names
            if f"{path}::{o.key}" in seen_keys:
                seen |= names

    applicable = [g for g in gold if all(n in present for side in gold_sides(g) for n in side)]

    def lifted_sides(report: dict) -> tuple[list[set], list[set]]:
        sides = {
            side: [lift(o["technology"], o["name"], gold_names) for o in report[side]] for side in ("source", "target")
        }
        if undirected(report):
            return sides["source"] + sides["target"], []
        return sides["source"], sides["target"]

    matched_gold: dict[str, str] = {}  # gold id -> report id
    report_results = {}
    for r in reports:
        exact = [g["id"] for g in applicable if same_type(r, g) and options_match(lifted_sides(r), gold_sides(g))]
        # Same options but another kind/relation/operation (both sides compared as one set).
        source, target = lifted_sides(r)
        loose = [
            g["id"]
            for g in applicable
            if not same_type(r, g)
            and options_match((source + target, []), (gold_sides(g)[0] | gold_sides(g)[1], frozenset()))
        ]
        report_results[r["id"]] = {"matches": exact, "type_mismatch": loose}
        for gid in exact:
            matched_gold.setdefault(gid, r["id"])

    true_positives = sum(1 for v in report_results.values() if v["matches"])
    unmatched = [r for r in reports if not report_results[r["id"]]["matches"]]
    labelled_true = sum(1 for r in unmatched if labels.get(r["id"]) is True)

    missed = []
    for g in applicable:
        if g["id"] in matched_gold:
            continue
        names = [n for side in gold_sides(g) for n in side]
        typed_wrong = [rid for rid, v in report_results.items() if g["id"] in v["type_mismatch"]]
        if typed_wrong:
            reason = "typing"  # reported with the right options but another kind/relation/operation
        elif all(n in seen for n in names):
            reason = "reasoning"  # all options were shown to the agent, but it did not report the dependency
        else:
            reason = "exploration"  # at least one option was never shown to the agent
        missed.append(
            {"id": g["id"], "kind": g["kind"], "reason": reason, "options": names, "reported_as": typed_wrong}
        )

    def ratio(a: int, b: int) -> float | None:
        return round(a / b, 3) if b else None

    precision = ratio(true_positives, len(reports))
    recall = ratio(len(matched_gold), len(applicable))
    f1 = round(2 * precision * recall / (precision + recall), 3) if precision and recall else 0.0
    by_kind = {
        kind: {
            "applicable": sum(1 for g in applicable if g["kind"] == kind),
            "found": sum(1 for g in applicable if g["kind"] == kind and g["id"] in matched_gold),
        }
        for kind in sorted({g["kind"] for g in gold})
    }
    result = {
        "run": str(run_dir),
        "gold_total": len(gold),
        "gold_applicable": len(applicable),
        "reports": len(reports),
        "true_positives": true_positives,
        "precision_strict": precision,
        "precision_with_labels": ratio(true_positives + labelled_true, len(reports)) if labels else None,
        "unlabelled_unmatched": sum(1 for r in unmatched if r["id"] not in labels),
        "recall": recall,
        "f1_strict": f1,
        "by_kind": by_kind,
        "missed_by_reason": dict(Counter(m["reason"] for m in missed)),
        "missed": missed,
        "matches": {rid: v for rid, v in report_results.items() if v["matches"] or v["type_mismatch"]},
        "tool_calls": summary["tool_calls"],
        "tokens": summary["tokens"],
        "tool_calls_per_true_positive": ratio(summary["tool_calls"], true_positives),
        "valid_report_rate": ratio(
            summary["report_attempts"]["valid"],
            summary["report_attempts"]["valid"]
            + summary["report_attempts"]["invalid"]
            + summary["report_attempts"]["rejected"],
        ),
    }
    (run_dir / "unmatched.json").write_text(json.dumps(unmatched, indent=2))
    (run_dir / "eval.json").write_text(json.dumps(result, indent=2))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--gold", type=Path, default=GOLD_FILE)
    args = parser.parse_args()
    result = evaluate(args.run_dir, args.gold)
    print(json.dumps({k: v for k, v in result.items() if k not in ("missed", "matches")}, indent=2))


if __name__ == "__main__":
    main()
