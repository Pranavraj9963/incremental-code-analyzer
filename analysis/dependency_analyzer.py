"""AST-based Python import graph builder and affected-file impact analyzer."""

from __future__ import annotations

import ast
import logging
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

from indexing.hash_manager import HashManager

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AffectedFile:
    """Represents a file impacted by one or more modified files."""

    file_path: str
    relationship: str  # "changed" | "direct_dependent" | "indirect_dependent" | "related_test"
    reason: str
    needs_reindex: bool


@dataclass(slots=True)
class ImpactReport:
    """Full dependency impact summary for a set of modified files."""

    changed_files: list[str]
    files_to_reindex: list[str]
    direct_dependents: list[str]
    indirect_dependents: list[str]
    related_tests: list[str]
    affected_files: list[AffectedFile] = field(default_factory=list)


class DependencyAnalyzer:
    """Builds a Python import graph via AST and traces direct/indirect dependents."""

    def __init__(self, repo_path: str | Path) -> None:
        self.repo_path = Path(repo_path).resolve()
        self._hash_helper = HashManager(
            repo_path=self.repo_path,
            manifest_path=self.repo_path / ".analyzer_state" / "tmp_unused.json",
        )
        self.forward_graph: dict[str, set[str]] = {}
        self.reverse_graph: dict[str, set[str]] = {}
        self._module_index: dict[str, str] = {}

    @staticmethod
    def is_test_file(rel_path: str) -> bool:
        """Return True if rel_path follows standard pytest file naming/location."""
        path = Path(rel_path)
        name = path.name
        return (
            name.startswith("test_")
            or name.endswith("_test.py")
            or "tests" in path.parts
        )

    @staticmethod
    def _file_to_module_names(rel_path: str) -> list[str]:
        """Map a relative Python file path to candidate dotted import module names."""
        path = Path(rel_path)
        if path.suffix != ".py":
            return []
        parts = list(path.with_suffix("").parts)
        if not parts:
            return []
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if not parts:
            return []
        candidates = [".".join(parts)]
        # Also allow bare module lookup if inside a folder (e.g., tests or src).
        if len(parts) > 1:
            candidates.append(parts[-1])
        return candidates

    def _build_module_index(self, rel_files: list[str]) -> dict[str, str]:
        """Build mapping from dotted module names to relative repository file paths."""
        index: dict[str, str] = {}
        # Register full dotted paths first so they take priority over short leaf names.
        for rel_path in sorted(rel_files):
            candidates = self._file_to_module_names(rel_path)
            if candidates:
                index[candidates[0]] = rel_path
        for rel_path in sorted(rel_files):
            candidates = self._file_to_module_names(rel_path)
            for mod_name in candidates[1:]:
                index.setdefault(mod_name, rel_path)
        return index

    def _resolve_import_targets(
        self,
        source_rel_path: str,
        node: ast.Import | ast.ImportFrom,
    ) -> set[str]:
        """Resolve an AST import node to known relative file paths in the repository."""
        targets: set[str] = set()
        if isinstance(node, ast.Import):
            for alias in node.names:
                resolved = self._lookup_module_prefix(alias.name)
                if resolved and resolved != source_rel_path:
                    targets.add(resolved)
            return targets

        # Handle `from X import Y` including relative imports (`from .foo import bar`).
        base_module = node.module or ""
        if node.level > 0:
            package_parts = list(Path(source_rel_path).parent.parts)
            # level=1 means current package; level>1 walks up (level - 1) parents.
            trim = node.level - 1
            if trim <= len(package_parts):
                prefix_parts = package_parts[: len(package_parts) - trim]
                full_base = ".".join([*prefix_parts, base_module] if base_module else prefix_parts)
                base_module = full_base

        if base_module:
            resolved = self._lookup_module_prefix(base_module)
            if resolved and resolved != source_rel_path:
                targets.add(resolved)
            for alias in node.names:
                sub_mod = f"{base_module}.{alias.name}"
                resolved_sub = self._lookup_module_prefix(sub_mod)
                if resolved_sub and resolved_sub != source_rel_path:
                    targets.add(resolved_sub)
        else:
            for alias in node.names:
                resolved = self._lookup_module_prefix(alias.name)
                if resolved and resolved != source_rel_path:
                    targets.add(resolved)

        return targets

    def _lookup_module_prefix(self, module_name: str) -> str | None:
        """Find longest matching local module path for a dotted import name."""
        parts = module_name.split(".")
        while parts:
            candidate = ".".join(parts)
            if candidate in self._module_index:
                return self._module_index[candidate]
            parts.pop()
        return None

    def build_graph(self) -> dict[str, set[str]]:
        """Parse all tracked Python files and construct forward & reverse import graphs."""
        files = [
            p.relative_to(self.repo_path).as_posix()
            for p in self._hash_helper.discover_files()
        ]
        self._module_index = self._build_module_index(files)

        forward: dict[str, set[str]] = {rel_path: set() for rel_path in files}
        reverse: dict[str, set[str]] = defaultdict(set)
        for rel_path in files:
            reverse.setdefault(rel_path, set())

        for rel_path in files:
            abs_path = self.repo_path / rel_path
            try:
                source = abs_path.read_text(encoding="utf-8")
                tree = ast.parse(source, filename=rel_path)
            except (OSError, SyntaxError) as exc:
                logger.warning("Skipping import parsing for %s: %s", rel_path, exc)
                continue

            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    targets = self._resolve_import_targets(rel_path, node)
                    for target in targets:
                        forward[rel_path].add(target)
                        reverse[target].add(rel_path)

        self.forward_graph = forward
        self.reverse_graph = dict(reverse)
        return self.forward_graph

    def analyze_impact(self, modified_files: list[str]) -> ImpactReport:
        """Identify direct dependents, indirect dependents, and related tests for modified files."""
        if not self.forward_graph:
            self.build_graph()

        changed_set = set(modified_files)
        direct_deps: set[str] = set()
        indirect_deps: set[str] = set()
        # Track shortest reason path for clear human-readable explanation.
        via_source: dict[str, str] = {}

        queue: deque[tuple[str, int]] = deque()
        visited: set[str] = set(changed_set)

        for changed in sorted(changed_set):
            for importer in sorted(self.reverse_graph.get(changed, set())):
                if importer not in visited:
                    visited.add(importer)
                    direct_deps.add(importer)
                    via_source[importer] = changed
                    queue.append((importer, 1))

        while queue:
            current, depth = queue.popleft()
            for upstream_importer in sorted(self.reverse_graph.get(current, set())):
                if upstream_importer not in visited:
                    visited.add(upstream_importer)
                    indirect_deps.add(upstream_importer)
                    via_source[upstream_importer] = current
                    queue.append((upstream_importer, depth + 1))

        # Also match conventional test_<stem>.py files even if no direct AST import edge existed.
        all_known_files = sorted(self.forward_graph.keys())
        conventional_tests: set[str] = set()
        impacted_non_tests = changed_set | {
            p for p in (direct_deps | indirect_deps) if not self.is_test_file(p)
        }
        for candidate in all_known_files:
            if self.is_test_file(candidate):
                if candidate in direct_deps or candidate in indirect_deps:
                    conventional_tests.add(candidate)
                else:
                    for mod_file in impacted_non_tests:
                        stem = Path(mod_file).stem
                        if Path(candidate).stem in {f"test_{stem}", f"{stem}_test"}:
                            conventional_tests.add(candidate)
                            via_source.setdefault(candidate, mod_file)

        related_tests = sorted(conventional_tests)
        non_test_direct = sorted(p for p in direct_deps if p not in conventional_tests)
        non_test_indirect = sorted(p for p in indirect_deps if p not in conventional_tests)

        affected_records: list[AffectedFile] = []
        for path in sorted(changed_set):
            affected_records.append(
                AffectedFile(
                    file_path=path,
                    relationship="changed",
                    reason="directly modified (requires re-indexing)",
                    needs_reindex=True,
                )
            )
        for path in non_test_direct:
            target_mod = Path(via_source[path]).stem
            affected_records.append(
                AffectedFile(
                    file_path=path,
                    relationship="direct_dependent",
                    reason=f"imports {target_mod} (unchanged content, skip re-index)",
                    needs_reindex=False,
                )
            )
        for path in non_test_indirect:
            parent_mod = via_source[path]
            affected_records.append(
                AffectedFile(
                    file_path=path,
                    relationship="indirect_dependent",
                    reason=f"transitively depends on changes via {parent_mod} (skip re-index)",
                    needs_reindex=False,
                )
            )
        for path in related_tests:
            parent_mod = via_source.get(path, "modified module")
            affected_records.append(
                AffectedFile(
                    file_path=path,
                    relationship="related_test",
                    reason=f"related test covering {parent_mod} (skip re-index unless modified)",
                    needs_reindex=path in changed_set,
                )
            )

        return ImpactReport(
            changed_files=sorted(changed_set),
            files_to_reindex=sorted(changed_set),
            direct_dependents=non_test_direct,
            indirect_dependents=non_test_indirect,
            related_tests=related_tests,
            affected_files=affected_records,
        )
