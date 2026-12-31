# AutoDev
<img width="237.5" height="271.5" alt="image" src="https://github.com/user-attachments/assets/1af48acd-50e2-465a-91c7-5bf6ee3fa38b" />


Application that manages multiple local Git repositories in parallel & executes day-wise / time-wise scheduled commits

## Quick Start

1. **Requirement:** Python 3.11+ and Git for Windows installed in `PATH`.
2. *(Optional for system tray icon)* Install tray dependencies:
   ```bat
   pip install pystray pillow
   ```
3. **Run the app (no console window):**
   Double-click `run.bat` (or run `pythonw.exe app.py`).
4. **Build standalone `.exe`:**
   Double-click `build_exe.bat` -> creates `dist\AutoDevLocal.exe`.

## Three Task Modes

### 1. In-Repo File Commit (`repo_stage`)
- **Setup:** Pick exact file(s) inside the repo (`Pick...`, `Changed`, or `*`). Enter a manual commit message (or tick **Auto-generate commit message with AI if blank**).
- **Scheduled Run:** Checks only those target files, stages & commits **only those files** (strictly isolated via `git commit --only` so unrelated staged files stay untouched), runs 100% offline with a manual message, and pushes.

### 2. Replace Repo File (External) (`file_replace`)
- **Setup:** Keep your project folder untouched. Add one or more `(Target file in repo <- Replacement file from PC)` pairs.
  - **Snapshot to Vault (Default):** Freezes a copy per task in `%APPDATA%\AutoDevLocal\vault\task_<id>` so Day 1, Day 2, and Day 3 can each replace the same file with different versions.
  - **Read Live:** Pulls the external file directly from disk at run time.
- **Scheduled Run:** Fast-forward pulls latest from remote cleanly (`git fetch` + `merge --ff-only`), backs up existing target file(s), copies replacement file(s) into the repo, runs optional `verify_cmd` (auto-rolls back on failure), stages & commits only those target files, and pushes.

### 3. AI Code Update (Review & Apply) (`ai_update`)
- **Setup:** Enter prompt instructions + target repo files and click **Generate Preview**. Review the exact modified files in a **side-by-side diff** viewer, edit proposed code or commit message directly, and click **Approve & Attach Preview**.
- **Scheduled Run:** Applies your pre-approved changes verbatim (deterministic, reviewable, and 100% offline-capable once approved), runs optional `verify_cmd` with rollback, commits only those changed files, and pushes. *(Optional fallback: leave preview empty to let AI generate edits at run time.)*


## Local Storage & Security Note

Settings, Vault snapshots, and SQLite database live locally under:
`%APPDATA%\AutoDevLocal\config.json`, `%APPDATA%\AutoDevLocal\autodev.db`, and `%APPDATA%\AutoDevLocal\vault\`.

API keys are stored locally in plaintext in `config.json` (suitable for personal free-tier keys). Avoid sending private or sensitive source code to unpaid cloud LLM tiers.
