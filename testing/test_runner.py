"""Subprocess pytest execution inside an isolated workspace with timeouts and env stripping."""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_SECRET_KEY_SUBSTRINGS = ("API_KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL")

_SITECUSTOMIZE_NETWORK_GUARD = '''"""Best-effort Python-level outbound network blocker for test sandbox."""
import socket

def _blocked_connect(*args, **kwargs):
    raise PermissionError("Outbound network access is blocked inside the isolated test sandbox.")

socket.socket.connect = _blocked_connect
socket.socket.connect_ex = _blocked_connect
socket.create_connection = _blocked_connect
'''


@dataclass(slots=True)
class TestRunResult:
    """Captured outcome from executing pytest inside the isolated sandbox."""

    passed: bool
    exit_code: int
    passed_count: int
    failed_count: int
    error_count: int
    skipped_count: int
    duration_seconds: float
    timed_out: bool
    stdout: str
    stderr: str
    failed_tests: list[str] = field(default_factory=list)
    isolation_notes: str = ""

    def format_summary(self) -> str:
        """Return concise human-readable test report."""
        status = "PASSED" if self.passed else ("TIMED OUT" if self.timed_out else "FAILED")
        lines = [
            f"Test Run Status: {status} (exit_code={self.exit_code}, duration={self.duration_seconds:.2f}s)",
            f"Counts: passed={self.passed_count}, failed={self.failed_count}, errors={self.error_count}, skipped={self.skipped_count}",
        ]
        if self.failed_tests:
            lines.append("Failing Tests:")
            for name in self.failed_tests:
                lines.append(f"  - {name}")
        return "\n".join(lines)


class IsolatedTestRunner:
    """Runs pytest in a sanitized subprocess against an isolated workspace directory."""

    def __init__(
        self,
        timeout_seconds: float = 30.0,
        restrict_network: bool = True,
        python_executable: str | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.restrict_network = restrict_network
        self.python_executable = python_executable or sys.executable

    def _build_sanitized_env(
        self,
        workspace_path: Path,
        sandbox_tmp: Path,
        guard_dir: Path | None,
    ) -> dict[str, str]:
        """Create child environment stripping secrets and confining temp/python paths."""
        clean_env: dict[str, str] = {}
        for key, value in os.environ.items():
            upper = key.upper()
            if any(secret in upper for secret in _SECRET_KEY_SUBSTRINGS):
                continue
            clean_env[key] = value

        clean_env["TMP"] = str(sandbox_tmp)
        clean_env["TEMP"] = str(sandbox_tmp)
        clean_env["TMPDIR"] = str(sandbox_tmp)
        clean_env["PYTHONDONTWRITEBYTECODE"] = "1"

        python_paths = [str(workspace_path)]
        if guard_dir is not None:
            # Prepend guard_dir so sitecustomize.py loads automatically on Python startup.
            python_paths.insert(0, str(guard_dir))
        clean_env["PYTHONPATH"] = os.pathsep.join(python_paths)
        return clean_env

    @staticmethod
    def _parse_pytest_counts(stdout: str) -> tuple[int, int, int, int, list[str]]:
        """Extract summary counts and FAILED test node IDs from pytest stdout."""
        passed = int(m.group(1)) if (m := re.search(r"(\d+)\s+passed", stdout)) else 0
        failed = int(m.group(1)) if (m := re.search(r"(\d+)\s+failed", stdout)) else 0
        errors = int(m.group(1)) if (m := re.search(r"(\d+)\s+error", stdout)) else 0
        skipped = int(m.group(1)) if (m := re.search(r"(\d+)\s+skipped", stdout)) else 0

        failed_tests: list[str] = []
        for line in stdout.splitlines():
            if line.startswith("FAILED "):
                node_id = line[len("FAILED ") :].split(" - ")[0].strip()
                if node_id not in failed_tests:
                    failed_tests.append(node_id)
        return passed, failed, errors, skipped, failed_tests

    def run_pytest(
        self,
        workspace_path: str | Path,
        test_targets: list[str] | None = None,
        sandbox_tmp_dir: str | Path | None = None,
    ) -> TestRunResult:
        """Execute pytest in a separate subprocess with timeout and captured outputs."""
        workspace = Path(workspace_path).resolve()
        managed_tmp: tempfile.TemporaryDirectory[str] | None = None
        if sandbox_tmp_dir:
            tmp_dir = Path(sandbox_tmp_dir).resolve()
            tmp_dir.mkdir(parents=True, exist_ok=True)
        else:
            managed_tmp = tempfile.TemporaryDirectory(prefix="runner_tmp_")
            tmp_dir = Path(managed_tmp.name).resolve()

        try:
            guard_dir: Path | None = None
            if self.restrict_network:
                guard_dir = Path(tempfile.mkdtemp(prefix="net_guard_", dir=str(tmp_dir)))
                (guard_dir / "sitecustomize.py").write_text(
                    _SITECUSTOMIZE_NETWORK_GUARD, encoding="utf-8"
                )

            env = self._build_sanitized_env(workspace, tmp_dir, guard_dir)
            cmd = [
                self.python_executable,
                "-m",
                "pytest",
                "-v",
                "--tb=short",
                "-o",
                f"cache_dir={tmp_dir / 'pytest_cache'}",
            ]
            if test_targets:
                cmd.extend(test_targets)

            start_time = time.monotonic()
            timed_out = False
            try:
                completed = subprocess.run(
                    cmd,
                    cwd=workspace,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    check=False,
                )
                exit_code = completed.returncode
                stdout = completed.stdout
                stderr = completed.stderr
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                exit_code = -1
                stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                stderr = (
                    (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
                    + f"\nProcess timed out after {self.timeout_seconds:.1f}s."
                ).strip()

            duration = time.monotonic() - start_time
            passed_cnt, failed_cnt, error_cnt, skipped_cnt, failed_tests = self._parse_pytest_counts(stdout)
            passed = (exit_code == 0) and not timed_out

            notes = (
                "Executed in isolated temporary workspace copy, stripped secret env vars, "
                f"timeout={self.timeout_seconds}s, Python socket guard={'on' if self.restrict_network else 'off'} "
                "(note: OS container/VM isolation is required against adversarial native binaries)."
            )

            return TestRunResult(
                passed=passed,
                exit_code=exit_code,
                passed_count=passed_cnt,
                failed_count=failed_cnt,
                error_count=error_cnt,
                skipped_count=skipped_cnt,
                duration_seconds=duration,
                timed_out=timed_out,
                stdout=stdout,
                stderr=stderr,
                failed_tests=failed_tests,
                isolation_notes=notes,
            )
        finally:
            if managed_tmp is not None:
                managed_tmp.cleanup()
