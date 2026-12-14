"""Modular Streamlit page renderers wired directly to backend services."""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

import streamlit as st

from patching import ProposedPatch
from ui.components import (
    render_dependency_svg,
    render_highlighted_code,
    render_workflow_pipeline,
    status_badge_html,
)
from ui.state import compute_stage_statuses, log_activity


def _extract_pytest_cases(stdout: str) -> list[tuple[str, str]]:
    """Parse individual pytest test node names and statuses from verbose pytest stdout."""
    cases: list[tuple[str, str]] = []
    pattern = re.compile(r"^(tests/[^\s]+::[^\s]+)\s+(PASSED|FAILED|ERROR|SKIPPED)\b")
    for line in stdout.splitlines():
        match = pattern.match(line.strip())
        if match:
            cases.append((match.group(1), match.group(2)))
    return cases


def _build_faulty_calculator_patch(repo_path: Path) -> ProposedPatch:
    """Create an intentionally wrong fix (returns 0.0 on zero division) to test rejection."""
    calc_path = repo_path / "calculator.py"
    lines = calc_path.read_text(encoding="utf-8").splitlines()
    target_idx = next((i for i, ln in enumerate(lines) if ln.strip() == "return a / b"), 8)
    updated = list(lines)
    updated[target_idx : target_idx + 1] = [
        "    if b == 0:",
        "        return 0.0  # Faulty fix: tests expect ValueError",
        "    return a / b",
    ]
    diff_lines = list(
        difflib.unified_diff(
            lines,
            updated,
            fromfile="a/calculator.py",
            tofile="b/calculator.py",
            lineterm="",
        )
    )
    return ProposedPatch(
        file_path="calculator.py",
        bug_type="Division by zero (Intentionally Faulty Patch)",
        unified_diff="\n".join(diff_lines) + "\n",
        original_code="    return a / b",
        proposed_code="    if b == 0:\n        return 0.0  # Faulty fix: tests expect ValueError\n    return a / b",
        changed_lines=["+    if b == 0:", "+        return 0.0  # Faulty fix: tests expect ValueError"],
        explanation="Intentionally returns 0.0 instead of raising ValueError so you can verify sandbox rejection.",
    )


def render_overview(services: dict[str, Any]) -> None:
    """Section 3: Dashboard Overview with live metrics and 7-stage workflow pipeline."""
    st.header("Dashboard Overview")
    st.caption("Live telemetry aggregated directly from your backend modules (no simulated data).")

    hash_manager = services["hash_manager"]
    vector_store = services["vector_store"]

    discovered_files = hash_manager.discover_files()
    manifest = hash_manager.load_manifest()
    change_set = st.session_state.get("last_change_set")
    bug_reports = st.session_state.get("last_bug_reports")
    patches = st.session_state.get("last_patches")
    evaluation = st.session_state.get("last_evaluation")

    changed_count = (
        len(change_set.added) + len(change_set.modified)
        if change_set is not None
        else 0
    )
    unchanged_count = len(change_set.unchanged) if change_set is not None else 0
    tests_passed = evaluation.test_result.passed_count if evaluation and evaluation.test_result else 0
    tests_failed = evaluation.test_result.failed_count if evaluation and evaluation.test_result else 0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Python Files", len(discovered_files))
    c2.metric("Total Indexed Files", len(manifest), help=f"{vector_store.count()} chunks in ChromaDB")
    c3.metric("Changed Files", changed_count if change_set is not None else "Not scanned")
    c4.metric("Unchanged Files", unchanged_count if change_set is not None else "Not scanned")

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Bugs Detected", len(bug_reports) if bug_reports is not None else "Not analyzed")
    c6.metric("Patches Generated", len(patches) if patches is not None else 0)
    c7.metric("Tests Passed", tests_passed if evaluation is not None else "Not run")
    c8.metric("Tests Failed", tests_failed if evaluation is not None else "Not run")

    st.subheader("System Workflow Status")
    render_workflow_pipeline(compute_stage_statuses())

    with st.expander("How to Demonstrate the System Live", expanded=True):
        st.markdown(
            """
            1. Go to **SHA-256 Hashing** and click **Scan Repository** to fingerprint all files.
            2. Go to **Incremental Indexing** and click **Run Incremental Indexing** (Run 1 embeds all files).
            3. Use **Simulate Edit to calculator.py** (or edit a file on disk) and run **Incremental Indexing** again to prove only `calculator.py` re-indexes while others are **Skipped**.
            4. Inspect **Dependency Analysis** to see affected callers & related tests without re-indexing them.
            5. Run **Bug Detection**, **AI Patch Generation**, **Test Execution** (isolated sandbox), and **Patch Approval & Rollback**.
            """
        )


