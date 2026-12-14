# AI / GenAI Engineer Interview Preparation Guide

## 1. 60-Second Project Pitch
> *"I built an AI-powered incremental code analysis and automated bug-fixing system. Instead of re-embedding the whole repository on every run, it hashes Python files with SHA-256 so ChromaDB only re-indexes modified or new files and prunes deleted ones. It uses an AST dependency graph to find affected callers and tests without re-indexing unchanged files, retrieves code chunks from ChromaDB to detect bugs—with a strict disk-level `EvidenceGenerator` that blocks hallucinated files or line numbers—generates unified Git diffs, validates them in memory, and tests patches inside an isolated temporary workspace with timeouts. Passing patches require approval and a SHA-256 backup checkpoint, while failing patches are automatically rejected and discarded."*

---

## 2. Top Interview Questions & Strong Fresher Answers

1. **Why use SHA-256 hashes instead of file modification timestamps (`mtime`)?**
   - `mtime` changes on `git checkout`, file copies, or touching without content edits (causing wasted embedding calls) and can drift across machines. SHA-256 fingerprints the exact bytes so unchanged files are guaranteed to be skipped.

2. **How do you prevent stale or duplicate embeddings in ChromaDB when a file changes?**
   - Before re-embedding a modified file, we delete all existing vectors matching `where={"file_path": rel_path}` and then upsert the new AST chunks, saving the JSON manifest atomically *after* ChromaDB succeeds. This prevents orphan chunks when a file shrinks.

3. **What is the difference between *changed* files, *affected* files, and *re-indexed* files?**
   - *Changed files* had their bytes/SHA-256 altered (`added` + `modified`) and are the **only** files re-indexed in ChromaDB. *Affected files* are unchanged modules that import a changed file (directly or transitively via BFS on the reverse AST import graph) plus related tests—they need testing/inspection, not re-embedding.

4. **Why chunk Python code by AST definitions instead of fixed character lengths?**
   - Fixed character splitting cuts functions mid-logic and loses exact line alignment. AST chunking keeps each function/class intact and records verified 1-based `start_line` and `end_line` metadata.

5. **How do you prevent the LLM from hallucinating file paths or line numbers?**
   - We prepend real 1-based line numbers into the prompt and pass every LLM finding through `EvidenceGenerator`, which verifies path containment inside the repo, `1 <= start_line <= end_line <= total_lines`, and exact snippet presence on disk.

6. **Why generate unified Git diffs instead of whole-file LLM rewrites?**
   - Unified diffs are minimal, auditable, preserve unrelated code/comments, and let `PatchValidator` check context lines, `ast.parse` syntax, disallowed unsafe calls, and top-level AST symbol preservation before touching disk.

7. **Is a temporary directory (`tempfile.mkdtemp`) a real security sandbox?**
   - **No.** It isolates relative file edits from the real repo, and stripping env secrets + `sitecustomize.py` socket hooks + timeouts protect against accidental damage—but true untrusted code needs OS-level containers (`docker --network=none`) or microVMs.

8. **What happens if a patch compiles cleanly (`ast.parse` passes) but breaks behavior?**
   - `PatchApplier.evaluate_patches()` runs `pytest` inside the isolated sandbox; any non-zero exit code or timeout sets `status="rejected"`, discards the sandbox, builds a `FailureReport`, and hard-blocks `apply_if_approved()` even if `auto_approve=True`.

---

## 3. Common Interview Follow-Ups to Prepare For
- **"How would you scale indexing to 100,000 files?"**
  Combine an `(mtime, size)` fast-path check before SHA-256, batch embeddings, and file-watcher / `git diff` hooks instead of full tree walks.
- **"What if a function is 1,000 lines long and exceeds the embedding model's token limit?"**
  Sub-split oversized AST nodes into overlapping line windows while preserving accurate `start_line` / `end_line` offsets.
- **"What if a bug fix in `utils.py` requires changing a function signature in `calculator.py`?"**
  Feed `DependencyAnalyzer`'s `affected_files` chunks into the prompt context so the LLM can emit a coordinated multi-file patch batch evaluated together in `IsolatedSandbox`.
