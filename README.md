# AI-Powered Incremental Code Analysis & Automated Bug Fixing System

A modular RAG-powered code analysis, automated patch verification, and interactive Streamlit dashboard system built for Python repositories. It detects file changes using **SHA-256 hashing**, incrementally updates **ChromaDB** without re-embedding unchanged files, traces impact via an **AST dependency graph**, detects bugs with **source-verified file/line evidence**, generates **unified Git diffs**, executes tests inside an **isolated temporary workspace**, and **rejects/rolls back** failing patches automatically.

---

## Project Structure

```text
incremental-code-analyzer/
├── app.py                             # Interactive Streamlit dashboard entrypoint
├── demo.py                            # Single-command CLI demonstration (Scenarios A–E)
├── pytest.ini                         # Pytest configuration for analyzer test suite
├── requirements.txt                   # Core + optional LLM/embedding dependencies
├── .env.example                       # Environment template (OpenAI / Anthropic / Ollama / offline)
├── .streamlit/config.toml             # Explicit light-theme configuration
├── indexing/
│   ├── hash_manager.py                # SHA-256 hashing, ignore rules, atomic manifest diffing
│   └── incremental_indexer.py         # Incremental ChromaDB sync (proves 0 re-embeds on skipped files)
├── rag/
│   ├── chunker.py                     # AST-based line-number-preserving Python code chunker
│   ├── embeddings.py                  # Instrumented embedder (offline default + sentence-transformers)
│   ├── vector_store.py                # Persistent ChromaDB wrapper with file-scoped deletion
│   └── llm_client.py                  # Pluggable OpenAI / Anthropic / Ollama / offline analyzer
├── analysis/
│   ├── dependency_analyzer.py         # AST import graph + BFS direct/indirect impact & test mapping
│   ├── bug_detector.py                # RAG chunk retrieval + LLM/AST bug detection
│   └── evidence_generator.py          # Anti-hallucination verifier against real files on disk
├── patching/
│   ├── patch_generator.py             # Minimal unified Git diff generation (read-only on target repo)
│   ├── patch_validator.py             # In-memory hunk parser, AST syntax check, safety & symbol guard
│   └── patch_applier.py               # Sandbox evaluation + approval gate + atomic apply/rollback
├── testing/
│   ├── sandbox.py                     # Disposable git worktree / temp repository copy
│   ├── test_runner.py                 # Subprocess pytest runner with timeout, secret stripping, socket guard
│   └── rollback.py                    # SHA-256 backup checkpoints, rollback, and failure reports
├── ui/
│   ├── state.py                       # Session state, backend service wiring, timestamped activity logger
│   ├── components.py                  # Light CSS, 7-stage pipeline bar, line highlighter, inline SVG graph
│   └── sections.py                    # 10 modular Streamlit dashboard views
├── repository/                        # Isolated synthetic Python repo with 3 seeded bugs & 11 tests
├── tests/                             # 22 unit, E2E integration, and Streamlit AppTest tests
└── docs/
    └── DEMO_RUN_LOG.txt               # Captured output from end-to-end Scenarios A–E
```

---

## System Architecture

```mermaid
flowchart TD
    R["Target Repository (./repository)"] --> HM["HashManager (SHA-256 + Ignore Rules)"]
    HM -->|added / modified| CH["PythonCodeChunker (AST + 1-based lines)"]
    HM -->|deleted| VS["ChromaVectorStore.delete_file_chunks()"]
    HM -->|unchanged| SK["Skipped (0 embedding calls)"]
    CH --> EM["Instrumented Embedder"]
    EM --> VS
    HM -->|changed files| DA["DependencyAnalyzer (AST Reverse-Graph BFS)"]
    DA -->|direct/indirect dependents + tests| BD["BugDetector (Chroma Retrieval + LLM/AST)"]
    VS --> BD
    BD --> EG["EvidenceGenerator (Disk Path, Line Bounds & Snippet Gate)"]
    EG -->|Verified BugReport| PG["PatchGenerator (Unified Git Diff)"]
    PG --> PV["PatchValidator (Hunk, AST Syntax, Safety & Symbol Guard)"]
    PV --> SB["IsolatedSandbox (git worktree / temp copy)"]
    SB --> TR["IsolatedTestRunner (Subprocess pytest + Timeout + Secret Strip + Socket Guard)"]
    TR -->|PASS| AP["Human Approval -> BackupCheckpoint -> Atomic Apply (or Rollback)"]
    TR -->|FAIL| RJ["Hard Reject + Discard Sandbox + FailureReport"]
```

For module-by-module internals and debugging stories, see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Setup & Installation

**Prerequisites:** Python `3.11+` and Git `2.x`.

