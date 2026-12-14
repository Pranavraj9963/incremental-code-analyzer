"""End-to-end integration test executing Scenarios A through E via demo.py."""

from __future__ import annotations

from demo import run_e2e_demo


def test_end_to_end_scenarios_a_through_e() -> None:
    """All five assignment scenarios must succeed end-to-end with verified invariants."""
    summary = run_e2e_demo(interactive=False, cleanup_workspace=True)

    # Scenario A: all 6 files indexed on first run
    assert summary.scenario_a_indexed == 6
    assert summary.scenario_a_embed_calls == 6

    # Scenario B: modifying only calculator.py re-indexes 1 file and skips 5
    assert summary.scenario_b_reindexed == ["calculator.py"]
    assert len(summary.scenario_b_skipped) == 5
    assert summary.scenario_b_embed_calls == 1

    # Scenario C: all 3 seeded bugs detected with verified source evidence
    assert summary.scenario_c_bug_count == 3

    # Scenario D: isolated test suite passes all 11 tests and applies 3 fixes
    assert summary.scenario_d_passed_count == 11
    assert sorted(summary.scenario_d_applied_files) == [
        "calculator.py",
        "utils.py",
        "validator.py",
    ]

    # Scenario E: bad patch rejected and original SHA-256 hashes preserved
    assert summary.scenario_e_rejected is True
    assert summary.scenario_e_hashes_unchanged is True
