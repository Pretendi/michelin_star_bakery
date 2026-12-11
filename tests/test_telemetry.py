"""Every span the agent opens names its GenAI operation: Nasiko's collector drops agent spans
that carry no standard signal (an error, a GenAI operation or a network call)."""

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from bakery import telemetry

TP = "00-aaaabbbbccccddddeeeeffff00001111-1111222233334444-01"
EXPORTED = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(EXPORTED))
trace.set_tracer_provider(_provider)


def finished(name):
    return next(s for s in EXPORTED.get_finished_spans() if s.name == name)


def test_each_span_names_its_genai_operation_and_joins_the_inbound_trace():
    EXPORTED.clear()
    with telemetry.turn_span(TP, "michelin-brigade", **{"session.id": "s1"}):
        pass
    with telemetry.llm_span(TP, "openai/gpt-4.1"):
        pass
    with telemetry.tool_span(TP, "graph_query"):
        pass

    turn, llm_call, tool = finished("bakery.turn"), finished("bakery.llm"), finished("bakery.tool")
    assert turn.attributes["gen_ai.operation.name"] == "invoke_agent"
    assert turn.attributes["gen_ai.agent.name"] == "michelin-brigade"
    assert llm_call.attributes["gen_ai.operation.name"] == "chat"
    assert llm_call.attributes["gen_ai.request.model"] == "openai/gpt-4.1"
    assert tool.attributes["gen_ai.operation.name"] == "execute_tool"
    assert tool.attributes["gen_ai.tool.name"] == "graph_query"
    assert {format(s.context.trace_id, "032x") for s in (turn, llm_call, tool)} == {TP.split("-")[1]}