def render_repository_explorer(services: dict[str, Any]) -> None:
    """Section 4: Repository Explorer listing tracked files and source code."""
    st.header("Repository Explorer")
    hash_manager = services["hash_manager"]
    repo_path = Path(services["repo_path"])
    manifest = hash_manager.load_manifest()
    change_set = st.session_state.get("last_change_set")

    files = hash_manager.discover_files()
    if not files:
        st.warning("No Python files found in the active repository.")
        return

    rows: list[dict[str, str]] = []
    rel_paths: list[str] = []
    for abs_path in files:
        rel_path = abs_path.relative_to(repo_path).as_posix()
        rel_paths.append(rel_path)

        index_status = manifest[rel_path].indexing_status if rel_path in manifest else "not indexed"
        if change_set is None:
            change_label = "Not scanned yet"
        elif rel_path in change_set.added:
            change_label = "NEW FILE"
        elif rel_path in change_set.modified:
            change_label = "CHANGED"
        else:
            change_label = "UNCHANGED"

        rows.append(
            {
                "File Name": abs_path.name,
                "Relative Path": rel_path,
                "Index Status": index_status,
                "Last Detected Change": change_label,
                "Size (bytes)": str(abs_path.stat().st_size),
            }
        )

    st.dataframe(rows, use_container_width=True, hide_index=True)

    selected = st.selectbox("Select a Python file to view source code", rel_paths)
    if selected:
        source_text = (repo_path / selected).read_text(encoding="utf-8")
        st.caption(f"Viewing `{selected}` ({len(source_text.splitlines())} lines)")
        st.code(source_text, language="python", line_numbers=True)


