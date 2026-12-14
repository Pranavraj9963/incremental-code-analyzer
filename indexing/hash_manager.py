"""SHA-256 file hashing and manifest-based change detection."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)

DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        "__pycache__",
        ".git",
        ".venv",
        "venv",
        "env",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".chroma",
        ".analyzer_state",
        ".sandbox_tmp",
        "node_modules",
        "build",
        "dist",
    }
)

DEFAULT_IGNORED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pyc",
        ".pyo",
        ".pyd",
        ".so",
        ".dll",
        ".exe",
        ".obj",
        ".o",
        ".class",
    }
)

CHUNK_READ_BYTES = 65536


@dataclass(slots=True)
class FileRecord:
    """Metadata and content digest for a single tracked repository file."""

    file_path: str
    sha256: str
    modified_time: float
    size_bytes: int
    indexing_status: str = "pending"
    last_indexed_at: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Serialize record to a JSON-compatible dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, object]) -> FileRecord:
        """Deserialize a FileRecord from a JSON dictionary."""
        return cls(
            file_path=str(payload["file_path"]),
            sha256=str(payload["sha256"]),
            modified_time=float(payload["modified_time"]),
            size_bytes=int(payload["size_bytes"]),
            indexing_status=str(payload.get("indexing_status", "pending")),
            last_indexed_at=(
                str(payload["last_indexed_at"])
                if payload.get("last_indexed_at") is not None
                else None
            ),
        )


@dataclass(slots=True)
class ChangeSet:
    """Result of comparing current repository files against the stored hash manifest."""

    added: list[str]
    modified: list[str]
    deleted: list[str]
    unchanged: list[str]
    current_records: dict[str, FileRecord]

    @property
    def files_to_index(self) -> list[str]:
        """Return sorted paths of newly created and modified files."""
        return sorted([*self.added, *self.modified])

    @property
    def total_scanned(self) -> int:
        """Return total number of tracked files currently on disk."""
        return len(self.current_records)

    @property
    def total_changed(self) -> int:
        """Return count of added, modified, and deleted files."""
        return len(self.added) + len(self.modified) + len(self.deleted)


class HashManager:
    """Tracks SHA-256 hashes of repository files to detect incremental changes."""

    def __init__(
        self,
        repo_path: str | Path,
        manifest_path: str | Path,
        tracked_extensions: Iterable[str] = (".py",),
        ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
        ignored_extensions: Iterable[str] = DEFAULT_IGNORED_EXTENSIONS,
    ) -> None:
        self.repo_path = Path(repo_path).resolve()
        self.manifest_path = Path(manifest_path).resolve()
        self.tracked_extensions = frozenset(ext.lower() for ext in tracked_extensions)
        self.ignored_dirs = frozenset(ignored_dirs)
        self.ignored_extensions = frozenset(ext.lower() for ext in ignored_extensions)

    @staticmethod
    def calculate_sha256(file_path: str | Path) -> str:
        """Compute the SHA-256 hex digest of a file using fixed-size streaming reads."""
        target = Path(file_path)
        digest = hashlib.sha256()
        with target.open("rb") as handle:
            while chunk := handle.read(CHUNK_READ_BYTES):
                digest.update(chunk)
        return digest.hexdigest()

    def _should_ignore_dir(self, dir_name: str) -> bool:
        """Return True if a directory name should be excluded from traversal."""
        return dir_name in self.ignored_dirs or dir_name.endswith(".egg-info")

    def _is_tracked_file(self, file_path: Path) -> bool:
        """Return True if file should be hashed and tracked."""
        suffix = file_path.suffix.lower()
        if suffix in self.ignored_extensions:
            return False
        if self.tracked_extensions and suffix not in self.tracked_extensions:
            return False
        return True

    def discover_files(self) -> list[Path]:
        """Walk the repository and return sorted paths of all tracked files."""
        if not self.repo_path.exists():
            raise FileNotFoundError(f"Repository path does not exist: {self.repo_path}")

        discovered: list[Path] = []
        for root, dir_names, file_names in os.walk(self.repo_path):
            # Prune ignored directories in-place so os.walk does not descend into them.
            dir_names[:] = sorted(d for d in dir_names if not self._should_ignore_dir(d))
            root_path = Path(root)
            for file_name in sorted(file_names):
                candidate = root_path / file_name
                if self._is_tracked_file(candidate):
                    discovered.append(candidate)
        return discovered

    def scan_repository(self) -> dict[str, FileRecord]:
        """Compute FileRecord entries for all tracked files currently in the repository."""
        records: dict[str, FileRecord] = {}
        for file_path in self.discover_files():
            rel_path = file_path.relative_to(self.repo_path).as_posix()
            stat = file_path.stat()
            records[rel_path] = FileRecord(
                file_path=rel_path,
                sha256=self.calculate_sha256(file_path),
                modified_time=stat.st_mtime,
                size_bytes=stat.st_size,
                indexing_status="pending",
            )
        return records

    def load_manifest(self) -> dict[str, FileRecord]:
        """Load persisted file hash records from disk, returning empty dict if absent."""
        if not self.manifest_path.exists():
            return {}
        try:
            raw_data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to read manifest %s (%s); starting fresh.", self.manifest_path, exc)
            return {}

        files_section = raw_data.get("files", {})
        return {
            path: FileRecord.from_dict(record)
            for path, record in files_section.items()
        }

    def save_manifest(self, records: dict[str, FileRecord]) -> None:
        """Persist file hash records to disk atomically."""
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "repo_path": self.repo_path.as_posix(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "files": {path: records[path].to_dict() for path in sorted(records)},
        }
        temp_path = self.manifest_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        temp_path.replace(self.manifest_path)

    def detect_changes(self) -> ChangeSet:
        """Compare current repository file hashes against the saved manifest."""
        previous = self.load_manifest()
        current = self.scan_repository()

        added: list[str] = []
        modified: list[str] = []
        unchanged: list[str] = []
        deleted: list[str] = []

        for rel_path, record in sorted(current.items()):
            prev_record = previous.get(rel_path)
            if prev_record is None:
                added.append(rel_path)
            elif prev_record.sha256 != record.sha256 or prev_record.indexing_status != "indexed":
                modified.append(rel_path)
            else:
                unchanged.append(rel_path)

        for rel_path in sorted(previous):
            if rel_path not in current:
                deleted.append(rel_path)

        return ChangeSet(
            added=added,
            modified=modified,
            deleted=deleted,
            unchanged=unchanged,
            current_records=current,
        )

    def mark_files_status(
        self,
        records: dict[str, FileRecord],
        file_paths: Iterable[str],
        status: str = "indexed",
    ) -> dict[str, FileRecord]:
        """Return updated manifest dictionary with specified files marked under status."""
        updated = dict(records)
        timestamp = datetime.now(timezone.utc).isoformat() if status == "indexed" else None
        for rel_path in file_paths:
            if rel_path in updated:
                existing = updated[rel_path]
                updated[rel_path] = FileRecord(
                    file_path=existing.file_path,
                    sha256=existing.sha256,
                    modified_time=existing.modified_time,
                    size_bytes=existing.size_bytes,
                    indexing_status=status,
                    last_indexed_at=timestamp or existing.last_indexed_at,
                )
        return updated
