import json
import os
import re
import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

APP_DIR = Path(os.getenv("APPDATA", Path.home())) / "AutoDevLocal"
APP_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = APP_DIR / "autodev.db"
CONFIG_PATH = APP_DIR / "config.json"

_LOCK = threading.RLock()

LEGACY_MODE_MAP = {
    "llm_edit": "ai_update",
    "stage_direct": "repo_stage",
    "stage_ai_msg": "repo_stage",
}

DEFAULT_CONFIG = {
    "setup_complete": False,
    "theme": "dark",
    "gemini_api_key": os.getenv("GEMINI_API_KEY", ""),
    "groq_api_key": os.getenv("GROQ_API_KEY", ""),
    "openrouter_api_key": os.getenv("OPENROUTER_API_KEY", ""),
    "ollama_url": "http://localhost:11434/v1/chat/completions",
    "default_provider": "gemini",
    "default_model": "gemini-3.5-flash-lite",
    "default_branch": "autodev/scheduled",
    "default_auto_push": True,
    "default_sign_off": True,
    "default_sign_off_by": "",
    "default_gpg_sign": False,
    "poll_seconds": 15,
    "max_parallel": 4,
    "patch_line_threshold": 250,
    "max_diff_chars": 16000,
    "minimize_to_tray": True,
    "start_with_windows": False,
}


def get_vault_dir() -> Path:
    vdir = DB_PATH.parent / "vault"
    vdir.mkdir(parents=True, exist_ok=True)
    return vdir


def resolve_vault_file(vault_rel: str) -> Path:
    root = get_vault_dir().resolve()
    target = (root / vault_rel).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Blocked unsafe vault path: {vault_rel}")
    return target


def _safe_vault_filename(index: int, target_rel: str, source_path: str) -> str:
    raw_name = Path(target_rel or source_path or f"file_{index}").name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name).strip("._") or f"file_{index}"
    return f"{index:02d}_{clean}"


def sync_task_vault(task_id: int, replacements: list[dict]) -> list[dict]:
    """Snapshot vault-mode external files into %APPDATA%\AutoDevLocal\vault\task_<id>."""
    task_dir = get_vault_dir() / f"task_{int(task_id)}"
    updated: list[dict] = []
    used_names: set[str] = set()

    for idx, item in enumerate(replacements):
        target_rel = str(item.get("target_rel", "")).strip().replace("\\", "/")
        source_path = str(item.get("source_path", "")).strip()
        storage_mode = "live" if item.get("storage_mode") == "live" else "vault"
        vault_rel = str(item.get("vault_rel", "")).strip().replace("\\", "/")
        refresh = bool(item.get("refresh_snapshot", False))

        if storage_mode == "vault":
            task_dir.mkdir(parents=True, exist_ok=True)
            existing_valid = False
            if vault_rel and not refresh:
                try:
                    existing_path = resolve_vault_file(vault_rel)
                    if existing_path.exists() and existing_path.parent == task_dir.resolve():
                        existing_valid = True
                        used_names.add(existing_path.name)
                except ValueError:
                    existing_valid = False

            if not existing_valid:
                # Allow copying from an existing vault file (e.g., when duplicating a task)
                fallback_vault = None
                if vault_rel:
                    try:
                        cand = resolve_vault_file(vault_rel)
                        if cand.is_file():
                            fallback_vault = cand
                    except ValueError:
                        fallback_vault = None

                src = Path(source_path) if source_path else None
                copy_from = src if (src and src.is_file()) else fallback_vault
                if copy_from is None:
                    raise FileNotFoundError(f"Replacement file not found for snapshot: {source_path or target_rel}")
                fname = _safe_vault_filename(idx, target_rel, source_path)
                dest = task_dir / fname
                shutil.copy2(copy_from, dest)
                vault_rel = f"task_{int(task_id)}/{fname}"
                used_names.add(fname)
        else:
            vault_rel = ""

        updated.append({
            "target_rel": target_rel,
            "source_path": source_path,
            "storage_mode": storage_mode,
            "vault_rel": vault_rel,
        })

    if task_dir.exists():
        for child in list(task_dir.iterdir()):
            if child.name not in used_names:
                if child.is_file():
                    child.unlink(missing_ok=True)
                else:
                    shutil.rmtree(child, ignore_errors=True)
        if not used_names:
            shutil.rmtree(task_dir, ignore_errors=True)

    return updated