def render_hashing_section(services: dict[str, Any]) -> None:
    """Section 5: SHA-256 Hashing and visual change comparison."""
    st.header("SHA-256 File Hashing")
    st.caption(
        "Compares stored SHA-256 digests against current file bytes on disk "
        "(ignoring `__pycache__`, `.git`, `.venv`, and compiled `.pyc` files)."
    )

    hash_manager = services["hash_manager"]
    repo_path = Path(services["repo_path"])

    col_btn1, col_btn2 = st.columns([1, 1])
    if col_btn1.button("Scan Repository", type="primary", use_container_width=True):
        with st.spinner("Computing SHA-256 hashes..."):
            prev_manifest = hash_manager.load_manifest()
            change_set = hash_manager.detect_changes()
            st.session_state["previous_manifest_snapshot"] = prev_manifest
            st.session_state["last_change_set"] = change_set
            log_activity(
                f"Repository scanned: {change_set.total_scanned} files "
                f"(new={len(change_set.added)}, changed={len(change_set.modified)}, "
                f"unchanged={len(change_set.unchanged)}, deleted={len(change_set.deleted)})."
            )
            for mod_file in change_set.modified:
                log_activity(f"{mod_file} changed (SHA-256 mismatch).")

    if st.session_state.get("workspace_mode") == "Safe Demo Copy (Recommended)":
        if col_btn2.button("Simulate Edit to calculator.py (Demo)", use_container_width=True):
            calc_path = repo_path / "calculator.py"
            current = calc_path.read_text(encoding="utf-8")
            calc_path.write_text(current + "\n# Demo comment edit for incremental test\n", encoding="utf-8")
            log_activity("Simulated comment edit in calculator.py (safe demo copy).")
            st.info("Added a comment line to `calculator.py`. Click **Scan Repository** or **Run Incremental Indexing** to see the hash change.")

    change_set = st.session_state.get("last_change_set")
    prev_manifest = st.session_state.get("previous_manifest_snapshot") or hash_manager.load_manifest()

    if change_set is None:
        st.info("Click **Scan Repository** to compute live SHA-256 hashes.")
        return

    all_paths = sorted(set(prev_manifest.keys()) | set(change_set.current_records.keys()))
    rows: list[dict[str, str]] = []
    for rel_path in all_paths:
        prev_hash = prev_manifest[rel_path].sha256[:16] + "..." if rel_path in prev_manifest else "—"
        curr_hash = (
            change_set.current_records[rel_path].sha256[:16] + "..."
            if rel_path in change_set.current_records
            else "—"
        )
        if rel_path in change_set.added:
            status = "NEW FILE"
            cmp_text = "No previous hash -> needs initial indexing"
        elif rel_path in change_set.modified:
            status = "CHANGED"
            cmp_text = "Previous != Current -> must re-index"
        elif rel_path in change_set.deleted:
            status = "DELETED FILE"
            cmp_text = "Missing on disk -> prune from ChromaDB"
        else:
            status = "UNCHANGED"
            cmp_text = "Previous == Current -> skip re-embedding"

        rows.append(
            {
                "File Name": rel_path,
                "Previous SHA-256": prev_hash,
                "Current SHA-256": curr_hash,
                "Comparison Result": cmp_text,
                "Status": status,
                "Changed?": "Yes" if status in {"NEW FILE", "CHANGED", "DELETED FILE"} else "No",
            }
        )

    st.dataframe(rows, use_container_width=True, hide_index=True)

    with st.expander("Visual Hash Comparison Breakdown"):
        for row in rows:
            st.markdown(
                f"{status_badge_html(row['Status'])} &nbsp; **`{row['File Name']}`** — "
                f"`prev={row['Previous SHA-256']}` vs `curr={row['Current SHA-256']}` ({row['Comparison Result']})",
                unsafe_allow_html=True,
            )


def render_incremental_indexing_section(services: dict[str, Any]) -> None:
    """Section 6: Incremental ChromaDB Indexing dashboard."""
    st.header("Incremental Indexing (ChromaDB)")
    st.caption(
        "Re-embeds ONLY newly added or modified files, prunes deleted files, and skips unchanged files."
    )

    indexer = services["incremental_indexer"]
    hash_manager = services["hash_manager"]

    if st.button("Run Incremental Indexing", type="primary"):
        with st.spinner("Running SHA-256 diff & incremental ChromaDB sync..."):
            prev_manifest = hash_manager.load_manifest()
            change_set = hash_manager.detect_changes()
            report = indexer.index_repository()
            st.session_state["previous_manifest_snapshot"] = prev_manifest
            st.session_state["last_change_set"] = change_set
            st.session_state["last_index_report"] = report
            log_activity(
                f"Incremental indexing complete: scanned={report.total_scanned}, "
                f"indexed={len(report.reindexed_files)}, skipped={len(report.skipped_files)}, "
                f"deleted={len(report.deleted_files)}, embed_calls={report.embed_calls_delta}."
            )

    report = st.session_state.get("last_index_report")
    if report is None:
        st.info("Click **Run Incremental Indexing** to index the repository into ChromaDB.")
        return

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Files Scanned", report.total_scanned)
    m2.metric("Newly Indexed", len(report.added_files))
    m3.metric("Re-indexed", len(report.modified_files))
    m4.metric("Skipped", len(report.skipped_files))
    m5.metric("Deleted", len(report.deleted_files))
    m6.metric("Embedding Calls", report.embed_calls_delta)

    if report.embed_calls_delta == 0 and report.total_scanned > 0:
        st.success("Zero embedding calls executed — every file was unchanged and skipped!")
    elif report.skipped_files:
        st.success(
            f"Proof: Only {report.reindexed_files} triggered embeddings "
            f"({report.embed_calls_delta} embed call(s)); {len(report.skipped_files)} unchanged file(s) skipped."
        )

    table_rows = [
        {"File Name": file_path, "Indexing Status": status}
        for file_path, status in report.file_statuses.items()
    ]
    st.dataframe(table_rows, use_container_width=True, hide_index=True)

    st.caption(
        f"ChromaDB collection currently holds **{report.total_chunks_in_store}** verified code chunks "
        f"(+{report.chunks_indexed} upserted, -{report.chunks_deleted} pruned in this run)."
    )


