"""Separate market and R&D agents, backed by real model sessions."""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from .agent_runner import run_department


@dataclass
class AgentAnswer:
    role: str
    response: str
    sources: list[dict[str, str]]
    metadata: dict[str, Any]


class MarketDepartmentAgent:
    role = "市场部"

    def answer(self, question: str, *, topic: str = "", context: list[dict[str, str]] | None = None,
               report: dict[str, Any] | None = None, require_research: bool = False) -> AgentAnswer:
        result = run_department(self.role, json.dumps({
            "职责": "面向各行各业、社会需求及衣食住行寻找可以由研发部门开发软件赋能的真实付费机会。覆盖 2C（普通消费者）、2B（企业/机构）和 2G（政府及公共服务）场景；先确定痛点、现有做法和损失，再判断软件带来的节约或增收、购买决策者、采购/付费路径和付费理由。不能只描述行业宏观规模或推荐纯线下生意。直接回答老板当前问题，不能一律答能做。",
            "公告标题": topic, "公告内容": report or {}, "最近讨论": context or [], "老板问题": question,
            "调研要求": "若要求完整调研，填写 research 的购买者、消费人数及估算口径、市场、盈利与成本情景、竞品、风险、能不能做；明确属于 2C/2B/2G 哪种模式，以及谁实际付费、谁使用、谁决策。software_solution 写软件赋能方案（场景、最小功能、现有替代品、为什么愿意付费），development_feasibility 写研发可行性（数据获取、技术难点、集成依赖、最小可交付范围）。用来源说明真实需求，区分事实与盈利假设，不能保证赚钱。",
        }, ensure_ascii=False, default=str), require_research=require_research)
        return AgentAnswer(self.role, result["response"], result["sources"], {"research": result["research"], "executor": result.get("executor", "codex"), "guardrails": result["guardrails"]})


class RAndDDepartmentAgent:
    role = "研发部"

    def answer(self, question: str, *, topic: str = "", approval: dict[str, Any] | None = None,
               context: list[dict[str, str]] | None = None, report: dict[str, Any] | None = None,
               require_cycle: bool = False) -> AgentAnswer:
        task = (
            "老板在讨论区艾特研发部去做。只给出研发周期：plan.delivery_time 写清总工期和分段，response 以 @老板 开头并原样写上这段周期。费用、范围和 tdd_markdown 留空。"
            if require_cycle else
            "只有老板已经拍板且还没有正式方案时，才填写 plan：交付时间、研发费用（假设/人天/单价/外部成本）、范围、tdd_markdown（技术设计文档，TDD）。TDD 含架构、数据、API、关键流程、测试和风险。内容应针对当前产品。未拍板的普通提问留空正式方案。"
        )
        result = run_department(self.role, json.dumps({
            "职责": "回答老板关于当前公告产品的研发问题。讨论区艾特研发部去做时，直接给出研发周期。不能把公司公告系统的架构当成待研发产品的架构。",
            "公告标题": topic, "公告内容": report or {}, "老板拍板": approval or {}, "最近讨论": context or [], "老板问题": question,
            "本次输出": task,
            "边界": "讨论区任务只回复研发周期。拍板后的正式方案才写 TDD。不自动动工编码，也不执行任何后续动作。",
        }, ensure_ascii=False, default=str), require_plan=not require_cycle and bool(approval) and not (approval or {}).get("rd_plan"),
           require_cycle=require_cycle)
        plan = result["plan"]
        plan["sources"] = result["sources"]
        plan["guardrails"] = result["guardrails"]
        return AgentAnswer(self.role, result["response"], result["sources"], plan)


MARKET_AGENT = MarketDepartmentAgent()
RD_AGENT = RAndDDepartmentAgent()