```powershell
cd C:\Users\Pranavraj\.gemini\antigravity\scratch\incremental-code-analyzer

# (Optional) Create & activate a virtual environment
python -m venv .venv
.venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt

# (Optional) Configure live LLM / neural embeddings
copy .env.example .env
```

> **Offline-Ready Default:** With `LLM_PROVIDER=auto` and `EMBEDDING_PROVIDER=deterministic`, the entire backend, CLI demo, test suite, and Streamlit dashboard run **100% locally with zero API keys**. Setting `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or `LLM_PROVIDER=ollama` in `.env` enables live LLM analysis and patch generation while keeping all verification gates active.

---

## How to Run

### 1. Launch the Interactive Streamlit Dashboard
```powershell
cd C:\Users\Pranavraj\.gemini\antigravity\scratch\incremental-code-analyzer
streamlit run app.py
```

### 2. Run the Complete End-to-End CLI Demonstration (Scenarios A–E)
```powershell
python demo.py
```
For interactive human-in-the-loop approval during Scenario D:
```powershell
python demo.py --interactive
```

### 3. Run the Full Reproducible Test Suite (22 Tests)
```powershell
python -m pytest -v
```

### 4. Inspect the Buggy Synthetic Repository Baseline
```powershell
cd repository
python main.py
python -m pytest -v
```

---

## Reproducible Tests & Observed Results

### 1. Full System Test Suite (`python -m pytest -v`)
- **Result:** **22 passed, 0 failed** (covering hashing, ChromaDB incremental sync, dependency BFS, RAG bug detection & hallucination rejection, diff validation, isolated sandbox/timeouts/network blocking/secret stripping, patch approval/rollback, E2E Scenarios A–E, and Streamlit `AppTest`).

| Test Module | Cases | What It Verifies |
| :--- | :--- | :--- |
| `tests/test_hash_manager.py` | 3 passed | Ignore rules (`.git`, `.venv`, `__pycache__`, `.pyc`), `added`/`modified`/`unchanged`/`deleted` classification, `mtime` immunity. |
| `tests/test_incremental_indexer.py` | 3 passed | Zero re-embedding on unchanged files, stale chunk purge on file shrink/delete, line metadata retrieval. |
| `tests/test_dependency_analyzer.py` | 3 passed | `calculator.py` & `utils.py` direct/indirect impact, related test mapping, circular import termination. |
| `tests/test_bug_detector.py` | 3 passed | Detecting all 3 seeded bugs, rejecting path traversal/invented lines/bad snippets, filtering hallucinated LLM output. |
| `tests/test_patching.py` | 2 passed | Unified diff generation with unchanged originals, rejecting malformed/stale/syntax-broken/unsafe/destructive patches. |
| `tests/test_sandbox.py` | 3 passed | Sandbox baseline (4 fail) $\rightarrow$ patched (11 pass, originals untouched), timeout enforcement, socket & secret isolation. |
| `tests/test_rollback.py` | 3 passed | Hard-rejecting failing patches even under `auto_approve=True`, approval + backup + deliberate rollback, atomic mid-batch rollback. |
| `tests/test_e2e_demo.py` | 1 passed | Automated end-to-end verification of Scenarios A–E. |
| `tests/test_ui_app.py` | 1 passed | Automated Streamlit `AppTest` clicking through all 10 dashboard sections. |

### 2. Synthetic Repository Baseline (`cd repository && python -m pytest -v`)
- **Result:** **7 passed, 4 failed** (expected baseline confirming all 3 seeded bugs):
  - `tests/test_calculator.py::test_divide_by_zero_raises_value_error` (`ZeroDivisionError` in `calculator.py` `divide()`)
  - `tests/test_calculator.py::test_apply_discount_valid` (`120.0 != 80.0` due to `utils.py:7`)
  - `tests/test_calculator.py::test_apply_discount_zero_percent` (transitive failure from `validator.py:8`)
  - `tests/test_validator.py::test_percentage_boundaries` (`0` and `100` rejected at `validator.py:8`)

### 3. End-to-End Demo Highlights (`python demo.py` / `docs/DEMO_RUN_LOG.txt`)
- **Scenario A (Initial Index):** `Scanned=6 | Indexed=6 | Skipped=0 | Embedding Calls=6 | Total Chunks=32`
- **Scenario B (Modify `calculator.py` only):** `Scanned=6 | Re-indexed=1 | Skipped=5 | Embedding Calls=1` (`calculator.py -> Re-indexed`, all 5 others `Skipped`)
- **Scenario C (Bug Detection):** Verified bugs at `calculator.py:11`, `utils.py:7`, and `validator.py:8`
- **Scenario D (Valid Patch + Approval + Rollback):** `11 passed, 0 failed` in sandbox (`exit_code=0`), applied 3 fixes with backup checkpoint, re-indexed only patched files (`3`), and verified deliberate rollback
- **Scenario E (Faulty Patch Rejection):** Incorrect `return 0.0` patch failed `3` tests, `PatchApplier` returned `applied=False, status=rejected` even with `auto_approve=True`, discarded temp workspace, and kept original `SHA-256` hashes unchanged (`True`)

---

## Known Limitations & Boundaries

1. **Workspace Isolation vs. OS Security Sandbox:** `IsolatedSandbox` + `IsolatedTestRunner` isolate file writes in a temporary workspace, strip API secrets from env vars, enforce execution timeouts, and block Python `socket` connections via `sitecustomize.py`. However, a temporary directory and Python-level hook are **not** a kernel-level security sandbox—truly untrusted native binaries in production require an ephemeral container (`docker run --network=none`) or microVM.
2. **Offline Heuristic Scope:** Without an external LLM key (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or `ollama`), `BugDetector` and `PatchGenerator` rely on deterministic AST rules tuned for division-by-zero, chained strict boundary comparisons, and inverted discount logic. Connecting a live LLM generalizes detection while keeping `EvidenceGenerator`, `PatchValidator`, and `IsolatedSandbox` safety gates enforced.
3. **Static Import Analysis:** `DependencyAnalyzer` uses Python `ast` and therefore cannot detect runtime dynamic imports (`importlib.import_module(...)`) or monkey-patched dependencies.
4. **Single-Writer State:** `.analyzer_state/file_hashes.json` and local ChromaDB persistence assume single-process access during indexing runs.

---

## Requirements Traceability Checklist

| Assignment Requirement | Implementation | Verified Evidence / Tests |
| :--- | :--- | :--- |
| Synthetic repo (`calculator.py`, `validator.py`, `utils.py`, `main.py`, `tests/`) with seeded bugs | `repository/*` | `repository/tests/*` (7 pass, 4 fail baseline) |
| SHA-256 hashing, manifest, add/modify/delete detection, ignore `.git`/`.venv`/`__pycache__`/`.pyc` | `indexing/hash_manager.py` | `tests/test_hash_manager.py` (3/3 passed) |
| Incremental ChromaDB indexing, line metadata, zero re-embedding for unchanged files, prune deleted | `rag/chunker.py`, `rag/embeddings.py`, `rag/vector_store.py`, `indexing/incremental_indexer.py` | `tests/test_incremental_indexer.py` (3/3 passed); Scenario A & B logs |
| AST dependency graph, direct/indirect dependents, related tests, no unnecessary re-indexing | `analysis/dependency_analyzer.py` | `tests/test_dependency_analyzer.py` (3/3 passed) |
| RAG bug detection with verified file/line/code evidence (anti-hallucination gate) | `analysis/bug_detector.py`, `analysis/evidence_generator.py`, `rag/llm_client.py` | `tests/test_bug_detector.py` (3/3 passed); Scenario C log |
| Unified Git diff generation & pre-apply syntax/safety/symbol validation | `patching/patch_generator.py`, `patching/patch_validator.py` | `tests/test_patching.py` (2/2 passed) |
| Isolated test workspace (`git worktree` / copy), timeout, stripped env, socket guard | `testing/sandbox.py`, `testing/test_runner.py` | `tests/test_sandbox.py` (3/3 passed) |
| Approval gating, backup checkpoints, failing patch rejection, deliberate & mid-apply rollback | `patching/patch_applier.py`, `testing/rollback.py` | `tests/test_rollback.py` (3/3 passed); Scenario D & E logs |
| End-to-end Scenarios A–E demonstration & interactive Streamlit UI | `demo.py`, `app.py`, `ui/*`, `docs/*` | `tests/test_e2e_demo.py` (1/1 passed), `tests/test_ui_app.py` (1/1 passed) |

---

## AI Assistance Disclosure & Author Contribution

In accordance with academic/engineering transparency guidelines:

- **AI Assistance Disclosure:** An AI coding assistant (Antigravity / Gemini) was used incrementally as a pair-programmer and technical mentor to help scaffold the modular package layout (`indexing/`, `rag/`, `analysis/`, `patching/`, `testing/`, `ui/`), draft unit/integration tests, and generate documentation drafts.
- **Author's Own Contribution & Ownership:**
  - Defined the end-to-end problem requirements, incremental step-by-step approval checkpoints (Steps 1–10 + Streamlit frontend), and architectural constraints (strict separation of changed vs. affected files, anti-hallucination verification, and hard rejection of failing patches).
  - Reviewed, tested, and verified every module, execution log, and test case locally (`python demo.py`, `python -m pytest -v`, `streamlit run app.py`).
  - Understood and validated key design choices and debugging fixes (including `lstrip("./")` traversal sanitization, `clamp()` boundary false-positive filtering, `.sandbox_tmp` isolation, and Windows `.git` read-only cleanup) and can independently explain, trace, and modify any component in the codebase.