def render_dependency_section(services: dict[str, Any]) -> None:
    """Section 7: AST Dependency Analysis & Visual Graph."""
    st.header("Dependency Analysis & Impact Graph")
    st.caption(
        "Traces Python AST imports to distinguish changed files (re-indexed) from affected dependents & tests (NOT re-indexed)."
    )

    analyzer = services["dependency_analyzer"]
    hash_manager = services["hash_manager"]
    repo_path = Path(services["repo_path"])

    analyzer.build_graph()
    tracked_files = [p.relative_to(repo_path).as_posix() for p in hash_manager.discover_files()]
    if not tracked_files:
        st.warning("No Python files available for dependency analysis.")
        return

    change_set = st.session_state.get("last_change_set")
    default_idx = 0
    if change_set and change_set.files_to_index and change_set.files_to_index[0] in tracked_files:
        default_idx = tracked_files.index(change_set.files_to_index[0])
    elif "calculator.py" in tracked_files:
        default_idx = tracked_files.index("calculator.py")

    selected_file = st.selectbox("Select a changed file to inspect blast radius", tracked_files, index=default_idx)
    impact = analyzer.analyze_impact([selected_file])
    st.session_state["last_impact_report"] = impact

    direct_imports = sorted(analyzer.forward_graph.get(selected_file, set()))

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Direct Imports (Out)", len(direct_imports))
    c2.metric("Direct Dependents (In)", len(impact.direct_dependents))
    c3.metric("Indirect Dependents", len(impact.indirect_dependents))
    c4.metric("Related Test Files", len(impact.related_tests))

    st.subheader("Visual Impact Graph")
    render_dependency_svg(selected_file, impact)

    col_left, col_right = st.columns(2)
    with col_left:
        st.markdown("**Direct Dependencies (`selected` imports):**")
        st.write(direct_imports or ["None"])
        st.markdown("**Direct & Indirect Dependents (callers):**")
        st.write(impact.direct_dependents + impact.indirect_dependents or ["None"])
    with col_right:
        st.markdown("**Related Test Files:**")
        st.write(impact.related_tests or ["None"])
        st.markdown("**Affected Files Breakdown:**")
        for item in impact.affected_files:
            st.markdown(f"- `{item.file_path}` (`{item.relationship}`): {item.reason}")


