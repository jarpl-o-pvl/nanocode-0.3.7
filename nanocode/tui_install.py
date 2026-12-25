"""Interactive package install flow for the NanoCode TUI (public facade)."""

from __future__ import annotations

from .tui_install_core import (
    ANALYSIS_AGENT_COUNT,
    SEARCH_AGENT_COUNT,
    ExecPlan,
    FlowError,
    analyze_package,
    authenticate_sudo,
    build_plan,
    build_search_jobs,
    format_size,
    progress_panel,
    sudo_without_password,
)
from .tui_install_exec import InstallSession
from .tui_install_parse import classify_stream_error, explain_failure, parse_stream_progress

__all__ = [
    "ANALYSIS_AGENT_COUNT",
    "ExecPlan",
    "FlowError",
    "InstallSession",
    "SEARCH_AGENT_COUNT",
    "analyze_package",
    "authenticate_sudo",
    "build_plan",
    "build_search_jobs",
    "classify_stream_error",
    "explain_failure",
    "format_size",
    "parse_stream_progress",
    "progress_panel",
    "sudo_without_password",
]
