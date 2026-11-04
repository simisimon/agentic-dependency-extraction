"""Run one variant on one repository and write a JSON result.

    uv run python -m cfgdep.run --variant A2 --model <openai-model> --repo <path>

Needs OPENAI_API_KEY in the environment or in the repository's .env file.
"""

import argparse
import json
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, messages_to_dict

from cfgdep.inventory import build_inventory
from cfgdep.variants import VARIANTS, build_graph, prompts

TEST_REPO = Path("/Users/sebastiansimon/GitHub/cfgdep-mini")
REPO = Path(__file__).parents[2]
PACKAGES = ["cfgnet", "dockerfile", "langchain", "langchain-core", "langchain-openai", "langgraph"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", required=True, choices=sorted(VARIANTS))
    parser.add_argument("--model", type=str, default="gpt-4o-mini", help="OpenAI model name")
    parser.add_argument("--repo", type=Path, default=TEST_REPO, help="project to analyse")
    parser.add_argument("--taxonomy", type=Path, default=REPO / "data" / "ontology.md")
    parser.add_argument("--temperature", type=float, help="omit for the model default")
    parser.add_argument(
        "--max-tool-calls", type=int, default=100, help="agentic variants: tool call budget"
    )
    parser.add_argument(
        "--max-steps", type=int, default=300, help="LangGraph recursion limit (safety net)"
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    if not args.repo.is_dir():
        parser.error(f"--repo {args.repo} is not a directory")
    load_dotenv(REPO / ".env")  # does not override variables already set

    started = datetime.now(UTC)
    inventory = build_inventory(args.repo)
    system_prompt, user_prompt = prompts(args.variant, inventory, args.taxonomy)
    kwargs = {} if args.temperature is None else {"temperature": args.temperature}
    model = init_chat_model(args.model, model_provider="openai", **kwargs)
    graph = build_graph(args.variant, model, system_prompt, inventory, args.max_tool_calls)

    initial = {"messages": [HumanMessage(user_prompt)]}
    state, error = initial, None
    try:
        # Streaming keeps the last state, so a failed run still leaves its trace.
        config = {"recursion_limit": args.max_steps}
        for state in graph.stream(initial, config, stream_mode="values"):  # noqa: B007
            pass
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    messages = state["messages"]
    answer = state.get("structured_response")
    usage = [m.usage_metadata for m in messages if isinstance(m, AIMessage) and m.usage_metadata]
    result = {
        "variant": args.variant,
        "model": args.model,
        "temperature": args.temperature,
        "max_tool_calls": args.max_tool_calls,
        "max_steps": args.max_steps,
        "repo": str(args.repo.resolve()),
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "versions": {p: version(p) for p in PACKAGES},
        "system_prompt": system_prompt,
        "user_prompt": user_prompt,
        "error": error,
        "dependencies": [d.model_dump() for d in answer.dependencies] if answer else [],
        "usage": {
            key: sum(u[key] for u in usage)
            for key in ("input_tokens", "output_tokens", "total_tokens")
        },
        "llm_calls": len(usage),
        "tool_calls": sum(isinstance(m, ToolMessage) for m in messages),
        "messages": messages_to_dict(messages),
    }

    out = args.out or REPO / "results" / f"{args.variant}-{started:%Y%m%dT%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    if error:
        raise SystemExit(f"Run failed ({error}); partial trace -> {out}")
    print(f"{len(result['dependencies'])} dependencies -> {out}")


if __name__ == "__main__":
    main()