def cleanup_task_vault(task_id: int) -> None:
    task_dir = get_vault_dir() / f"task_{int(task_id)}"
    if task_dir.exists():
        shutil.rmtree(task_dir, ignore_errors=True)


def load_config() -> dict:
    with _LOCK:
        if not CONFIG_PATH.exists():
            return dict(DEFAULT_CONFIG)
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            saved = {}
        return {**DEFAULT_CONFIG, **saved}


def save_config(cfg: dict) -> None:
    with _LOCK:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c


def _ensure_column(c: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = {row["name"] for row in c.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, _conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            repo_path TEXT NOT NULL,
            branch TEXT DEFAULT 'autodev/scheduled',
            provider TEXT NOT NULL DEFAULT 'gemini',
            model TEXT DEFAULT '',
            auto_push INTEGER NOT NULL DEFAULT 1,
            verify_cmd TEXT DEFAULT '',
            default_sign_off INTEGER NOT NULL DEFAULT 1,
            default_gpg_sign INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'repo_stage',
            prompt TEXT NOT NULL DEFAULT '',
            files_json TEXT NOT NULL DEFAULT '[]',
            commit_message TEXT NOT NULL DEFAULT '',
            use_ai_msg INTEGER NOT NULL DEFAULT 0,
            replacements_json TEXT NOT NULL DEFAULT '[]',
            preview_json TEXT NOT NULL DEFAULT '',
            sign_off INTEGER NOT NULL DEFAULT 1,
            sign_off_by TEXT NOT NULL DEFAULT '',
            gpg_sign INTEGER NOT NULL DEFAULT 0,
            schedule_type TEXT NOT NULL DEFAULT 'weekly',
            days_json TEXT NOT NULL DEFAULT '[0,1,2,3,4]',
            time_hhmm TEXT NOT NULL DEFAULT '09:30',
            once_date TEXT DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'idle',
            pending_slot TEXT DEFAULT '',
            last_scheduled_slot TEXT DEFAULT '',
            last_commit TEXT DEFAULT '',
            last_error TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS commits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
            task_name TEXT NOT NULL DEFAULT '',
            commit_hash TEXT NOT NULL,
            commit_message TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'repo_stage',
            signed_off INTEGER NOT NULL DEFAULT 0,
            gpg_signed INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'committed',
            reverted_by TEXT DEFAULT '',
            reverts_hash TEXT DEFAULT '',
            last_error TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            level TEXT NOT NULL,
            message TEXT NOT NULL
        );
        """)

        # Safe forward migrations for databases created by earlier versions
        _ensure_column(c, "projects", "default_sign_off", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(c, "projects", "default_gpg_sign", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(c, "tasks", "mode", "TEXT NOT NULL DEFAULT 'repo_stage'")
        _ensure_column(c, "tasks", "commit_message", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(c, "tasks", "use_ai_msg", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(c, "tasks", "replacements_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(c, "tasks", "preview_json", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(c, "tasks", "sign_off", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(c, "tasks", "sign_off_by", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(c, "tasks", "gpg_sign", "INTEGER NOT NULL DEFAULT 0")

        # Migrate legacy task modes seamlessly
        c.execute("UPDATE tasks SET mode='ai_update' WHERE mode='llm_edit'")
        c.execute("UPDATE tasks SET mode='repo_stage', use_ai_msg=0 WHERE mode='stage_direct'")
        c.execute("UPDATE tasks SET mode='repo_stage', use_ai_msg=1 WHERE mode='stage_ai_msg'")
        c.execute("UPDATE commits SET mode='ai_update' WHERE mode='llm_edit'")
        c.execute("UPDATE commits SET mode='repo_stage' WHERE mode IN ('stage_direct', 'stage_ai_msg')")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def normalize_mode(mode: str | None) -> str:
    raw = (mode or "repo_stage").strip()
    return LEGACY_MODE_MAP.get(raw, raw)


# ───────────────────────── Projects ─────────────────────────

def list_projects() -> list[dict]:
    with _LOCK, _conn() as c:
        rows = c.execute("SELECT * FROM projects ORDER BY name COLLATE NOCASE").fetchall()
        return [dict(r) for r in rows]


def get_project(project_id: int) -> dict | None:
    with _LOCK, _conn() as c:
        r = c.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return dict(r) if r else None


def upsert_project(data: dict) -> int:
    with _LOCK, _conn() as c:
        vals = (
            data["name"],
            data["repo_path"],
            data.get("branch", ""),
            data.get("provider", "gemini"),
            data.get("model", ""),
            int(bool(data.get("auto_push", True))),
            data.get("verify_cmd", ""),
            int(bool(data.get("default_sign_off", True))),
            int(bool(data.get("default_gpg_sign", False))),
        )
        if data.get("id"):
            c.execute(
                """UPDATE projects
                   SET name=?, repo_path=?, branch=?, provider=?, model=?, auto_push=?,
                       verify_cmd=?, default_sign_off=?, default_gpg_sign=?
                   WHERE id=?""",
                (*vals, int(data["id"])),
            )
            return int(data["id"])
        cur = c.execute(
            """INSERT INTO projects
               (name, repo_path, branch, provider, model, auto_push, verify_cmd,
                default_sign_off, default_gpg_sign)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            vals,
        )
        return int(cur.lastrowid)


