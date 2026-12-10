"""Ontology-only agent: explores a project's CfgNet network with tools and reports dependencies.

Usage:
    python -m src.ontology_agent.agent /path/to/project [--model M] [--max-calls 150] [--max-tokens 1500000]

The project must be a git repository (CfgNet reads the tracked files). Results go to
results/<project>/<run id>/: log.jsonl, dependencies.json, coverage.json, summary.json.

LLM settings come from .env: BASE_URL, BASE_MODEL and API_KEY (falls back to SWS_API_KEY,
then OPENAI_API_KEY). Any OpenAI-compatible endpoint with tool calling works.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from .ontology import ROOT, Ontology
from .project import OptionValue, Project
from .prompt import USER_PROMPT, system_prompt


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


def tool_specs(ontology: Ontology, with_search: bool) -> list[dict]:
    option_ref = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File path as list_artifacts returns it."},
            "key": {"type": "string", "description": "Concrete option key as get_options returns it."},
            "line": {"type": "string", "description": "Only if the key appears more than once in the file."},
        },
        "required": ["path", "key"],
    }
    specs = [
        _fn(
            "list_technologies",
            "List the technologies in the project with their number of artifacts and options.",
            {},
            [],
        ),
        _fn(
            "list_artifacts",
            "List the configuration files of one technology with their number of options.",
            {"technology": {"type": "string"}},
            ["technology"],
        ),
        _fn(
            "get_options",
            "Options of one file with their values and lines, in file order and paged. "
            "prefix restricts the result to keys that start with it.",
            {
                "path": {"type": "string"},
                "prefix": {"type": "string"},
                "offset": {"type": "integer", "default": 0},
                "limit": {"type": "integer", "default": 100, "maximum": 200},
            },
            ["path"],
        ),
        _fn(
            "read_file",
            "Raw text of a project file with line numbers, at most 400 lines per call. "
            "Use it for what the parsed options do not show, e.g. variable substitution or comments.",
            {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}},
            ["path"],
        ),
        _fn(
            "report_dependency",
            "Report one dependency. It is validated against the ontology right away; "
            "fix and resend it if violations come back.",
            {
                "kind": {"type": "string", "enum": ontology.kinds},
                "relation": {
                    "type": "string",
                    "enum": ontology.relations,
                    "description": "Only for ValueRelationship.",
                },
                "operation": {
                    "type": "string",
                    "enum": ontology.operations,
                    "description": "Only for the behavioral kind.",
                },
                "source": {"type": "array", "items": option_ref},
                "target": {"type": "array", "items": option_ref},
                "rationale": {
                    "type": "string",
                    "description": "Why the dependency exists and what breaks if it is violated.",
                },
                "evidence": {"type": "string", "description": "The values you saw that show the dependency."},
            },
            ["kind", "source", "rationale", "evidence"],
        ),
        _fn(
            "withdraw_dependency",
            "Remove a dependency you reported earlier.",
            {"id": {"type": "string"}, "reason": {"type": "string"}},
            ["id", "reason"],
        ),
        _fn("finish", "End the analysis.", {"summary": {"type": "string"}}, ["summary"]),
    ]
    if with_search:
        specs.insert(
            4,
            _fn(
                "search",
                "Literal, case-insensitive text search over the keys and values of all options (at most 50 hits).",
                {"text": {"type": "string"}, "technology": {"type": "string"}},
                ["text"],
            ),
        )
    return specs


class Run:
    def __init__(self, project: Project, ontology: Ontology, out_dir: Path, max_calls: int, max_tokens: int):
        self.project = project
        self.ontology = ontology
        self.out_dir = out_dir
        self.max_calls = max_calls
        self.max_tokens = max_tokens
        self.calls = 0
        self.tokens = 0
        self.step = 0
        self.reports: dict[str, dict] = {}
        self.withdrawn: dict[str, dict] = {}
        self.attempts = {"valid": 0, "invalid": 0, "rejected": 0, "duplicate": 0}
        self.finished: str | None = None
        out_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = open(out_dir / "log.jsonl", "w", encoding="utf-8")

    def log(self, **entry) -> None:
        entry = {"time": datetime.now(UTC).isoformat(), "step": self.step, **entry}
        self.log_file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.log_file.flush()

    def budget(self) -> dict:
        return {"calls_left": self.max_calls - self.calls, "tokens_left": max(0, self.max_tokens - self.tokens)}

    def exhausted(self) -> bool:
        return self.calls >= self.max_calls or self.tokens >= self.max_tokens

    # -- tools --------------------------------------------------------------------
    def call(self, name: str, args: dict):
        p = self.project
        if name == "list_technologies":
            return p.list_technologies()
        if name == "list_artifacts":
            return p.list_artifacts(**args)
        if name == "get_options":
            return p.get_options(**args)
        if name == "read_file":
            return p.read_file(**args)
        if name == "search":
            return p.search(**args)
        if name == "report_dependency":
            return self.report(args)
        if name == "withdraw_dependency":
            dep = self.reports.pop(args["id"], None)
            if dep is None:
                return {"error": f"No reported dependency {args['id']!r}."}
            self.withdrawn[args["id"]] = {**dep, "withdraw_reason": args.get("reason", "")}
            return {"withdrawn": args["id"]}
        if name == "finish":
            self.finished = args.get("summary", "")
            return {"finished": True, "dependencies": len(self.reports)}
        return {"error": f"Unknown tool {name!r}."}

    def report(self, args: dict) -> dict:
        kind = args.get("kind")
        if kind not in self.ontology.kinds:
            self.attempts["rejected"] += 1
            return {"valid": False, "violations": [f"kind must be one of {self.ontology.kinds}."]}
        resolved: dict[str, list[OptionValue]] = {}
        try:
            for side in ("source", "target"):
                resolved[side] = [_resolve(self.project, ref) for ref in args.get(side) or []]
        except (LookupError, KeyError, TypeError) as error:
            self.attempts["rejected"] += 1
            return {"valid": False, "violations": [str(error)]}

        options = resolved["source"] + resolved["target"]
        record = {
            "kind": kind,
            **({"relation": args["relation"]} if kind == "ValueRelationship" and args.get("relation") else {}),
            **({"operation": args["operation"]} if kind != "ValueRelationship" and args.get("operation") else {}),
            "scope": "cross-technology" if len({o.technology for o in options}) > 1 else "intra-technology",
            "source": [_option_record(o) for o in resolved["source"]],
            "target": [_option_record(o) for o in resolved["target"]],
            "rationale": args.get("rationale", ""),
            "evidence": args.get("evidence", ""),
        }
        violations = self.ontology.validate(record, resolved)
        if not record["rationale"].strip():
            violations.append("rationale must not be empty.")
        if violations:
            self.attempts["invalid"] += 1
            return {"valid": False, "violations": violations}

        signature = _signature(record)
        for dep_id, dep in self.reports.items():
            if _signature(dep) == signature:
                self.attempts["duplicate"] += 1
                return {"valid": True, "duplicate_of": dep_id}
        dep_id = f"R{len(self.reports) + len(self.withdrawn) + 1:03d}"
        self.reports[dep_id] = {"id": dep_id, **record}
        self.attempts["valid"] += 1
        return {"valid": True, "id": dep_id, "scope": record["scope"]}

    # -- output -------------------------------------------------------------------
    def write_results(self, meta: dict) -> dict:
        (self.out_dir / "dependencies.json").write_text(
            json.dumps({"project": self.project.name, "dependencies": list(self.reports.values())}, indent=2)
        )
        coverage = self.project.coverage()
        (self.out_dir / "coverage.json").write_text(json.dumps(coverage, indent=2))
        summary = {
            **meta,
            "tool_calls": self.calls,
            "tokens": self.tokens,
            "finished_by": (
                "finish"
                if self.finished is not None
                else "error"
                if "error" in meta
                else "budget"
                if self.exhausted()
                else "no_tool_call"
            ),
            "finish_summary": self.finished,
            "dependencies": len(self.reports),
            "withdrawn": len(self.withdrawn),
            "report_attempts": self.attempts,
            "artifacts_opened": f"{len(coverage['artifacts_opened'])}/{coverage['artifacts_total']}",
            "options_seen": f"{coverage['options_seen']}/{coverage['options_total']}",
        }
        (self.out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
        self.log_file.close()
        return summary


def _resolve(project: Project, ref: dict) -> OptionValue:
    return project.resolve(ref["path"], ref["key"], ref.get("line"))


def _option_record(o: OptionValue) -> dict:
    return {"technology": o.technology, "name": o.key, "path": o.path, "value": o.value, "line": o.line}


def _signature(dep: dict) -> tuple:
    def ids(side):
        return frozenset((o["path"], o["name"], o["line"]) for o in dep[side])

    return (dep["kind"], dep.get("relation"), dep.get("operation"), ids("source"), ids("target"))


def run_agent(
    project_root: str,
    model: str,
    client: OpenAI,
    max_calls: int = 150,
    max_tokens: int = 1_500_000,
    with_search: bool = True,
    temperature: float | None = None,
    out_root: Path = ROOT / "results",
) -> dict:
    project = Project.from_path(project_root)
    ontology = Ontology()
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    run = Run(project, ontology, out_root / project.name / run_id, max_calls, max_tokens)

    tools = tool_specs(ontology, with_search)
    behavioral = next(k for k in ontology.kinds if k.startswith("Behavio"))
    messages = [
        {"role": "system", "content": system_prompt(ontology.describe(), behavioral, max_calls)},
        {"role": "user", "content": USER_PROMPT.format(project=project.name)},
    ]
    meta = {
        "project": project.name,
        "project_root": str(project.root),
        "run_id": run_id,
        "condition": "ontology-only",
        "model": model,
        "temperature": temperature,
        "max_calls": max_calls,
        "max_tokens": max_tokens,
        "search_tool": with_search,
    }
    run.log(event="start", **meta, system_prompt=messages[0]["content"])

    try:
        nudged = False
        while run.finished is None and not run.exhausted():
            run.step += 1
            started = time.time()
            kwargs = {"temperature": temperature} if temperature is not None else {}
            response = client.chat.completions.create(model=model, messages=messages, tools=tools, **kwargs)
            usage = response.usage
            step_tokens = (usage.prompt_tokens + usage.completion_tokens) if usage else 0
            run.tokens += step_tokens
            message = response.choices[0].message
            run.log(
                event="llm",
                prompt_tokens=usage.prompt_tokens if usage else None,
                completion_tokens=usage.completion_tokens if usage else None,
                total_tokens=run.tokens,
                latency_s=round(time.time() - started, 2),
                content=message.content,
                tool_calls=len(message.tool_calls or []),
            )
            messages.append(message.model_dump(exclude_none=True))

            if not message.tool_calls:
                if nudged:
                    run.log(event="stop", reason="no tool call after nudge")
                    break
                nudged = True
                messages.append(
                    {"role": "user", "content": "Continue with a tool call, or call finish if you are done."}
                )
                continue

            for tool_call in message.tool_calls:
                name = tool_call.function.name
                if run.exhausted():
                    result = {"error": "Budget exhausted."}
                else:
                    run.calls += 1
                    try:
                        args = json.loads(tool_call.function.arguments or "{}")
                        result = run.call(name, args)
                    except (json.JSONDecodeError, TypeError) as error:
                        args, result = tool_call.function.arguments, {"error": f"Bad arguments: {error}"}
                content = json.dumps({"result": result, "budget": run.budget()}, ensure_ascii=False)
                run.log(event="tool", tool=name, args=args, result=result, result_chars=len(content))
                messages.append({"role": "tool", "tool_call_id": tool_call.id, "content": content})

    except Exception as error:  # keep what was found so far, e.g. on an API error
        run.log(event="error", error=repr(error))
        meta["error"] = repr(error)
    summary = run.write_results(meta)
    return summary


def main() -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", help="Path to the project (a git repository).")
    parser.add_argument("--model", default=os.getenv("BASE_MODEL"))
    parser.add_argument("--max-calls", type=int, default=150)
    parser.add_argument("--max-tokens", type=int, default=1_500_000)
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument("--no-search", action="store_true", help="Leave out the search tool.")
    args = parser.parse_args()

    client = OpenAI(
        base_url=os.getenv("BASE_URL") or None,
        api_key=os.getenv("API_KEY") or os.getenv("SWS_API_KEY") or os.getenv("OPENAI_API_KEY"),
    )
    summary = run_agent(
        args.project,
        model=args.model,
        client=client,
        max_calls=args.max_calls,
        max_tokens=args.max_tokens,
        with_search=not args.no_search,
        temperature=args.temperature,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
