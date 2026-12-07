"""LangGraph orchestration for the market → approval → R&D workflow.

The graph deliberately keeps side effects in the FastAPI service. Nodes produce
structured decisions and replies; the service persists those results in
PostgreSQL. Langfuse observes every node when its keys are configured.
"""

from __future__ import annotations

import os
from datetime import date
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from .department_agents import MARKET_AGENT, RD_AGENT
from .observability import observe


class CompanyState(TypedDict, total=False):
    event: str
    announcement_id: str
    topic: str
    category: str
    constraints: str
    target_role: str
    owner_message: str
    approval: dict[str, Any]
    conversation: list[dict[str, str]]
    announcement_title: str
    announcement_context: dict[str, Any]
    research: dict[str, Any]
    announcement: dict[str, Any]
    rd_plan: dict[str, Any]
    response: str
    sources: list[dict[str, str]]
    agent_metadata: dict[str, Any]
    status: str


def _flush_langfuse() -> None:
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        return
    try:
        from langfuse import get_client
        get_client().flush()
    except Exception as exc:  # telemetry must never block business flow
        print(f"langfuse flush skipped: {exc}")


@observe(name="market-research-agent")
def market_research_node(state: CompanyState) -> CompanyState:
    topic = state.get("topic", "小团队可切入的赚钱机会")
    category = state.get("category", "综合")
    brief = MARKET_AGENT.answer(
        f"请先调研这个主题并给老板结论：{topic}",
        topic=topic,
        require_research=True,
    )
    research = {
        "topic": topic,
        "category": category,
        "scope": ["衣", "食", "住", "行", "产业服务", "企业效率"],
        **brief.metadata.get("research", {}),
        "method": "公开统计 + 竞品价格 + 购买触发点 + 付费试点门槛",
        "assumptions": state.get("constraints", "未提供额外约束"),
        "confidence": "待老板查看公告并要求补充证据",
        "sources": brief.sources,
        "public_search": brief.metadata,
        "initial_conclusion": brief.response,
    }
    return {"research": research, "sources": brief.sources, "agent_metadata": brief.metadata, "status": "researched"}


@observe(name="announcement-generator-agent")
def generate_announcement_node(state: CompanyState) -> CompanyState:
    research = state["research"]
    report_id = state.get("announcement_id") or f"MR-{date.today().strftime('%Y%m%d')}-DRAFT"
    announcement = {
        "id": report_id,
        "category": research.get("category", "综合"),
        "title": research.get("topic", "市场机会调研"),
        "summary": research.get("initial_conclusion", ""),
        "recommendation": research.get("recommendation") or "待老板审批",
        "research": research,
    }
    return {"announcement": announcement, "status": "announcement_ready"}


@observe(name="market-discussion-agent")
def market_discussion_node(state: CompanyState) -> CompanyState:
    message = state.get("owner_message", "")
    answer = MARKET_AGENT.answer(
        message,
        topic=state.get("announcement_title", ""),
        context=state.get("conversation", []),
        report=state.get("announcement_context", {}),
    )
    return {
        "response": answer.response,
        "sources": answer.sources,
        "agent_metadata": answer.metadata,
        "status": "waiting_for_owner",
    }


@observe(name="owner-approval-gate")
def owner_approval_node(state: CompanyState) -> CompanyState:
    approval = state.get("approval") or {}
    return {"status": "approved", "approval": approval}


@observe(name="rd-execution-agent")
def rd_execution_node(state: CompanyState) -> CompanyState:
    announcement_id = state.get("announcement_id", "")
    cycle_only = state.get("event") == "discussion_rd"
    answer = RD_AGENT.answer(
        state.get("owner_message", "老板已批准研发，请给出执行计划"),
        topic=state.get("announcement_title", ""),
        approval=state.get("approval"),
        context=state.get("conversation", []),
        report=state.get("announcement_context", {}),
        require_cycle=cycle_only,
    )
    plan = {
        "rd_id": "RD-" + announcement_id.removeprefix("MR-") if announcement_id else "RD-DRAFT",
        **answer.metadata,
        "guardrail": "讨论区只给出研发周期" if cycle_only else "拍板后给出研发周期、费用和 TDD；流程到此结束，不自动执行后续编码或上线",
    }
    if cycle_only:
        plan["tdd_markdown"] = ""
        plan["estimated_cost"] = ""
        plan["scope"] = ""
    else:
        stored = (state.get("approval") or {}).get("rd_plan") or {}
        if not str(plan.get("tdd_markdown") or "").strip() and isinstance(stored, dict) and str(stored.get("tdd_markdown") or "").strip():
            plan = {**stored, "rd_id": plan["rd_id"]}
    return {
        "rd_plan": plan,
        "response": answer.response,
        "sources": answer.sources,
        "agent_metadata": answer.metadata,
        "status": "cycle_ready" if cycle_only else "documents_ready",
    }


def _route(state: CompanyState) -> str:
    event = state.get("event")
    return {
        "market_research": "market_research",
        "discussion_market": "market_discussion",
        "owner_approval": "owner_approval",
        "discussion_rd": "rd_execution",
    }.get(event, "end")


def build_company_graph():
    graph = StateGraph(CompanyState)
    graph.add_node("market_research", market_research_node)
    graph.add_node("generate_announcement", generate_announcement_node)
    graph.add_node("market_discussion", market_discussion_node)
    graph.add_node("owner_approval", owner_approval_node)
    graph.add_node("rd_execution", rd_execution_node)
    graph.add_conditional_edges(
        START,
        _route,
        {
            "market_research": "market_research",
            "market_discussion": "market_discussion",
            "owner_approval": "owner_approval",
            "rd_execution": "rd_execution",
            "end": END,
        },
    )
    graph.add_edge("market_research", "generate_announcement")
    graph.add_edge("generate_announcement", END)
    graph.add_edge("market_discussion", END)
    graph.add_edge("owner_approval", "rd_execution")
    graph.add_edge("rd_execution", END)
    return graph.compile()


def run_agent_event(event: str, **payload: Any) -> dict[str, Any]:
    try:
        return build_company_graph().invoke({"event": event, **payload})
    finally:
        _flush_langfuse()

