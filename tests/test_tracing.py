"""Verify exported Langfuse spans without contacting a model or telemetry server."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class ExportedTraceTests(unittest.TestCase):
    def capture(self, scenario):
        env = {**os.environ, "LANGFUSE_PUBLIC_KEY": "pk-lf-tracing-test",
               "LANGFUSE_SECRET_KEY": "sk-lf-tracing-test",
               "LANGFUSE_HOST": "http://127.0.0.1:9",
               "OPENAI_BASE_URL": "http://model.invalid/v1",
               "OPENAI_API_KEY": "private-model-key", "MODEL_NAME": "test-model"}
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--capture", scenario],
                                env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr)
        return json.loads(result.stdout)

    def test_model_rounds_and_both_tools_share_the_department_trace(self):
        result = self.capture("success")
        spans = result["spans"]
        root = next(span for span in spans if span["name"] == "market-discussion-agent")
        children = [span for span in spans if span["parent"] == root["id"]
                    and span["attributes"].get("langfuse.observation.type") in {"generation", "tool"}]
        self.assertEqual(["llm-collect", "search_web", "llm-collect", "read_webpage",
                          "llm-collect", "llm-final"], [span["name"] for span in children])
        self.assertEqual(1, len({span["trace"] for span in spans}))
        self.assertEqual(["generation", "tool", "generation", "tool", "generation", "generation"],
                         [span["attributes"]["langfuse.observation.type"] for span in children])
        generations = [span for span in children if span["name"].startswith("llm-")]
        for span in generations:
            attrs = span["attributes"]
            self.assertEqual("test-model", attrs["langfuse.observation.model.name"])
            self.assertEqual({"input": 11, "output": 7, "total": 18},
                             json.loads(attrs["langfuse.observation.usage_details"]))
        final_input = json.loads(generations[-1]["attributes"]["langfuse.observation.input"])
        tool_results = [item for item in final_input["messages"] if item["role"] == "tool"]
        self.assertEqual(["search-1", "read-1"], [item["tool_call_id"] for item in tool_results])
        # Earlier request snapshots must not acquire later tool responses.
        first_input = json.loads(generations[0]["attributes"]["langfuse.observation.input"])
        self.assertFalse(any(item["role"] == "tool" for item in first_input["messages"]))
        serialized = json.dumps(result)
        self.assertNotIn("private-model-key", serialized)
        self.assertNotIn("sk-lf-tracing-test", serialized)

    def test_failed_model_request_is_exported_as_an_error(self):
        result = self.capture("failure")
        generation = next(span for span in result["spans"] if span["name"] == "llm-collect")
        self.assertEqual("ERROR", generation["attributes"]["langfuse.observation.level"])
        self.assertEqual("DepartmentUnavailable", result["error"])
        self.assertNotIn("private-model-key", json.dumps(result))


def capture_spans(scenario):
    from io import BytesIO
    from unittest.mock import patch
    from langfuse import Langfuse
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    with patch("langfuse._client.span_processor.OTLPSpanExporter", return_value=exporter):
        client = Langfuse()
        from webapp.agent_graph import run_agent_event
        from test_agent_runner import ANSWER
        from test_web_tools import webpage_response

        def response(message):
            return BytesIO(json.dumps({"choices": [{"message": message, "finish_reason": "stop"}],
                                      "usage": {"prompt_tokens": 11, "completion_tokens": 7,
                                                "total_tokens": 18}}).encode())

        def tool(name, args, call_id):
            return response({"content": None, "tool_calls": [{"id": call_id, "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)}}]})

        responses = [tool("search_web", {"query": "example"}, "search-1"),
                     tool("read_webpage", {"url": "https://example.com/report"}, "read-1"),
                     response({"content": "资料已齐备"}), response({"content": json.dumps(ANSWER)})]
        body = b"<html><title>Example</title><main>Public example content.</main></html>"
        error = None
        with patch("webapp.agent_runner.urllib.request.urlopen",
                   side_effect=OSError("model offline") if scenario == "failure" else responses), \
                patch("webapp.web_tools.DDGS") as search, \
                patch("webapp.web_tools.urllib.request.build_opener") as opener:
            search.return_value.text.return_value = [{"title": "Example", "href": "https://example.com/report"}]
            opener.return_value.open.return_value = webpage_response(body)
            try:
                run_agent_event("discussion_market", owner_message="查找并阅读公开资料")
            except Exception as exc:
                error = type(exc).__name__
                if scenario != "failure":
                    raise
        client.flush()
        print(json.dumps({"error": error, "spans": [
            {"name": span.name, "id": span.context.span_id,
             "trace": span.context.trace_id, "parent": span.parent.span_id if span.parent else None,
             "attributes": dict(span.attributes)} for span in exporter.get_finished_spans()]}))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--capture":
        capture_spans(sys.argv[2])
    else:
        unittest.main()
