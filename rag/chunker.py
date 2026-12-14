"""Line-number-preserving AST chunker for Python source files."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class CodeChunk:
    """A contiguous block of source code with verified 1-based line metadata."""

    chunk_id: str
    file_path: str
    start_line: int
    end_line: int
    symbol_name: str
    chunk_type: str
    content: str

    def to_metadata(self, file_hash: str) -> dict[str, str | int]:
        """Return ChromaDB-compatible flat metadata dictionary."""
        return {
            "file_path": self.file_path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "symbol_name": self.symbol_name,
            "chunk_type": self.chunk_type,
            "file_hash": file_hash,
        }


class PythonCodeChunker:
    """Splits Python files along top-level AST definitions while preserving line numbers."""

    def __init__(self, max_fallback_lines: int = 60, overlap_lines: int = 10) -> None:
        if max_fallback_lines <= overlap_lines:
            raise ValueError("max_fallback_lines must be greater than overlap_lines.")
        self.max_fallback_lines = max_fallback_lines
        self.overlap_lines = overlap_lines

    def chunk_file(self, abs_file_path: str | Path, rel_file_path: str) -> list[CodeChunk]:
        """Read a Python file and return line-accurate CodeChunk objects."""
        source = Path(abs_file_path).read_text(encoding="utf-8")
        return self.chunk_source(source=source, rel_file_path=rel_file_path)

    def chunk_source(self, source: str, rel_file_path: str) -> list[CodeChunk]:
        """Parse Python source into AST-based chunks, falling back to windows on syntax error."""
        lines = source.splitlines()
        if not lines:
            return []

        try:
            tree = ast.parse(source)
        except SyntaxError:
            return self._window_chunks(lines, rel_file_path)

        definitions = [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ]
        if not definitions:
            return [
                self._make_chunk(
                    lines=lines,
                    rel_file_path=rel_file_path,
                    index=0,
                    start_line=1,
                    end_line=len(lines),
                    symbol_name=Path(rel_file_path).stem,
                    chunk_type="module",
                )
            ]

        chunks: list[CodeChunk] = []
        chunk_idx = 0

        # Capture module docstring / imports / constants before the first definition.
        first_def_start = self._node_start_line(definitions[0])
        if first_def_start > 1:
            header_slice = lines[0 : first_def_start - 1]
            if any(line.strip() for line in header_slice):
                chunks.append(
                    self._make_chunk(
                        lines=lines,
                        rel_file_path=rel_file_path,
                        index=chunk_idx,
                        start_line=1,
                        end_line=first_def_start - 1,
                        symbol_name="__header__",
                        chunk_type="module_header",
                    )
                )
                chunk_idx += 1

        for node in definitions:
            start_line = self._node_start_line(node)
            end_line = node.end_lineno or start_line
            chunk_type = "class" if isinstance(node, ast.ClassDef) else "function"
            chunks.append(
                self._make_chunk(
                    lines=lines,
                    rel_file_path=rel_file_path,
                    index=chunk_idx,
                    start_line=start_line,
                    end_line=end_line,
                    symbol_name=node.name,
                    chunk_type=chunk_type,
                )
            )
            chunk_idx += 1

        # Capture trailing top-level code (e.g., if __name__ == "__main__":) if present.
        last_def_end = max((node.end_lineno or node.lineno) for node in definitions)
        if last_def_end < len(lines):
            tail_slice = lines[last_def_end:]
            if any(line.strip() for line in tail_slice):
                chunks.append(
                    self._make_chunk(
                        lines=lines,
                        rel_file_path=rel_file_path,
                        index=chunk_idx,
                        start_line=last_def_end + 1,
                        end_line=len(lines),
                        symbol_name="__main_tail__",
                        chunk_type="module_tail",
                    )
                )

        return chunks

    @staticmethod
    def _node_start_line(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> int:
        """Include decorator lines in the chunk's starting line number."""
        if node.decorator_list:
            return min(dec.lineno for dec in node.decorator_list)
        return node.lineno

    @staticmethod
    def _make_chunk(
        lines: list[str],
        rel_file_path: str,
        index: int,
        start_line: int,
        end_line: int,
        symbol_name: str,
        chunk_type: str,
    ) -> CodeChunk:
        """Build a CodeChunk from 1-based inclusive line numbers."""
        snippet = "\n".join(lines[start_line - 1 : end_line])
        chunk_id = f"{rel_file_path}::c{index}::L{start_line}-L{end_line}::{symbol_name}"
        return CodeChunk(
            chunk_id=chunk_id,
            file_path=rel_file_path,
            start_line=start_line,
            end_line=end_line,
            symbol_name=symbol_name,
            chunk_type=chunk_type,
            content=snippet,
        )

    def _window_chunks(self, lines: list[str], rel_file_path: str) -> list[CodeChunk]:
        """Fallback line-window chunker for files that fail AST parsing."""
        chunks: list[CodeChunk] = []
        step = self.max_fallback_lines - self.overlap_lines
        idx = 0
        start_idx = 0
        total = len(lines)
        while start_idx < total:
            end_idx = min(start_idx + self.max_fallback_lines, total)
            chunks.append(
                self._make_chunk(
                    lines=lines,
                    rel_file_path=rel_file_path,
                    index=idx,
                    start_line=start_idx + 1,
                    end_line=end_idx,
                    symbol_name=f"window_{idx}",
                    chunk_type="window",
                )
            )
            if end_idx == total:
                break
            start_idx += step
            idx += 1
        return chunks
