import json

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda
from langchain_openai import ChatOpenAI

from cfgdep.evaluate import evaluate
from cfgdep.models import ExtractionResult
from cfgdep.variants import VARIANTS, build_graph, make_tools, prompts
from conftest import GROUND_TRUTH, REPO

TAXONOMY = REPO / "data" / "ontology.md"


def tools(inventory):
    return {t.name: t for t in make_tools(inventory)}


def test_prompts_per_variant(mini):
    full = TAXONOMY.read_text()
    n1_system, n1_user = prompts("N1", mini, TAXONOMY)
    a2_system, a2_user = prompts("A2", mini, TAXONOMY)
    assert "- ValueDependency: " in n1_system and full not in n1_system
    assert full in a2_system
    assert "server.port = '8080'" in n1_user and "--build--> order-service/Dockerfile" in n1_user
    assert "server.port" not in a2_user  # agentic variants explore via tools
    assert "{" not in n1_system.replace(full, "")  # all placeholders filled


def test_tools(mini):
    t = tools(mini)
    assert "order-service/Dockerfile (docker)" in t["list_artifacts"].invoke({})
    assert "EXPOSE = '8080'" in t["get_options"].invoke({"artifact": "order-service/Dockerfile"})
    assert "   5 | EXPOSE 8080" in t["read_file"].invoke({"artifact": "order-service/Dockerfile"})
    hits = t["search_options"].invoke({"text": "8080"})
    assert {line.split(":")[0] for line in hits.splitlines()} == {
        "docker-compose.yml",
        "order-service/Dockerfile",
        "order-service/src/main/resources/application.properties",
    }


def test_tools_stay_inside_inventory(mini):
    t = tools(mini)
    for name in ("get_options", "read_file"):
        assert t[name].invoke({"artifact": "../../pyproject.toml"}).startswith("Unknown artifact")


def test_non_agentic_graph_with_mocked_model(mini):
    expected = ExtractionResult(dependencies=[])

    class FakeModel:
        def with_structured_output(self, schema, include_raw):
            return RunnableLambda(
                lambda messages: {"raw": AIMessage("{}"), "parsed": expected, "parsing_error": None}
            )

    graph = build_graph("N1", FakeModel(), "system", mini)
    state = graph.invoke({"messages": [HumanMessage("user")]})
    assert state["structured_response"] is expected
    assert [m.type for m in state["messages"]] == ["human", "ai"]


def test_all_graphs_compile(mini):
    model = ChatOpenAI(model="gpt-test", api_key="test")  # no request is sent
    for variant in VARIANTS:
        assert build_graph(variant, model, "system", mini) is not None


def test_evaluate():
    truth = json.loads(GROUND_TRUTH.read_text())
    swapped = {
        **truth[0],
        "left_artifact": truth[0]["right_artifact"],
        "left_option": truth[0]["right_option"],
        "right_artifact": truth[0]["left_artifact"],
        "right_option": truth[0]["left_option"],
        "dependency_form": "ControlDependency",
    }
    wrong = {**truth[0], "right_option": "FROM"}
    scores = evaluate([swapped, wrong], truth)
    assert (scores["true_positives"], scores["precision"], scores["form_accuracy"]) == (1, 0.5, 0.0)
    assert scores["recall"] == 1 / 22
    assert evaluate(truth, truth)["f1"] == 1.0


def test_agent_tool_budget_removes_tools(mini):
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

    offered = []  # tool names offered on each model call

    class ScriptedModel(GenericFakeChatModel):
        def bind_tools(self, tools, **kwargs):
            offered.append(sorted(getattr(t, "name", None) or t["name"] for t in tools))
            return self

    def call(name, args, i):
        return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"c{i}"}])

    script = [call("search_options", {"text": "8080"}, i) for i in range(2)]
    script.append(call("ExtractionResult", {"dependencies": []}, 2))  # final structured answer
    graph = build_graph("A1", ScriptedModel(messages=iter(script)), "system", mini, 2)

    state = graph.invoke({"messages": [HumanMessage("user")]}, {"recursion_limit": 20})
    assert "search_options" in offered[0] and "search_options" in offered[1]
    assert offered[2] == ["ExtractionResult"]  # budget spent: only the answer is possible
    assert state["structured_response"] == ExtractionResult(dependencies=[])
