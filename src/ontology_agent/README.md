# Ontology-only agent (baseline)

An LLM agent that finds configuration dependencies in one project. Its only domain knowledge is the
ontology (`ontology/configuration-dependencies.ttl`), rendered into the system prompt. It sees the
project only through tools over the project's CfgNet network and decides itself what to inspect:
no pre-filtering, no heuristics, no known dependencies. CfgNet's own links are never shown to it.

## Run

```bash
pip install -r requirements.txt          # plus CfgNet itself
python -m src.ontology_agent.agent /path/to/project --max-calls 150 --max-tokens 1500000
python -m src.ontology_agent.evaluate results/<project>/<run id>
```

The project must be a git repository. LLM settings come from `.env`: `BASE_URL`, `BASE_MODEL` and
`API_KEY` (falls back to `SWS_API_KEY`, then `OPENAI_API_KEY`); any OpenAI-compatible endpoint with
tool calling works. `--no-search` leaves out the search tool, `--temperature` sets the temperature.

## Files

| File | Content |
|---|---|
| `project.py` | Builds the CfgNet network and implements the navigation tools; records which files and options the agent saw. |
| `ontology.py` | Renders the ontology into prompt text; validates reports against `ontology/shapes.ttl` with pySHACL. |
| `prompt.py` | System prompt and first user message. |
| `agent.py` | Tool specs, the tool-calling loop, budget, logging and output files. |
| `evaluate.py` | Scores a run against `data/dependencies/dependencies_ontology.json`. |

## Tools

| Tool | Returns |
|---|---|
| `list_technologies()` | Technologies with their number of files and options. |
| `list_artifacts(technology)` | Files of a technology with their number of options. |
| `get_options(path, prefix?, offset?, limit?)` | Options of a file (key, value, line), paged, optionally only keys under a prefix. |
| `read_file(path, start_line?, end_line?)` | Raw text with line numbers, at most 400 lines per call. |
| `search(text, technology?)` | Literal substring search over keys and values, at most 50 hits. |
| `report_dependency(kind, relation?, operation?, source, target?, rationale, evidence)` | Resolves each `{path, key}` against the network, derives the scope, runs SHACL and returns the violations or the new id. |
| `withdraw_dependency(id, reason)` | Removes a report. |
| `finish(summary)` | Ends the run. |

The run stops on `finish`, when the tool-call or token budget is used up, or when the model answers
twice without a tool call.

## Output (`results/<project>/<run id>/`)

| File | Content |
|---|---|
| `log.jsonl` | Start record (incl. system prompt), every LLM step (tokens, latency) and every tool call with arguments and result. |
| `dependencies.json` | Valid reports: kind, relation/operation, scope, source/target options (technology, key, path, value, line), rationale, evidence. |
| `coverage.json` | Files opened and never opened, options the agent was shown. |
| `summary.json` | Budget used, how the run ended, report attempts (valid, invalid, rejected, duplicate), coverage counts. |
| `eval.json`, `unmatched.json` | Written by `evaluate.py`. |

## Evaluation

The gold set is type-level (`services.<service>.ports.target`), the reports are concrete keys
(`services.app.ports.container`). `evaluate.py`

1. lifts each concrete key to the gold option names it matches (`<x>` = one key segment, `*` = any
   text, a parent path covers the keys below it, plus a small alias table for CfgNet's naming),
2. counts a gold dependency as applicable when each of its options matches some key in the project,
3. matches a report to a gold dependency when kind, relation/operation and the options per side are
   the same (equal, not_equal and behavioral dependencies: both sides as one set),
4. reports precision, recall and F1, results per kind, tool calls per true positive, and the share
   of valid report attempts,
5. explains every missed dependency as `exploration` (an option was never shown to the agent),
   `reasoning` (all options were shown, nothing reported) or `typing` (reported with another
   kind/relation/operation).

Reports that match no gold dependency are written to `unmatched.json`. Label them in `labels.json`
(`{"R004": true}`) and run the evaluation again to also get precision with those labels.

Known limits of this first version: placeholder binding is not checked (`<service>` may bind to
different services within one dependency), and the technology and key alias tables in
`evaluate.py` only cover Spring Boot, Docker, Docker Compose and Maven.
