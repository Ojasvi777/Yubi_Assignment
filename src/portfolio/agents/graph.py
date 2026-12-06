"""LangGraph StateGraph orchestrating Strategist -> Risk -> Trader."""

from __future__ import annotations

from typing import Dict, List, TypedDict

import numpy as np
from langgraph.graph import END, START, StateGraph

from portfolio.agents.policies import (
    build_trader_orders,
    compute_risk_assessment,
    compute_strategist_targets,
)
from portfolio.config import SystemConfig
from portfolio.models import Client, Instrument, Order, SoftLimitAlert


class DailyAgentState(TypedDict):
    day: int
    clients: List[Client]
    rebalance_client_ids: List[str]
    instruments: Dict[str, Instrument]
    tickers: List[str]
    prices_cents: Dict[str, int]
    price_history_cents: np.ndarray
    config: SystemConfig
    targets_by_client: Dict[str, Dict[str, float]]
    alerts_by_client: Dict[str, List[SoftLimitAlert]]
    var_by_client: Dict[str, float]
    proposed_orders: List[Order]


def strategist_node(state: DailyAgentState) -> Dict[str, object]:
    targets: Dict[str, Dict[str, float]] = {}
    for client in state["clients"]:
        targets[client.client_id] = compute_strategist_targets(
            client=client,
            instruments=state["instruments"],
            tickers=state["tickers"],
            price_history_cents=state["price_history_cents"],
            cfg=state["config"],
            day=state["day"],
        )
    return {"targets_by_client": targets}


def risk_node(state: DailyAgentState) -> Dict[str, object]:
    alerts_map: Dict[str, List[SoftLimitAlert]] = {}
    var_map: Dict[str, float] = {}
    for client in state["clients"]:
        alerts, est_var = compute_risk_assessment(
            client=client,
            instruments=state["instruments"],
            prices_cents=state["prices_cents"],
            price_history_cents=state["price_history_cents"],
            tickers=state["tickers"],
            cfg=state["config"],
            day=state["day"],
        )
        alerts_map[client.client_id] = alerts
        var_map[client.client_id] = est_var
    return {"alerts_by_client": alerts_map, "var_by_client": var_map}


def trader_node(state: DailyAgentState) -> Dict[str, object]:
    orders: List[Order] = []
    rebal_set = set(state["rebalance_client_ids"])
    for client in state["clients"]:
        cid = client.client_id
        client_orders = build_trader_orders(
            client=client,
            target_weights=state["targets_by_client"].get(cid, {}),
            alerts=state["alerts_by_client"].get(cid, []),
            instruments=state["instruments"],
            prices_cents=state["prices_cents"],
            cfg=state["config"],
            day=state["day"],
            rebalance_due=(cid in rebal_set),
        )
        orders.extend(client_orders)
    return {"proposed_orders": orders}


def build_agent_graph():
    """Compile the Strategist -> Risk -> Trader LangGraph workflow."""
    graph = StateGraph(DailyAgentState)
    graph.add_node("strategist", strategist_node)
    graph.add_node("risk", risk_node)
    graph.add_node("trader", trader_node)
    graph.add_edge(START, "strategist")
    graph.add_edge("strategist", "risk")
    graph.add_edge("risk", "trader")
    graph.add_edge("trader", END)
    return graph.compile()


class AgentCoordinator:
    """Facade wrapping the compiled LangGraph agent pipeline."""

    def __init__(self, config: SystemConfig) -> None:
        self.config = config
        self.graph = build_agent_graph()

    def run_day(
        self,
        *,
        day: int,
        clients: List[Client],
        rebalance_client_ids: List[str],
        instruments: Dict[str, Instrument],
        tickers: List[str],
        prices_cents: Dict[str, int],
        price_history_cents: np.ndarray,
    ) -> tuple[List[Order], Dict[str, List[SoftLimitAlert]]]:
        result = self.graph.invoke(
            {
                "day": day,
                "clients": clients,
                "rebalance_client_ids": rebalance_client_ids,
                "instruments": instruments,
                "tickers": tickers,
                "prices_cents": prices_cents,
                "price_history_cents": price_history_cents,
                "config": self.config,
                "targets_by_client": {},
                "alerts_by_client": {},
                "var_by_client": {},
                "proposed_orders": [],
            }
        )
        return result["proposed_orders"], result["alerts_by_client"]
