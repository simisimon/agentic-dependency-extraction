"""The four prototype variants as LangGraph graphs.

N1/N2: non-agentic, one structured LLM call over the whole inventory.
A1/A2: agentic, a tool-calling agent exploring the inventory with read-only tools.
Variants 1 get minimal knowledge (form names + definitions), variants 2 the full taxonomy.
"""

from pathlib import Path
from typing import Annotated, Literal, TypedDict

from langchain.agents import create_agent
from langchain.agents.middleware import wrap_model_call
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from cfgdep.models import ExtractionResult, Inventory
from cfgdep.taxonomy import load_taxonomy

PROMPTS = Path(__file__).parents[2] / "prompts"

VARIANTS: dict[str, tuple[bool, Literal["minimal", "full"]]] = {
    "N1": (False, "minimal"),
    "N2": (False, "full"),
    "A1": (True, "minimal"),
    "A2": (True, "full"),
}


def knowledge(level: Literal["minimal", "full"], taxonomy_path: Path) -> str:
    if level == "full":
        return taxonomy_path.read_text(encoding="utf-8")
    return "\n".join(f"- {f.id}: {f.definition}" for f in load_taxonomy(taxonomy_path).forms)


def prompts(variant: str, inventory: Inventory, taxonomy_path: Path) -> tuple[str, str]:
    """System and user prompt for a variant."""
    agentic, level = VARIANTS[variant]
    system = _prompt("system").replace("{knowledge}", knowledge(level, taxonomy_path))
    if agentic:
        return system, _prompt("agentic")
    return system, _prompt("non_agentic").replace("{inventory}", render_inventory(inventory))


def build_graph(
    variant: str,
    model: BaseChatModel,
    system_prompt: str,
    inventory: Inventory,
    max_tool_calls: int = 100,
):
    """Compiled graph; invoke with {"messages": [user message]}, read "structured_response"."""
    if VARIANTS[variant][0]:
        return create_agent(
            model,
            make_tools(inventory),
            system_prompt=system_prompt,
            response_format=ExtractionResult,
            middleware=[_tool_budget(max_tool_calls)],
        )
    return _non_agentic_graph(model, system_prompt)


def _tool_budget(max_tool_calls: int):
    """Once the budget is spent, offer the model no tools, so it can only give its answer.

    The structured-output schema is bound separately and stays available. One batch of
    parallel tool calls may exceed the budget.
    """

    @wrap_model_call
    def tool_budget(request, handler):
        used = sum(isinstance(m, ToolMessage) for m in request.messages)
        if used >= max_tool_calls:
            request = request.override(tools=[])
        return handler(request)

    return tool_budget


class _State(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    structured_response: ExtractionResult


def _non_agentic_graph(model: BaseChatModel, system_prompt: str):
    structured = model.with_structured_output(ExtractionResult, include_raw=True)

    def extract(state: _State) -> dict:
        out = structured.invoke([SystemMessage(system_prompt), *state["messages"]])
        if out["parsing_error"] is not None:
            raise out["parsing_error"]
        return {"messages": [out["raw"]], "structured_response": out["parsed"]}

    graph = StateGraph(_State)
    graph.add_node("extract", extract)
    graph.add_edge(START, "extract")
    graph.add_edge("extract", END)
    return graph.compile()


def make_tools(inventory: Inventory) -> list[BaseTool]:
    root = Path(inventory.root)
    artifacts = {a.id: a for a in inventory.artifacts}

    def unknown(artifact: str) -> str:
        return f"Unknown artifact '{artifact}'. Known artifacts: {', '.join(artifacts)}"

    @tool
    def list_artifacts() -> str:
        """List all configuration artifacts with their technology and references."""
        return "\n".join(
            [f"- {a.id} ({a.technology})" for a in inventory.artifacts]
            + ["", "References:"]
            + [_render_reference(r) for r in inventory.references]
        )

    @tool
    def get_options(artifact: str) -> str:
        """List the options of one artifact: key = value, resolved value, type and line."""
        if artifact not in artifacts:
            return unknown(artifact)
        return "\n".join(_render_option(o) for o in inventory.options if o.artifact == artifact)

    @tool
    def read_file(artifact: str) -> str:
        """Return the source text of one artifact with line numbers."""
        if artifact not in artifacts:
            return unknown(artifact)
        lines = (root / artifact).read_text(encoding="utf-8").splitlines()
        return "\n".join(f"{n:4} | {text}" for n, text in enumerate(lines, start=1))

    @tool
    def search_options(text: str) -> str:
        """Find options in all artifacts whose key or value contains the text (case-insensitive)."""
        needle = text.lower()
        hits = [
            f"{o.artifact}: {_render_option(o)}"
            for o in inventory.options
            if needle in o.key_path.lower()
            or needle in o.raw_value.lower()
            or needle in (o.resolved_value or "").lower()
        ]
        return "\n".join(hits) or f"No option key or value contains '{text}'."

    return [list_artifacts, get_options, read_file, search_options]


def render_inventory(inventory: Inventory) -> str:
    sections = []
    for artifact in inventory.artifacts:
        options = [_render_option(o) for o in inventory.options if o.artifact == artifact.id]
        sections.append(f"## {artifact.id} ({artifact.technology})\n" + "\n".join(options))
    references = "\n".join(_render_reference(r) for r in inventory.references)
    return "\n\n".join(sections) + "\n\n## References\n" + references


def _render_option(o) -> str:
    text = f"- {o.key_path} = {o.raw_value!r}"
    if o.resolution == "unresolvable":
        text += " (unresolvable)"
    elif o.resolved_value != o.raw_value:
        text += f" (resolved: {o.resolved_value!r})"
    line = f"line {o.line}" if o.line is not None else "line unknown"
    return f"{text} [{o.value_type}, {line}]"


def _render_reference(r) -> str:
    target = r.target_artifact or r.target_path or r.raw
    note = f" ({r.note})" if r.note else ""
    return f"- {r.source_artifact} --{r.kind}--> {target}{note}"


def _prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")
