import json
import copy
import os
import unittest
from unittest.mock import MagicMock, patch

from webapp.agent_runner import DepartmentUnavailable, _call_llm_api, run_department


ANSWER = {
    "response": "@老板，8D 是用于质量问题整改的八步闭环方法。",
    "sources": [],
    "plan": {"delivery_time": "", "estimated_cost": "", "scope": "", "tdd_markdown": ""},
    "research": {
        "buyer": "", "market_size": "", "market_verdict": "", "profitability": "",
        "competitors": "", "risks": "", "recommendation": "", "software_solution": "",
        "development_feasibility": "",
    },
}


def model_response(*, finish_reason="stop", message=None):
    response = MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps({"choices": [{
        "message": message if message is not None else {"content": json.dumps(ANSWER, ensure_ascii=False)},
        "finish_reason": finish_reason,
    }]}).encode("utf-8")
    return response


class LocalModelTests(unittest.TestCase):
    def test_unauthenticated_local_model_returns_validated_department_answer(self):
        with patch.dict(os.environ, {"OPENAI_BASE_URL": "http://host.docker.internal:1234/v1/"}, clear=True), \
                patch("webapp.agent_runner.urllib.request.urlopen", return_value=model_response()) as model, \
                patch("webapp.agent_runner.subprocess.run") as cli:
            answer = run_department("市场部", "8D 是什么？")

        cli.assert_not_called()
        request = model.call_args.args[0]
        self.assertEqual("http://host.docker.internal:1234/v1/chat/completions", request.full_url)
        self.assertFalse(request.has_header("Authorization"))
        payload = json.loads(request.data)
        self.assertEqual("minicpm-v-4.6", payload["model"])
        self.assertEqual("json_schema", payload["response_format"]["type"])
        schema = payload["response_format"]["json_schema"]["schema"]
        self.assertEqual({"response", "sources", "plan", "research"}, set(schema["required"]))
        self.assertEqual("llm-api:minicpm-v-4.6", answer["executor"])
        self.assertTrue(answer["guardrails"]["passed"])
        planner = json.loads(model.call_args_list[0].args[0].data)
        self.assertEqual({"search_web", "read_webpage"}, {tool["function"]["name"] for tool in planner["tools"]})
        self.assertNotIn("response_format", planner)
        self.assertNotIn("tools", payload)

    def test_disabled_guardrails_skip_policy_and_regeneration(self):
        answer = {**ANSWER, "response": "调研资料还不完整。"}
        env = {"OPENAI_BASE_URL": "http://localhost:1234/v1", "SPIRIT_GUARDRAILS_ENABLED": "0"}
        with patch.dict(os.environ, env, clear=True), \
                patch("webapp.agent_runner._call_llm_api", return_value=json.dumps(answer)) as model, \
                patch("webapp.output_guards.Guard") as guard:
            result = run_department("市场部", "完整调研", require_research=True)

        model.assert_called_once()
        guard.assert_not_called()
        self.assertEqual(answer["response"], result["response"])
        self.assertEqual("skipped", result["guardrails"]["status"])
        self.assertIsNone(result["guardrails"]["passed"])

    def test_disabled_guardrails_discard_unread_sources_without_rejecting_reply(self):
        url = "https://example.com/prices"
        source = {"title": "官方报价", "url": url, "snippet": "29 元每月"}
        answer = {**ANSWER, "sources": [source, {**source, "url": "https://example.com/unread"},
                                       {**source, "url": "mailto:sales@example.com"}]}
        evidence = {"title": source["title"], "url": url, "text": source["snippet"], "truncated": False}
        env = {"OPENAI_BASE_URL": "http://localhost:1234/v1", "SPIRIT_GUARDRAILS_ENABLED": "0"}
        read_call = {"id": "read-1", "function": {"name": "read_webpage", "arguments": json.dumps({"url": url})}}
        responses = [model_response(message={"tool_calls": [read_call]}),
                     model_response(message={"content": "资料已齐备"}),
                     model_response(message={"content": json.dumps(answer)})]
        with patch.dict(os.environ, env, clear=True), \
                patch("webapp.web_tools.read_webpage", return_value=evidence), \
                patch("webapp.agent_runner.urllib.request.urlopen", side_effect=responses) as model:
            result = run_department("市场部", "请核实报价")

        self.assertEqual(3, model.call_count)
        self.assertEqual(answer["response"], result["response"])
        self.assertEqual([source], result["sources"])
        self.assertEqual(2, result["guardrails"]["web_tools"]["discarded_sources"])

    def test_search_and_read_results_are_fed_back_before_structured_final_answer(self):
        answer = copy.deepcopy(ANSWER)
        answer["response"] = "@老板，根据读取的官方文档，LM Studio 支持工具调用。"
        answer["sources"] = [{"title": "官方文档", "url": "https://example.com/docs", "snippet": "支持工具调用"}]
        def tool_message(name, arguments, call_id):
            return {"content": None, "tool_calls": [{"id": call_id, "type": "function", "function": {
                "name": name, "arguments": json.dumps(arguments),
            }}]}
        responses = [model_response(message=tool_message("search_web", {"query": "LM Studio"}, "search-1")),
                     model_response(message=tool_message("read_webpage", {"url": "https://example.com/docs"}, "read-1")),
                     model_response(message={"content": "资料已齐备"}),
                     model_response(message={"content": json.dumps(answer)})]
        with patch.dict(os.environ, {"OPENAI_BASE_URL": "http://localhost:1234/v1"}, clear=True), \
                patch("webapp.agent_runner.urllib.request.urlopen", side_effect=responses) as model, \
                patch("webapp.web_tools.search_web", return_value={"results": [{"url": "https://example.com/docs"}]}), \
                patch("webapp.web_tools.read_webpage", return_value={"url": "https://example.com/docs", "text": "支持工具调用"}):
            result = run_department("市场部", "查询当前工具调用文档")
        self.assertEqual(answer["sources"], result["sources"])
        final = json.loads(model.call_args.args[0].data)
        returned = [item for item in final["messages"] if item["role"] == "tool"]
        self.assertEqual(["search-1", "read-1"], [item["tool_call_id"] for item in returned])
        self.assertIn("支持工具调用", returned[1]["content"])
        self.assertEqual(["https://example.com/docs"], result["guardrails"]["web_tools"]["read_urls"])

    def test_invented_unread_source_is_blocked_after_repair(self):
        answer = copy.deepcopy(ANSWER)
        answer["sources"] = [{"title": "虚构来源", "url": "https://example.com/unread", "snippet": "未读取"}]
        responses = [model_response(message={"content": "资料已齐备"}), model_response(message={"content": json.dumps(answer)})] * 2
        from webapp.agent_runner import DepartmentOutputBlocked
        with patch.dict(os.environ, {"OPENAI_BASE_URL": "http://localhost:1234/v1"}, clear=True), \
                patch("webapp.agent_runner.urllib.request.urlopen", side_effect=responses):
            with self.assertRaises(DepartmentOutputBlocked):
                run_department("市场部", "查看来源")

    def test_tool_errors_are_returned_to_model_without_running_other_capabilities(self):
        tool_call = {"content": None, "tool_calls": [{"id": "bad-1", "function": {"name": "shell", "arguments": "not-json"}}]}
        responses = [model_response(message=tool_call), model_response(message={"content": "资料已齐备"}), model_response()]
        with patch("webapp.agent_runner.urllib.request.urlopen", side_effect=responses) as model, \
                patch("webapp.agent_runner.subprocess.run") as shell:
            _call_llm_api({"base_url": "http://localhost:1234/v1", "model": "test", "api_key": ""}, "问题", 10)
        shell.assert_not_called()
        final = json.loads(model.call_args.args[0].data)
        errors = [json.loads(item["content"]) for item in final["messages"] if item["role"] == "tool"]
        self.assertIn("error", errors[0])

    def test_exhausted_collection_rounds_use_cached_evidence_for_final_generation(self):
        from webapp.web_tools import MAX_TOOL_ROUNDS, WebTools
        tools = WebTools()
        tools.rounds = MAX_TOOL_ROUNDS
        with patch("webapp.agent_runner.urllib.request.urlopen", return_value=model_response()) as model:
            _call_llm_api({"base_url": "http://localhost:1234/v1", "model": "test", "api_key": ""},
                          "问题", 10, web_tools=tools)
        model.assert_called_once()
        self.assertNotIn("tools", json.loads(model.call_args.args[0].data))

    def test_enabled_authentication_sends_configured_key(self):
        config = {"base_url": "http://localhost:1234/v1", "model": "minicpm-v-4.6", "api_key": "test-only"}
        with patch("webapp.agent_runner.urllib.request.urlopen", return_value=model_response()) as model:
            _call_llm_api(config, "问题", 10)
        self.assertEqual("Bearer test-only", model.call_args.args[0].get_header("Authorization"))

    def test_truncated_answer_is_rejected_even_if_json_is_valid(self):
        config = {"base_url": "http://localhost:1234/v1", "model": "minicpm-v-4.6", "api_key": ""}
        with patch("webapp.agent_runner.urllib.request.urlopen", return_value=model_response(finish_reason="length")):
            with self.assertRaisesRegex(DepartmentUnavailable, "超过长度限制"):
                _call_llm_api(config, "问题", 10)


if __name__ == "__main__":
    unittest.main()
