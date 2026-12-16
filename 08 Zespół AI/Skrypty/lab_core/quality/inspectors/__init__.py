"""lab_core.quality.inspectors - Rejestr wyspecjalizowanych inspektorów jakości
Standard: 100% Python Standard Library. Zero-Pip.
"""

from __future__ import annotations

from .assets import AssetsAndReferencesInspector
from .engine_purity import EnginePurityInspector
from .governance_style import GovernanceStyleInspector
from .inbox import InboxInspector
from .management import ManagementFilesInspector
from .notes_links import NotesAndLinksInspector
from .portability import PortabilityInspector
from .products import ProjectsAndProductsInspector
from .readmes import ReadmesInspector
from .rooms import RoomsInspector
from .skills import SkillsInspector
from .subagents import SubagentsPolicyInspector
from .test_coverage import TestCoverageInspector
from .workshop import WorkshopAndThoughtsInspector
from .zero_pip import ZeroPipInspector

__all__ = [
    "RoomsInspector",
    "ReadmesInspector",
    "ManagementFilesInspector",
    "InboxInspector",
    "NotesAndLinksInspector",
    "ProjectsAndProductsInspector",
    "WorkshopAndThoughtsInspector",
    "AssetsAndReferencesInspector",
    "SubagentsPolicyInspector",
    "GovernanceStyleInspector",
    "PortabilityInspector",
    "EnginePurityInspector",
    "SkillsInspector",
    "TestCoverageInspector",
    "ZeroPipInspector",
]
