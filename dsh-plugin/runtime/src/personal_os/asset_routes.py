from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Header

from .services import PersonalOS


def create_asset_routes(get_os: Callable[[], PersonalOS]) -> APIRouter:
    router = APIRouter(prefix="/api/assets")
    token = Header(default="", alias="X-Human-Token")

    @router.get("/balance-sheet")
    def balance_sheet() -> dict:
        return get_os().get_balance_sheet()

    @router.get("/project-assets")
    def project_assets() -> list[dict]:
        return get_os().list_project_assets()

    @router.post("/project-assets")
    def commit_project_asset(payload: dict, x_human_token: str = token) -> dict:
        return get_os().create_project_asset(payload, x_human_token)

    @router.post("/review-guide")
    def guide_project_review(payload: dict) -> dict:
        return get_os().guide_project_review(payload)

    @router.delete("/project-assets/{asset_id}")
    def delete_project_asset(asset_id: str, x_human_token: str = token) -> dict:
        return get_os().delete_project_asset(asset_id, x_human_token)

    @router.get("/trust-ledger")
    def trust_ledger(domain: str = "") -> list[dict]:
        return get_os().list_trust_ledger(domain)

    @router.delete("/trust-ledger/{ledger_id}")
    def delete_trust_ledger(ledger_id: str, x_human_token: str = token) -> dict:
        return get_os().delete_trust_ledger(ledger_id, x_human_token)

    return router
