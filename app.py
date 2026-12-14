"""Streamlit frontend for the AI-Powered Incremental Code Analysis & Bug Fixing System."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from ui.components import inject_light_css
from ui.sections import (
    render_activity_logs_section,
    render_bug_detection_section,
    render_dependency_section,
    render_hashing_section,
    render_incremental_indexing_section,
    render_overview,
    render_patch_approval_section,
    render_patch_generation_section,
    render_repository_explorer,
    render_test_execution_section,
)
from ui.state import (
    MASTER_SYNTHETIC_REPO,
    get_backend_services,
    init_session_state,
    log_activity,
    reset_safe_demo_workspace,
    reset_workflow_results,
)

st.set_page_config(
    page_title="Incremental Code Analyzer & Auto-Fixer",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)


def main() -> None:
    """Render sidebar navigation, workspace selector, and active dashboard section."""
    inject_light_css()
    init_session_state()

    with st.sidebar:
        st.title("Code Analyzer AI")
        st.caption("Incremental RAG + AST + Safe Sandbox")

        section = st.radio(
            "Navigation",
            [
                "Dashboard Overview",
                "Repository Explorer",
                "SHA-256 Hashing",
                "Incremental Indexing",
                "Dependency Analysis",
                "Bug Detection",
                "AI Patch Generation",
                "Test Execution",
                "Patch Approval & Rollback",
                "Activity Logs",
            ],
        )

        st.divider()
        st.subheader("Workspace Settings")
        mode = st.radio(
            "Target Repository Mode",
            ["Safe Demo Copy (Recommended)", "Custom Repository Path"],
            index=0 if st.session_state["workspace_mode"].startswith("Safe") else 1,
        )
        if mode != st.session_state["workspace_mode"]:
            st.session_state["workspace_mode"] = mode
            if mode.startswith("Safe"):
                demo_repo = reset_safe_demo_workspace()
                st.session_state["active_repo_path"] = str(demo_repo)
            else:
                st.session_state["active_repo_path"] = str(MASTER_SYNTHETIC_REPO)
                reset_workflow_results(clear_index=True)
                log_activity(f"Switched to custom repository path: {MASTER_SYNTHETIC_REPO}")
            st.rerun()

        if mode == "Custom Repository Path":
            custom_input = st.text_input("Repository Path", value=st.session_state["active_repo_path"])
            if st.button("Load Path", use_container_width=True):
                candidate = Path(custom_input).expanduser().resolve()
                if candidate.is_dir():
                    st.session_state["active_repo_path"] = str(candidate)
                    reset_workflow_results(clear_index=True)
                    log_activity(f"Loaded custom repository: {candidate}")
                    st.rerun()
                else:
                    st.error(f"Directory not found: {candidate}")
        else:
            if st.button("Reset Demo Workspace", use_container_width=True):
                demo_repo = reset_safe_demo_workspace()
                st.session_state["active_repo_path"] = str(demo_repo)
                st.rerun()

        st.caption(f"Active repo:\n`{st.session_state['active_repo_path']}`")

        with st.expander("Recent Activity Logs", expanded=False):
            recent = st.session_state.get("activity_logs", [])[-8:]
            st.code("\n".join(recent) if recent else "(no events yet)", language="text")

    active_repo = Path(st.session_state["active_repo_path"])
    if not active_repo.is_dir():
        st.error(f"Active repository path does not exist: {active_repo}")
        return

    services = get_backend_services(active_repo)

    dispatch = {
        "Dashboard Overview": lambda: render_overview(services),
        "Repository Explorer": lambda: render_repository_explorer(services),
        "SHA-256 Hashing": lambda: render_hashing_section(services),
        "Incremental Indexing": lambda: render_incremental_indexing_section(services),
        "Dependency Analysis": lambda: render_dependency_section(services),
        "Bug Detection": lambda: render_bug_detection_section(services),
        "AI Patch Generation": lambda: render_patch_generation_section(services),
        "Test Execution": lambda: render_test_execution_section(services),
        "Patch Approval & Rollback": lambda: render_patch_approval_section(services),
        "Activity Logs": render_activity_logs_section,
    }
    dispatch[section]()


if __name__ == "__main__":
    main()
