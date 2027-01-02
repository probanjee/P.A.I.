"""Unattended presence-aware autonomous workflows (Research -> Draft -> Review -> Schedule/Hold)."""
from cognitive_engine.workflows.engine import AutonomousWorkflowEngine
from cognitive_engine.workflows.models import AutonomousWorkflowJob, ensure_workflow_tables
from cognitive_engine.workflows.presence import PresenceDetector, windows_idle_seconds

__all__ = [
    "AutonomousWorkflowEngine",
    "AutonomousWorkflowJob",
    "PresenceDetector",
    "ensure_workflow_tables",
    "windows_idle_seconds",
]