def render_bug_detection_section(services: dict[str, Any]) -> None:
    """Section 8: RAG-Grounded Bug Detection with verified line highlighting."""
    st.header("Bug Detection (Verified File & Line Evidence)")
    st.caption(
        "Retrieves indexed chunks from ChromaDB and verifies every bug path, line number, and code snippet against disk."
    )

    vector_store = services["vector_store"]
    bug_detector = services["bug_detector"]
    patch_generator = services["patch_generator"]
    repo_path = Path(services["repo_path"])

    if st.button("Analyze Repository", type="primary"):
        if vector_store.count() == 0:
            st.warning("ChromaDB index is empty. Run **Incremental Indexing** first so RAG retrieval has indexed chunks.")
        else:
            with st.spinner("Retrieving chunks from ChromaDB & verifying bug evidence..."):
                reports = bug_detector.detect_bugs()
                st.session_state["last_bug_reports"] = reports
                st.session_state["last_patches"] = None
                st.session_state["last_patch_validations"] = None
                st.session_state["last_evaluation"] = None
                for rep in reports:
                    log_activity(f"Bug detected at {rep.file_path}:{rep.start_line} ({rep.bug_type}).")
                if not reports:
                    log_activity("Repository analyzed: 0 bugs detected.")

    reports = st.session_state.get("last_bug_reports")
    if reports is None:
        st.info("Click **Analyze Repository** after indexing to detect verified bugs.")
        return

    if not reports:
        st.success("No bugs detected in the indexed repository!")
        return

    summary_rows = [
        {
            "Bug Type": r.bug_type,
            "Severity": r.severity,
            "File": r.file_path,
            "Line": f"{r.start_line}" if r.start_line == r.end_line else f"{r.start_line}-{r.end_line}",
            "Reason": r.reason,
        }
        for r in reports
    ]
    st.dataframe(summary_rows, use_container_width=True, hide_index=True)

    labels = [f"[{r.severity}] {r.bug_type} — {r.file_path}:{r.start_line}" for r in reports]
    selected_idx = st.selectbox("Select a verified bug to inspect source evidence", range(len(labels)), format_func=lambda i: labels[i])
    selected_bug = reports[selected_idx]

    suggested_preview = patch_generator.generate_patch(selected_bug)

    col_info, col_fix = st.columns(2)
    with col_info:
        st.markdown(f"**Bug Type:** {selected_bug.bug_type}")
        st.markdown(f"**Severity:** {selected_bug.severity}")
        st.markdown(f"**File & Line:** `{selected_bug.file_path}` (Line `{selected_bug.start_line}`)")
        st.markdown(f"**Explanation:** {selected_bug.reason}")
        st.markdown("**Problematic Source Code (Verified on Disk):**")
        st.code(selected_bug.evidence.problematic_code, language="python")
    with col_fix:
        st.markdown("**Suggested Fix Preview:**")
        st.code(suggested_preview.proposed_code, language="python")
        st.caption(suggested_preview.explanation)

    st.subheader(f"Source Context (`{selected_bug.file_path}`, Line {selected_bug.start_line} Highlighted)")
    full_source = (repo_path / selected_bug.file_path).read_text(encoding="utf-8")
    render_highlighted_code(full_source, selected_bug.start_line, selected_bug.end_line)


def render_patch_generation_section(services: dict[str, Any]) -> None:
    """Section 9: AI Patch Generation & Pre-Apply Validation."""
    st.header("AI Patch Generation & Validation")
    st.caption(
        "Generates minimal unified Git diffs and validates syntax, safety, and symbol preservation in memory—never editing original files."
    )

    patch_generator = services["patch_generator"]
    patch_validator = services["patch_validator"]
    repo_path = Path(services["repo_path"])
    reports = st.session_state.get("last_bug_reports")

    col1, col2 = st.columns(2)
    if col1.button("Generate Patch", type="primary", use_container_width=True):
        if not reports:
            st.warning("No verified bugs available yet. Run **Bug Detection -> Analyze Repository** first.")
        else:
            with st.spinner("Generating and validating unified Git diffs..."):
                patches = [patch_generator.generate_patch(r) for r in reports]
                validations = [patch_validator.validate_patch(p) for p in patches]
                st.session_state["last_patches"] = patches
                st.session_state["last_patch_validations"] = validations
                st.session_state["last_evaluation"] = None
                st.session_state["is_faulty_patch_mode"] = False
                log_activity(f"Generated and validated {len(patches)} patch(es) in memory.")

    if col2.button("Load Faulty Patch (Rejection Demo)", use_container_width=True):
        bad_patch = _build_faulty_calculator_patch(repo_path)
        bad_validation = patch_validator.validate_patch(bad_patch)
        st.session_state["last_patches"] = [bad_patch]
        st.session_state["last_patch_validations"] = [bad_validation]
        st.session_state["last_evaluation"] = None
        st.session_state["is_faulty_patch_mode"] = True
        log_activity("Loaded intentionally faulty calculator.py patch for rejection testing.")

    patches = st.session_state.get("last_patches")
    validations = st.session_state.get("last_patch_validations")
    if not patches:
        st.info("Click **Generate Patch** to build unified Git diffs for detected bugs.")
        return

    for idx, (patch, validation) in enumerate(zip(patches, validations or []), start=1):
        with st.expander(f"Patch {idx}: {patch.file_path} — {patch.bug_type}", expanded=True):
            status_lbl = "VALIDATED" if validation.is_valid else "REJECTED"
            st.markdown(
                f"Static Validation: {status_badge_html(status_lbl)} &nbsp; | &nbsp; **Explanation:** {patch.explanation}",
                unsafe_allow_html=True,
            )
            if validation.errors:
                st.error("; ".join(validation.errors))

            c_orig, c_prop = st.columns(2)
            with c_orig:
                st.markdown("**Original Code**")
                st.code(patch.original_code, language="python")
            with c_prop:
                st.markdown("**Proposed Code**")
                st.code(patch.proposed_code, language="python")

            st.markdown("**Changed Lines**")
            st.code("\n".join(patch.changed_lines), language="diff")

            st.markdown("**Unified Git Diff**")
            st.code(patch.unified_diff, language="diff")


