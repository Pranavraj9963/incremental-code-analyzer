# System Architecture & Engineering Decisions

## 1. End-to-End Data Flow

```mermaid
flowchart TD
    R["Target Python Repository"] --> HM["HashManager (SHA-256 + Ignore Rules)"]
    HM -->|added / modified| CH["PythonCodeChunker (AST + 1-based lines)"]
    HM -->|deleted| VS["ChromaVectorStore.delete_file_chunks()"]
    HM -->|unchanged| SK["Skipped (0 embed calls)"]
    CH --> EM["Instrumented Embedder"]
    EM --> VS
    HM -->|changed files| DA["DependencyAnalyzer (AST Reverse Graph BFS)"]
    DA -->|affected files + related tests| BD["BugDetector (Chroma Retrieval + LLM/AST)"]
    VS --> BD
    BD --> EG["EvidenceGenerator (Disk Path/Line/Snippet Gate)"]
    EG -->|Verified BugReport| PG["PatchGenerator (Unified Git Diff)"]
    PG --> PV["PatchValidator (In-Memory Hunk, AST, Safety, Symbol Guard)"]
    PV --> SB["IsolatedSandbox (git worktree / temp copy)"]
    SB --> TR["IsolatedTestRunner (Subprocess pytest + timeout + net guard)"]
    TR -->|PASS| AP["Human Approval -> BackupCheckpoint -> Atomic Apply"]
    TR -->|FAIL| RJ["Reject Patch + Discard Sandbox + FailureReport"]
```

---

## 2. Module Responsibilities

1. **Change Detection & Incremental Indexing (`indexing/`, `rag/`)**
   - `HashManager` streams tracked `.py` files in 64 KB chunks through SHA-256 and diffs against `.analyzer_state/file_hashes.json`.
   - `IncrementalIndexer` deletes old ChromaDB chunks by `where={"file_path": ...}` before upserting new AST chunks—eliminating orphan chunks when files shrink—and persists the manifest atomically *only after* ChromaDB succeeds.
2. **Impact Analysis (`analysis/dependency_analyzer.py`)**
   - Builds `forward_graph` and `reverse_graph` from `ast.Import` / `ast.ImportFrom` (including relative imports).
   - Runs cycle-safe BFS from changed files to identify direct dependents, transitive dependents, and affected `tests/` without flagging unchanged dependents for re-indexing.
3. **Grounded Bug Detection (`analysis/bug_detector.py`, `analysis/evidence_generator.py`)**
   - Retrieves numbered chunks from ChromaDB and extracts structured findings via `BaseLLMClient` (or offline AST rules).
   - `EvidenceGenerator` enforces path containment (`relative_to`), line-number bounds, and exact snippet presence on disk, dropping any hallucinated citations.
4. **Safe Patching & Isolated Verification (`patching/`, `testing/`)**
   - `PatchGenerator` emits unified Git diffs without touching original files.
   - `PatchValidator` parses diff hunks strictly in memory, checks Python syntax (`ast.parse`), blocks dangerous patterns (`eval`, `exec`, `os.system`, `shell=True`), and prevents deletion of unrelated top-level symbols.
   - `IsolatedSandbox` creates a detached `git worktree` (if clean) or temp copy; `IsolatedTestRunner` executes `pytest` in a subprocess with stripped secrets, local `TMP`/`TEMP`, timeout, and Python socket blocking.
   - `PatchApplier` + `RollbackManager` hard-block failing patches, gate passing patches behind explicit approval, create SHA-256 `BackupCheckpoint`s, and roll back atomically on error.

---

## 3. Technical Challenges & Solutions Encountered

| Challenge | Root Cause Discovered | Solution Implemented |
| :--- | :--- | :--- |
| **Path traversal bypass (`../pytest.ini`)** | `str.lstrip("./")` strips individual `.` and `/` chars instead of only `"./"`, turning `"../pytest.ini"` into `"pytest.ini"`. | Replaced with literal `startswith("./")` slicing plus explicit `".." in Path(p).parts` rejection. |
| **False-positive boundary alert in `clamp()`** | Checking single `<` / `>` inside any function with `"inclusive"` in its docstring flagged `if value > max_value: return max_value`. | Restricted boundary detector to chained strict range comparisons (`0 < value < 100`). |
| **Test runner polluting target repo** | Calling `run_pytest(repo)` without `sandbox_tmp_dir` wrote `.sandbox_tmp/.../sitecustomize.py` inside `repo`, breaking post-rollback hash equality. | Used a managed `tempfile.TemporaryDirectory` cleaned up in `finally:`, plus added `.sandbox_tmp` to `DEFAULT_IGNORED_DIRS`. |
| **ChromaDB `1.5.9` EmbeddingFunction protocol** | Chroma `1.5+` requires `name()`, `get_config()`, and `build_from_config()` on custom embedding adapters. | Implemented `ChromaEmbeddingAdapter` matching Chroma `1.5.9` and instrumented `BaseEmbedder` counters. |
| **Windows read-only `.git` cleanup** | Windows denies `shutil.rmtree` on read-only Git object files. | Added `_handle_remove_readonly` (`os.chmod(path, stat.S_IWRITE)`) cleanup handler in `IsolatedSandbox`. |

---

## 4. Isolation Guarantees vs. Limitations
`IsolatedSandbox` + `IsolatedTestRunner` prevent accidental codebase corruption, secret leakage (`API_KEY`/`TOKEN`/`SECRET`), runaway hangs (timeouts), and accidental Python `socket` network calls. However, a temporary directory and Python `sitecustomize.py` hook are **not** a kernel-level OS sandbox; running truly adversarial untrusted code in production requires an ephemeral container (`docker run --network=none`) or microVM.
