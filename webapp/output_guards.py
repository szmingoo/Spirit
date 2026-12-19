"""Local Guardrails AI validation before department output is displayed or stored.

These guards validate structure and explicit application rules. They do not
claim to verify the truth of a source or guarantee a business will be profitable.
"""
from __future__ import annotations

import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlparse

from guardrails import Guard
from guardrails.validators import FailResult, PassResult, Validator, register_validator
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class StrictOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Source(StrictOutput):
    title: str = Field(min_length=1, max_length=500)
    url: str = Field(min_length=1, max_length=2000)
    snippet: str = Field(max_length=3000)


class DevelopmentPlan(StrictOutput):
    delivery_time: str = Field(max_length=4000)
    estimated_cost: str = Field(max_length=4000)
    scope: str = Field(max_length=8000)
    tdd_markdown: str = Field(max_length=60000)


class Research(StrictOutput):
    buyer: str = Field(max_length=4000)
    market_size: str = Field(max_length=4000)
    market_verdict: str = Field(max_length=4000)
    profitability: str = Field(max_length=4000)
    competitors: str = Field(max_length=4000)
    risks: str = Field(max_length=4000)
    recommendation: str = Field(max_length=4000)
    software_solution: str = Field(max_length=8000)
    development_feasibility: str = Field(max_length=4000)


class DepartmentOutput(StrictOutput):
    response: str = Field(min_length=1, max_length=4000)
    sources: list[Source] = Field(max_length=10)
    plan: DevelopmentPlan
    research: Research


class OutputRejected(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("；".join(errors))


def public_source_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme not in {"https", "http"} or not hostname or parsed.username or parsed.password:
            return False
        if hostname in {"localhost", "metadata.google.internal"} or hostname.endswith((".local", ".internal", ".localhost")):
            return False
        if "." not in hostname:
            return False
        try:
            return ipaddress.ip_address(hostname).is_global
        except ValueError:
            return True
    except ValueError:
        return False


@register_validator(name="spirit-department-output", data_type="string")
class DepartmentPolicy(Validator):
    """Role-dependent rules, run by Guardrails without external inference."""

    def _validate(self, value: str, metadata: dict) -> PassResult | FailResult:
        output = json.loads(value)
        response = output["response"].strip()
        errors = []
        if not response.startswith("@老板"):
            errors.append("response 必须以 @老板 开头并直接回答当前问题")
        if "我们会围绕" in response and "补充购买信号" in response:
            errors.append("不要返回固定的收到/后续调研模板，请回答当前问题")
        acknowledgement = re.match(r"@老板[，,:：\s]*(收到|好的|明白)[。！!，,\s]*", response)
        if acknowledgement and len(response) < 120:
            remainder = re.sub(r"后续|稍后|接下来|进行|继续|补充|调研|调查|研究|分析|查找|回复|汇报|结果|资料|我们|我|会|将|再|去|先|的|你|您|[。！!，,\s]", "", response[acknowledgement.end():])
            if not remainder:
                errors.append("回复只有确认或未来承诺，缺少实质答案")
        if any(not public_source_url(source["url"]) for source in output["sources"]):
            errors.append("sources 只能包含无认证信息的公开 HTTP/HTTPS 来源链接")
        if metadata.get("require_research"):
            missing = [key for key, val in output["research"].items() if not val.strip()]
            if missing:
                errors.append("完整市场调研缺少字段：" + ", ".join(missing))
            if not output["sources"]:
                errors.append("完整市场调研必须附公开来源；没有证据就不能发布公告")
        if metadata.get("require_plan"):
            missing = [key for key, val in output["plan"].items() if not val.strip()]
            if missing:
                errors.append("研发首次方案缺少字段：" + ", ".join(missing))
        if metadata.get("require_cycle"):
            cycle = output["plan"]["delivery_time"].strip()
            if not cycle:
                errors.append("研发周期写在 plan.delivery_time，写清总工期和分段")
            elif cycle not in response:
                errors.append("回复正文要写上 plan.delivery_time 里的研发周期")
            if output["plan"]["tdd_markdown"].strip() or "技术设计文档" in response or "TDD" in response:
                errors.append("讨论区艾特研发只回复研发周期，技术设计文档留空")
        if errors:
            return FailResult(error_message="；".join(errors))
        return PassResult()


def validate_output(raw_output: str, *, role: str, require_research: bool = False,
                    require_plan: bool = False, require_cycle: bool = False,
                    enabled: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
    """Parse the department response and run Guardrails when enabled."""
    try:
        checked = DepartmentOutput.model_validate_json(raw_output).model_dump()
    except ValidationError as exc:
        errors = [".".join(map(str, item["loc"])) + ": " + item["type"] for item in exc.errors()]
        raise OutputRejected(errors[:8]) from exc
    if not enabled:
        return checked, {"framework": "guardrails-ai", "status": "skipped", "passed": None,
                         "checks": ["pydantic_schema"]}
    # Instances are per-call, because Guard retains mutable validation history.
    structure = Guard(output_schema=DepartmentOutput.model_json_schema(), use_server=False)
    structure.configure(allow_metrics_collection=False)
    outcome = structure.parse(raw_output, num_reasks=0)
    if not outcome.validation_passed or not isinstance(outcome.validated_output, dict):
        raise OutputRejected(["输出必须符合部门 JSON schema，字段类型、长度和必填项须完整"])
    # Validate the actual Pydantic object as well: this enforces strict typing
    # even if an upstream JSON-schema coercion is introduced in the framework.
    policy = Guard(use_server=False).use(DepartmentPolicy(on_fail="noop"))
    policy.configure(allow_metrics_collection=False)
    result = policy.validate(json.dumps(checked, ensure_ascii=False), num_reasks=0,
                             metadata={"role": role, "require_research": require_research,
                                       "require_plan": require_plan, "require_cycle": require_cycle})
    if not result.validation_passed:
        errors = [item.validation_result.error_message for item in policy.history.last.iterations.last.validator_logs
                  if getattr(item.validation_result, "outcome", "") == "fail"]
        raise OutputRejected(errors or ["部门输出未通过业务规则校验"])
    return checked, {"framework": "guardrails-ai", "passed": True,
                     "checks": ["json_schema", "department_policy"], "require_research": require_research,
                     "require_plan": require_plan, "require_cycle": require_cycle}