def render_test_execution_section(services: dict[str, Any]) -> None:
    """Section 10: Isolated Sandbox Test Execution."""
    st.header("Isolated Test Execution (Sandbox)")
    st.caption(
        "Applies proposed patches inside a disposable temporary repository copy and runs `pytest` with timeouts and secret stripping."
    )

    patch_applier = services["patch_applier"]
    patches = st.session_state.get("last_patches")

    if st.button("Run Tests", type="primary"):
        if not patches:
            st.warning("No proposed patches to test. Generate a patch first in **AI Patch Generation**.")
        else:
            with st.spinner("Creating temporary sandbox, applying patch, and running pytest..."):
                evaluation = patch_applier.evaluate_patches(patches)
                st.session_state["last_evaluation"] = evaluation
                st.session_state["last_apply_result"] = None
                st.session_state["approval_status"] = None
                res = evaluation.test_result
                if res:
                    st.session_state["last_test_stdout_cases"] = _extract_pytest_cases(res.stdout)
                    log_activity(
                        f"Isolated tests executed: passed={res.passed_count}, "
                        f"failed={res.failed_count}, exit_code={res.exit_code}, "
                        f"duration={res.duration_seconds:.2f}s."
                    )
                else:
                    log_activity("Patch rejected during static validation before sandbox test run.")

    evaluation = st.session_state.get("last_evaluation")
    if evaluation is None:
        st.info("Click **Run Tests** to validate your generated patches inside `IsolatedSandbox`.")
        return

    res = evaluation.test_result
    ws_status = "Discarded cleanly after run" if evaluation.sandbox_discarded else "Active"
    patch_sandbox_status = "Applied in temporary sandbox" if res is not None else "Static validation failed"
    exec_status = "PASSED" if evaluation.is_validated else ("TIMED OUT" if res and res.timed_out else "FAILED")

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Test Status", exec_status)
    m2.metric("Passed Tests", res.passed_count if res else 0)
    m3.metric("Failed Tests", res.failed_count if res else 0)
    m4.metric("Execution Time", f"{res.duration_seconds:.2f}s" if res else "0.00s")
    m5.metric("Timed Out?", "Yes" if (res and res.timed_out) else "No")

    st.markdown(f"- **Temporary Workspace Status:** `{ws_status}`")
    st.markdown(f"- **Patch Application Status:** `{patch_sandbox_status}` (original repository untouched)")
    if res and res.isolation_notes:
        st.caption(res.isolation_notes)

    cases = st.session_state.get("last_test_stdout_cases") or []
    if cases:
        st.subheader("Individual Test Results")
        st.dataframe(
            [{"Test Name": name, "Result": status} for name, status in cases],
            use_container_width=True,
            hide_index=True,
        )

    if res and res.failed_tests:
        st.error("Failing Tests: " + ", ".join(res.failed_tests))

    if evaluation.failure_report:
        with st.expander("Structured Failure Report", expanded=True):
            st.code(evaluation.failure_report.format_report(), language="text")

    if res:
        with st.expander("Standard Output (stdout)"):
            st.code(res.stdout or "(empty)", language="text")
        with st.expander("Standard Error (stderr)"):
            st.code(res.stderr or "(empty)", language="text")