def delete_project(project_id: int) -> None:
    with _LOCK, _conn() as c:
        tids = [r["id"] for r in c.execute("SELECT id FROM tasks WHERE project_id = ?", (int(project_id),)).fetchall()]
        c.execute("DELETE FROM projects WHERE id = ?", (int(project_id),))
    for tid in tids:
        cleanup_task_vault(tid)


# ───────────────────────── Tasks ─────────────────────────

def list_tasks() -> list[dict]:
    with _LOCK, _conn() as c:
        rows = c.execute("""
            SELECT t.*, p.name AS project_name, p.provider, p.auto_push, p.repo_path
            FROM tasks t
            JOIN projects p ON p.id = t.project_id
            ORDER BY t.id DESC
        """).fetchall()
        return [dict(r) for r in rows]


def get_task(task_id: int) -> dict | None:
    with _LOCK, _conn() as c:
        r = c.execute("SELECT * FROM tasks WHERE id = ?", (int(task_id),)).fetchone()
        return dict(r) if r else None


def upsert_task(data: dict) -> int:
    now = _now_iso()
    mode = normalize_mode(data.get("mode", "repo_stage"))
    raw_replacements = data.get("replacements_json", "[]")
    repl_list = json.loads(raw_replacements) if isinstance(raw_replacements, str) else list(raw_replacements or [])

    with _LOCK, _conn() as c:
        common = (
            int(data["project_id"]),
            data["name"],
            mode,
            data.get("prompt", ""),
            data.get("files_json", "[]"),
            data.get("commit_message", ""),
            int(bool(data.get("use_ai_msg", False))),
            json.dumps(repl_list) if mode == "file_replace" else "[]",
            data.get("preview_json", "") if mode == "ai_update" else "",
            int(bool(data.get("sign_off", True))),
            data.get("sign_off_by", ""),
            int(bool(data.get("gpg_sign", False))),
            data.get("schedule_type", "weekly"),
            data.get("days_json", "[0,1,2,3,4]"),
            data.get("time_hhmm", "09:30"),
            data.get("once_date", ""),
            int(bool(data.get("enabled", True))),
        )
        if data.get("id"):
            tid = int(data["id"])
            prev = c.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            sched_changed = prev and (
                prev["schedule_type"] != data.get("schedule_type", "weekly")
                or prev["days_json"] != data.get("days_json", "[0,1,2,3,4]")
                or prev["time_hhmm"] != data.get("time_hhmm", "09:30")
                or prev["once_date"] != data.get("once_date", "")
            )
            last_slot = "" if sched_changed else (prev["last_scheduled_slot"] if prev else "")
            status = "idle" if sched_changed else (prev["status"] if prev else "idle")
            created_at = now if sched_changed else (prev["created_at"] if prev else now)
            c.execute(
                """UPDATE tasks
                   SET project_id=?, name=?, mode=?, prompt=?, files_json=?,
                       commit_message=?, use_ai_msg=?, replacements_json=?, preview_json=?,
                       sign_off=?, sign_off_by=?, gpg_sign=?,
                       schedule_type=?, days_json=?, time_hhmm=?, once_date=?, enabled=?,
                       status=?, last_scheduled_slot=?, created_at=?, updated_at=?
                   WHERE id=?""",
                (*common, status, last_slot, created_at, now, tid),
            )
        else:
            cur = c.execute(
                """INSERT INTO tasks (
                    project_id, name, mode, prompt, files_json,
                    commit_message, use_ai_msg, replacements_json, preview_json,
                    sign_off, sign_off_by, gpg_sign,
                    schedule_type, days_json, time_hhmm, once_date, enabled,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'idle', ?, ?)""",
                (*common, now, now),
            )
            tid = int(cur.lastrowid)

        if mode == "file_replace":
            synced = sync_task_vault(tid, repl_list)
            c.execute("UPDATE tasks SET replacements_json=? WHERE id=?", (json.dumps(synced), tid))
        else:
            cleanup_task_vault(tid)

        return tid


