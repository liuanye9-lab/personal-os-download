from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Body, Header

from .human_gate import require_human
from .providers import ProviderRouter
from .products import product_contract
from .subscriptions import discover_model_catalog, employee_bindings, set_employee_model_route


def create_ai_routes(service_getter: Callable) -> APIRouter:
    router = APIRouter()

    @router.get("/api/product")
    def product():
        return product_contract()

    @router.get("/api/ai/subscriptions")
    def subscriptions():
        return {**discover_model_catalog(), "bindings": employee_bindings(service_getter().db)}

    @router.patch("/api/ai/route")
    def change_route(payload: dict = Body(...), x_human_token: str = Header(default="", alias="X-Human-Token")):
        require_human(x_human_token, "切换员工模型路由")
        saved = set_employee_model_route(
            str(payload.get("employee", "")),
            provider=str(payload.get("provider", "")),
            model=str(payload.get("model", "")),
            dsh_provider=str(payload.get("dsh_provider", "")),
            dsh_model=str(payload.get("dsh_model", "")),
        )
        return {**saved, "binding": ProviderRouter(service_getter().db).binding(saved["employee"])}

    @router.post("/api/ai/ping")
    def ping(payload: dict = Body(...)):
        employee = str(payload.get("employee", "qingcheng"))
        result = ProviderRouter(service_getter().db).generate(
            employee,
            "这是 Personal OS 的真实模型连通性诊断。只回复 POS_AI_OK，不要调用任何工具。",
            timeout=min(600, max(1, int(payload.get("timeout", 120)))),
        )
        return {
            "state": "ok", "employee": employee, "provider": result["provider"],
            "route": result.get("route"), "model": result["model"],
            "latency_ms": result.get("latency_ms"), "fallback": result.get("fallback", False),
            "reply": result["text"][:300],
        }

    return router
