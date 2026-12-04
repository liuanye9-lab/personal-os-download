from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Body, Header

from .human_gate import HumanGateError
from .services import PersonalOS


def create_strategy_routes(service_factory: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/strategy", tags=["strategy"])

    @router.post("/review")
    def review(payload: dict = Body(default={}), x_human_token: str = Header(default="")):
        if not isinstance(payload, dict):
            raise HumanGateError("战略审视请求必须是 JSON 对象")
        return service_factory().review_strategy(payload, human_token=x_human_token)

    return router