def duplicate_task(task_id: int) -> int | None:
    orig = get_task(task_id)
    if not orig:
        return None
    payload = dict(orig)
    payload.pop("id", None)
    payload["name"] = f"{orig['name']} (Copy)"
    payload["enabled"] = False
    return upsert_task(payload)


def bulk_insert_tasks(items: list[dict]) -> list[int]:
    return [upsert_task(item) for item in items]


def update_task_fields(task_id: int, **fields) -> None:
    if not fields:
        return
    fields["updated_at"] = _now_iso()
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [int(task_id)]
    with _LOCK, _conn() as c:
        c.execute(f"UPDATE tasks SET {cols} WHERE id=?", vals)


def delete_task(task_id: int) -> None:
    with _LOCK, _conn() as c:
        c.execute("DELETE FROM tasks WHERE id = ?", (int(task_id),))
    cleanup_task_vault(task_id)


# ───────────────────────── Commit History ─────────────────────────

def record_commit(
    project_id: int,
    commit_hash: str,
    commit_message: str,
    mode: str = "repo_stage",
    task_id: int | None = None,
    task_name: str = "",
    signed_off: bool = False,
    gpg_signed: bool = False,
    status: str = "committed",
    reverts_hash: str = "",
    last_error: str = "",
) -> int:
    with _LOCK, _conn() as c:
        cur = c.execute(
            """INSERT INTO commits (
                project_id, task_id, task_name, commit_hash, commit_message,
                mode, signed_off, gpg_signed, status, reverted_by, reverts_hash,
                last_error, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)""",
            (
                int(project_id),
                int(task_id) if task_id is not None else None,
                task_name,
                commit_hash,
                commit_message,
                normalize_mode(mode),
                int(bool(signed_off)),
                int(bool(gpg_signed)),
                status,
                reverts_hash,
                last_error,
                _now_iso(),
            ),
        )
        return int(cur.lastrowid)


def list_commits(project_id: int | None = None, limit: int = 200) -> list[dict]:
    with _LOCK, _conn() as c:
        if project_id:
            rows = c.execute(
                """SELECT cm.*, p.name AS project_name, p.repo_path, p.branch
                   FROM commits cm
                   JOIN projects p ON p.id = cm.project_id
                   WHERE cm.project_id = ?
                   ORDER BY cm.id DESC LIMIT ?""",
                (int(project_id), int(limit)),
            ).fetchall()
        else:
            rows = c.execute(
                """SELECT cm.*, p.name AS project_name, p.repo_path, p.branch
                   FROM commits cm
                   JOIN projects p ON p.id = cm.project_id
                   ORDER BY cm.id DESC LIMIT ?""",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]


def get_commit(commit_id: int) -> dict | None:
    with _LOCK, _conn() as c:
        r = c.execute(
            """SELECT cm.*, p.name AS project_name, p.repo_path, p.branch,
                      p.auto_push, p.default_sign_off, p.default_gpg_sign
               FROM commits cm
               JOIN projects p ON p.id = cm.project_id
               WHERE cm.id = ?""",
            (int(commit_id),),
        ).fetchone()
        return dict(r) if r else None


def update_commit_fields(commit_id: int, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [int(commit_id)]
    with _LOCK, _conn() as c:
        c.execute(f"UPDATE commits SET {cols} WHERE id=?", vals)


# ───────────────────────── Logs ─────────────────────────

def add_log(level: str, message: str) -> None:
    with _LOCK, _conn() as c:
        c.execute(
            "INSERT INTO logs (ts, level, message) VALUES (?, ?, ?)",
            (_now_iso(), level, str(message)[:1200]),
        )
        c.execute(
            "DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 500)"
        )


def list_logs(limit: int = 200) -> list[dict]:
    with _LOCK, _conn() as c:
        rows = c.execute("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]


def clear_logs() -> None:
    with _LOCK, _conn() as c:
        c.execute("DELETE FROM logs")
