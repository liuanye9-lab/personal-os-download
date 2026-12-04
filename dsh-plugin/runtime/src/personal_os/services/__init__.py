"""Domain services behind the stable :class:`PersonalOS` facade."""

from .ammunition import AmmunitionService
from .base import BaseService, DomainError
from .balance_sheet import BalanceSheetService
from .capture import CaptureService
from .ceo_strategy import CeoStrategyService
from .daily import DailyGuoxueService
from .decisions import DecisionService
from .deletions import DeletionService
from .drill import DrillService
from .employees import EmployeeService
from .nodes import NodesService
from .project_assets import ProjectAssetService
from .skills import SkillService
from .taxonomy import TaxonomyService
from .trash import TrashService


class PersonalOS(ProjectAssetService, BalanceSheetService, CeoStrategyService, CaptureService, DrillService, NodesService, DailyGuoxueService, DecisionService, AmmunitionService, TrashService, DeletionService, EmployeeService, SkillService, TaxonomyService, BaseService):
    """Backward-compatible facade used by the API, CLI, and MCP server."""


__all__ = ["DomainError", "PersonalOS"]