def render_patch_approval_section(services: dict[str, Any]) -> None:
    """Section 11: Human Approval, Backup Checkpoint, and Rollback."""
    st.header("Patch Approval & Rollback")
    st.caption(
        "Only patches validated by passing sandbox tests can be approved. "
        "Approving creates a SHA-256 backup checkpoint for instant rollback."
    )

    patch_applier = services["patch_applier"]
    rollback_manager = services["rollback_manager"]

    patches = st.session_state.get("last_patches")
    evaluation = st.session_state.get("last_evaluation")
    apply_result = st.session_state.get("last_apply_result")

    if evaluation is None:
        validation_label = "Not tested yet"
    elif evaluation.is_validated:
        validation_label = "VALIDATED"
    else:
        validation_label = "REJECTED"

    if apply_result and apply_result.applied:
        repo_status = f"Patched ({len(apply_result.modified_files)} file(s) updated)"
    elif st.session_state.get("approval_status") == "Rolled Back":
        repo_status = "Restored to original pre-patch state"
    else:
        repo_status = "Original files unchanged"

    approval_label = st.session_state.get("approval_status") or (
        "Ready for approval" if (evaluation and evaluation.is_validated) else "Blocked / Pending validation"
    )

    c1, c2, c3 = st.columns(3)
    c1.markdown(f"**Test Validation Result:** {status_badge_html(validation_label)}", unsafe_allow_html=True)
    c2.markdown(f"**Original Repository Status:** `{repo_status}`")
    c3.markdown(f"**Approval Status:** `{approval_label}`")

    if patches:
        with st.expander("Review Proposed Diff(s)", expanded=False):
            for p in patches:
                st.code(p.unified_diff, language="diff")

    if evaluation and not evaluation.is_validated:
        st.error(
            "Approval is disabled because isolated tests did NOT pass. "
            "Failing patches can never be applied."
        )

    can_approve = bool(evaluation and evaluation.is_validated and not (apply_result and apply_result.applied))
    can_reject = bool(patches and not (apply_result and apply_result.applied))
    can_rollback = bool(apply_result and apply_result.applied and apply_result.checkpoint is not None)

    b1, b2, b3 = st.columns(3)
    if b1.button("Approve Patch", type="primary", disabled=not can_approve, use_container_width=True):
        res = patch_applier.apply_if_approved(evaluation, auto_approve=True)
        st.session_state["last_apply_result"] = res
        st.session_state["approval_status"] = "Approved & Applied" if res.applied else res.status
        log_activity(res.message)
        st.rerun()

    if b2.button("Reject Patch", disabled=not can_reject, use_container_width=True):
        st.session_state["approval_status"] = "Rejected"
        st.session_state["last_apply_result"] = None
        log_activity("User rejected proposed patch; original files left untouched.")
        st.rerun()

    if b3.button("Rollback", disabled=not can_rollback, use_container_width=True):
        assert apply_result and apply_result.checkpoint
        restored = rollback_manager.rollback_to_checkpoint(apply_result.checkpoint)
        st.session_state["approval_status"] = "Rolled Back"
        st.session_state["last_apply_result"] = None
        log_activity(f"Rolled back {len(restored)} file(s) from checkpoint {apply_result.checkpoint.checkpoint_id}.")
        st.rerun()

    if apply_result and apply_result.applied and apply_result.checkpoint:
        st.success(
            f"{apply_result.message} (Backup ID: `{apply_result.checkpoint.checkpoint_id}`)"
        )
    elif st.session_state.get("approval_status") == "Rolled Back":
        st.warning("Rolled back to pre-patch SHA-256 checkpoint. Original repository files restored.")
    elif st.session_state.get("approval_status") == "Rejected":
        st.info("Patch rejected. Original repository remains completely unchanged.")


def render_activity_logs_section() -> None:
    """Section 12: Chronological timestamped backend & UI activity logs."""
    st.header("Activity Logs")
    logs: list[str] = st.session_state.get("activity_logs", [])
    if not logs:
        st.info("No backend actions executed yet.")
        return

    st.code("\n".join(logs), language="text")
