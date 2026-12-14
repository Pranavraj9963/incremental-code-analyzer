"""Automated Streamlit AppTest suite verifying all UI sections and backend wiring."""

from __future__ import annotations

from streamlit.testing.v1 import AppTest


def _click_button_by_label(at: AppTest, label: str) -> None:
    """Find a Streamlit button matching label, click it, and run the app."""
    matches = [btn for btn in at.button if btn.label == label]
    assert matches, f"Button {label!r} not found; available={[b.label for b in at.button]}"
    matches[0].click().run(timeout=30)


def test_streamlit_end_to_end_workflow() -> None:
    """Walk through all 10 sidebar sections using real backend calls via AppTest."""
    at = AppTest.from_file("app.py", default_timeout=30)
    at.run()
    assert not at.exception

    # Reset safe demo workspace so test starts from a deterministic clean state.
    _click_button_by_label(at, "Reset Demo Workspace")
    assert not at.exception

    nav_radio = at.sidebar.radio[0]

    # 1. Dashboard Overview
    assert at.header[0].value == "Dashboard Overview"
    assert len(at.metric) == 8

    # 2. Repository Explorer
    nav_radio.set_value("Repository Explorer").run()
    assert not at.exception
    assert at.header[0].value == "Repository Explorer"

    # 3. SHA-256 Hashing: Scan Repository
    nav_radio.set_value("SHA-256 Hashing").run()
    _click_button_by_label(at, "Scan Repository")
    assert not at.exception
    assert at.session_state["last_change_set"].total_scanned == 6

    # 4. Incremental Indexing: Run 1 (6 indexed) -> Simulate Edit -> Run 2 (1 re-indexed, 5 skipped)
    nav_radio.set_value("Incremental Indexing").run()
    _click_button_by_label(at, "Run Incremental Indexing")
    assert not at.exception
    r1 = at.session_state["last_index_report"]
    assert len(r1.reindexed_files) == 6
    assert r1.embed_calls_delta == 6

    nav_radio.set_value("SHA-256 Hashing").run()
    _click_button_by_label(at, "Simulate Edit to calculator.py (Demo)")
    _click_button_by_label(at, "Scan Repository")
    assert at.session_state["last_change_set"].modified == ["calculator.py"]

    nav_radio.set_value("Incremental Indexing").run()
    _click_button_by_label(at, "Run Incremental Indexing")
    assert not at.exception
    r2 = at.session_state["last_index_report"]
    assert r2.reindexed_files == ["calculator.py"]
    assert len(r2.skipped_files) == 5
    assert r2.embed_calls_delta == 1

    # 5. Dependency Analysis
    nav_radio.set_value("Dependency Analysis").run()
    assert not at.exception
    impact = at.session_state["last_impact_report"]
    assert "main.py" in impact.direct_dependents
    assert "tests/test_calculator.py" in impact.related_tests

    # 6. Bug Detection
    nav_radio.set_value("Bug Detection").run()
    _click_button_by_label(at, "Analyze Repository")
    assert not at.exception
    bugs = at.session_state["last_bug_reports"]
    assert len(bugs) == 3

    # 7. AI Patch Generation -> Faulty Patch rejection test first
    nav_radio.set_value("AI Patch Generation").run()
    _click_button_by_label(at, "Load Faulty Patch (Rejection Demo)")
    assert not at.exception

    nav_radio.set_value("Test Execution").run()
    _click_button_by_label(at, "Run Tests")
    assert not at.exception
    assert at.session_state["last_evaluation"].is_validated is False

    nav_radio.set_value("Patch Approval & Rollback").run()
    approve_btn = [b for b in at.button if b.label == "Approve Patch"][0]
    assert approve_btn.disabled is True  # Hard-blocked when tests fail!

    # Now generate valid patches -> Run Tests (11 passed) -> Approve -> Rollback
    nav_radio.set_value("AI Patch Generation").run()
    _click_button_by_label(at, "Generate Patch")
    assert not at.exception
    assert len(at.session_state["last_patches"]) == 3

    nav_radio.set_value("Test Execution").run()
    _click_button_by_label(at, "Run Tests")
    assert not at.exception
    eval_ok = at.session_state["last_evaluation"]
    assert eval_ok.is_validated is True
    assert eval_ok.test_result.passed_count == 11

    nav_radio.set_value("Patch Approval & Rollback").run()
    _click_button_by_label(at, "Approve Patch")
    assert not at.exception
    assert at.session_state["last_apply_result"].applied is True

    _click_button_by_label(at, "Rollback")
    assert not at.exception
    assert at.session_state["approval_status"] == "Rolled Back"

    # 10. Activity Logs
    nav_radio.set_value("Activity Logs").run()
    assert not at.exception
    assert len(at.session_state["activity_logs"]) >= 6

    # Clean up demo workspace state after test
    _click_button_by_label(at, "Reset Demo Workspace")
