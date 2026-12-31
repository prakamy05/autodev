import difflib
import json
import os
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import db
import patcher

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

TASK_MODES = {
    "repo_stage": "1. In-Repo File Commit",
    "file_replace": "2. Replace Repo File (External)",
    "ai_update": "3. AI Code Update (Review & Apply)",
}

PROVIDERS = {
    "gemini": {
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "key_cfg": "gemini_api_key",
        "default_model": "gemini-3.5-flash-lite",
        "local": False,
    },
    "groq": {
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "key_cfg": "groq_api_key",
        "default_model": "openai/gpt-oss-120b",
        "local": False,
    },
    "openrouter": {
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "key_cfg": "openrouter_api_key",
        "default_model": "qwen/qwen3.8-27b",
        "local": False,
    },
    "ollama": {
        "url": None,
        "key_cfg": None,
        "default_model": "qwen2.5-coder:7b",
        "local": True,
    },
}

HYBRID_SYSTEM_PROMPT = """You are an autonomous coding agent.
You will receive a task and files marked as either MODE=FULL (new or short file) or MODE=PATCH (large file).
Return ONLY valid JSON matching this schema:
{
  "commit_message": "conventional commit message (e.g., feat: add retry logic)",
  "changes": [
    {
      "path": "relative/path/to/file.py",
      "mode": "full",
      "content": "full updated file content (required when mode is full)"
    },
    {
      "path": "relative/path/to/large_file.py",
      "mode": "patch",
      "patch": "<<<<<<< SEARCH\\nexact existing lines\\n=======\\nreplacement lines\\n>>>>>>> REPLACE"
    }
  ]
}
Rules:
- For MODE=FULL files, return mode="full" with the complete updated content.
- For MODE=PATCH files, return mode="patch" with one or more exact SEARCH/REPLACE blocks (include 2-3 unchanged context lines so each SEARCH block is unique).
- Only include files you actually created or changed."""

COMMIT_MSG_SYSTEM_PROMPT = """You write crisp Conventional Commit messages from staged git diffs.
Return ONLY valid JSON:
{
  "commit_message": "feat(scope): concise imperative summary\\n\\nOptional short body explaining why."
}
Rules:
- Keep the subject line <= 72 characters.
- Do not wrap output in markdown fences."""

PLAN_GEN_SYSTEM_PROMPT = """You are a software delivery planner generating a day-wise scheduled git commit plan.
Return ONLY valid JSON with this exact schema:
{
  "tasks": [
    {
      "name": "Short task title",
      "mode": "ai_update",
      "files": ["relative/path/file.py"],
      "prompt": "Actionable instructions for editing/preparing this commit.",
      "commit_message": "feat: conventional commit subject",
      "day_offset": 0,
      "time_hhmm": "09:30"
    }
  ]
}
Rules:
- Keep each commit small, focused, and logically ordered across day_offset values starting at 0.
- Use mode "ai_update" for AI code-writing steps, or "repo_stage" for direct in-repo file commits.
- Only reference relative paths from the provided repository file list (or sensible new files if requested)."""

NETWORK_ERR_HINTS = (
    "could not resolve host",
    "failed to connect",
    "connection timed out",
    "network is unreachable",
    "unable to access",
    "early eof",
    "connection reset",
    "recv failure",
    "failed to read",
)


class NetworkUnavailableError(Exception):
    pass


class PushNetworkError(Exception):
    pass


class RevertConflictError(Exception):
    pass


# ───────────────────────── Environment & Connectivity ─────────────────────────

def provider_url(provider: str, cfg: dict) -> str:
    if provider == "ollama":
        return cfg.get("ollama_url", "http://localhost:11434/v1/chat/completions")
    return PROVIDERS[provider]["url"]


def is_host_reachable(host: str, port: int = 443, timeout: float = 2.5) -> bool:
    if not host:
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def is_internet_up(timeout: float = 2.5) -> bool:
    return (
        is_host_reachable("generativelanguage.googleapis.com", 443, timeout)
        or is_host_reachable("api.groq.com", 443, timeout)
        or is_host_reachable("github.com", 443, timeout)
    )


def is_provider_online(provider: str, cfg: dict) -> bool:
    url = provider_url(provider, cfg)
    parsed = urllib.parse.urlparse(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return is_host_reachable(parsed.hostname or "", port, timeout=2.5)


def run_git(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
        creationflags=CREATE_NO_WINDOW,
    )


def inspect_git_env() -> dict:
    git_bin = shutil.which("git")
    if not git_bin:
        return {
            "installed": False,
            "version": "",
            "user_name": "",
            "user_email": "",
            "signing_key": "",
            "gpg_format": "",
            "gpg_sign_default": False,
        }

    def _cfg(key: str) -> str:
        res = subprocess.run(
            ["git", "config", "--global", key],
            capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
        )
        return res.stdout.strip() if res.returncode == 0 else ""

    ver = subprocess.run(["git", "--version"], capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    return {
        "installed": True,
        "version": ver.stdout.strip() if ver.returncode == 0 else "",
        "user_name": _cfg("user.name"),
        "user_email": _cfg("user.email"),
        "signing_key": _cfg("user.signingkey"),
        "gpg_format": _cfg("gpg.format") or "openpgp",
        "gpg_sign_default": _cfg("commit.gpgsign").lower() == "true",
    }


def set_git_identity(name: str, email: str, signing_key: str | None = None, gpg_format: str | None = None) -> None:
    pairs = [("user.name", name.strip()), ("user.email", email.strip())]
    if signing_key is not None and signing_key.strip():
        pairs.append(("user.signingkey", signing_key.strip()))
    if gpg_format is not None and gpg_format.strip():
        pairs.append(("gpg.format", gpg_format.strip()))
    for key, val in pairs:
        if val:
            subprocess.run(
                ["git", "config", "--global", key, val],
                check=True, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
            )


def init_repo(folder: Path, default_branch: str = "main") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["git", "init", "-b", default_branch],
        cwd=str(folder), capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
    )
    if res.returncode != 0:
        subprocess.run(
            ["git", "init"], cwd=str(folder), check=True, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW
        )


def clone_repo(url: str, dest_parent: Path) -> Path:
    repo_name = url.rstrip("/").split("/")[-1].removesuffix(".git")
    dest = dest_parent / repo_name
    res = subprocess.run(
        ["git", "clone", url, str(dest)],
        capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
    )
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip()[:300])
    return dest


def safe_path(root: Path, rel: str) -> Path:
    root_resolved = root.resolve()
    target = (root_resolved / rel).resolve()
    if not target.is_relative_to(root_resolved):
        raise ValueError(f"Blocked unsafe path outside repo: {rel}")
    return target


def list_repo_files(repo: Path, max_files: int = 200) -> list[str]:
    repo = repo.resolve()
    ignored_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build", ".pytest_cache"}
    found = []
    for p in sorted(repo.rglob("*")):
        if not p.is_file():
            continue
        if any(part in ignored_dirs for part in p.relative_to(repo).parts):
            continue
        found.append(str(p.relative_to(repo)).replace("\\", "/"))
        if len(found) >= max_files:
            break
    return found


def list_git_changes(repo: Path) -> list[str]:
    """Return relative paths with unstaged, staged, or untracked changes."""
    res = run_git(["status", "--porcelain", "-uall"], repo, check=False)
    if res.returncode != 0:
        return []
    paths = []
    for line in res.stdout.splitlines():
        if len(line) < 4:
            continue
        entry = line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1].strip()
        entry = entry.strip('"')
        if entry:
            paths.append(entry)
    return list(dict.fromkeys(paths))


# ───────────────────────── LLM Requests ─────────────────────────

def _post_llm_json(provider: str, model: str, system_prompt: str, user_prompt: str, cfg: dict, temperature: float = 0.15, timeout: int = 120) -> dict:
    spec = PROVIDERS[provider]
    url = provider_url(provider, cfg)
    api_key = cfg.get(spec["key_cfg"], "").strip() if spec["key_cfg"] else "ollama"
    if spec["key_cfg"] and not api_key:
        raise RuntimeError(f"Missing API key for {provider} (configure in Settings)")

    payload = {
        "model": (model or spec["default_model"]).strip(),
        "temperature": temperature,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "AutoDevLocal/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="ignore")[:300]
        if e.code in (429, 502, 503, 504):
            raise NetworkUnavailableError(f"Transient HTTP {e.code} from {provider}: {detail}") from e
        raise RuntimeError(f"HTTP {e.code} from {provider}: {detail}") from e
    except (urllib.error.URLError, TimeoutError, socket.error, OSError) as e:
        raise NetworkUnavailableError(f"Cannot reach {provider}: {e}") from e

    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw).strip()
    return json.loads(raw)


def test_provider_key(provider: str, model: str, api_key: str, cfg: dict) -> tuple[bool, str]:
    spec = PROVIDERS[provider]
    url = provider_url(provider, cfg)
    key = api_key.strip() if spec["key_cfg"] else "ollama"
    if spec["key_cfg"] and not key:
        return False, "API key is empty."

    payload = {
        "model": (model or spec["default_model"]).strip(),
        "messages": [{"role": "user", "content": "Reply with OK"}],
        "max_tokens": 5,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "AutoDevLocal/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if 200 <= resp.status < 300:
                return True, f"Connected to {provider} ({payload['model']})."
            return False, f"Unexpected HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')[:160]}"
    except Exception as e:
        return False, f"Connection error: {e}"


def call_llm_edits(provider: str, model: str, prompt: str, file_entries: list[dict], cfg: dict) -> dict:
    blocks = "\n\n".join(
        f"--- FILE: {e['path']} | MODE={e['mode'].upper()} | LINES={e['lines']} ---\n{e['content']}"
        for e in file_entries
    )
    user_prompt = f"TASK:\n{prompt}\n\nFILES:\n{blocks or '(none yet)'}"
    return _post_llm_json(provider, model, HYBRID_SYSTEM_PROMPT, user_prompt, cfg, temperature=0.15)


def compute_text_diff_stats(original: str, proposed: str) -> tuple[int, int]:
    adds = dels = 0
    for line in difflib.unified_diff(original.splitlines(), proposed.splitlines(), lineterm=""):
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith("+"):
            adds += 1
        elif line.startswith("-"):
            dels += 1
    return adds, dels


def preview_ai_update(project: dict, prompt: str, rel_files: list[str], cfg: dict) -> dict:
    """Generate a reviewable, in-memory AI code update preview without touching disk."""
    repo = Path(project["repo_path"]).resolve()
    if not repo.exists():
        raise RuntimeError(f"Repository folder not found: {repo}")

    threshold = int(cfg.get("patch_line_threshold", 250))
    file_entries = []
    for rel in rel_files:
        rel_clean = rel.strip().replace("\\", "/")
        if not rel_clean or rel_clean == "*":
            continue
        p = safe_path(repo, rel_clean)
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        lc = len(text.splitlines())
        fmode = "patch" if (p.exists() and lc > threshold) else "full"
        file_entries.append({"path": rel_clean, "mode": fmode, "lines": lc, "content": text})

    result = call_llm_edits(
        provider=project["provider"],
        model=project.get("model", ""),
        prompt=prompt,
        file_entries=file_entries,
        cfg=cfg,
    )
    changes = result.get("changes", [])
    if not changes:
        raise RuntimeError("LLM returned no file changes for this prompt.")

    preview_files = []
    for ch in changes:
        rel = str(ch["path"]).strip().replace("\\", "/")
        tpath = safe_path(repo, rel)
        original = tpath.read_text(encoding="utf-8") if tpath.exists() else ""
        ch_mode = ch.get("mode", "patch" if ch.get("patch") else "full")
        if ch_mode == "patch" or (ch.get("patch") and "content" not in ch):
            proposed = patcher.apply_patch_text(original, ch["patch"])
            mode_used = "patch"
        else:
            proposed = str(ch.get("content", ""))
            mode_used = "full"

        adds, dels = compute_text_diff_stats(original, proposed)
        preview_files.append({
            "path": rel,
            "mode": mode_used,
            "original": original,
            "proposed": proposed,
            "include": True,
            "additions": adds,
            "deletions": dels,
        })

    return {
        "approved": False,
        "commit_message": str(result.get("commit_message", "")).strip(),
        "files": preview_files,
    }


def generate_commit_message(provider: str, model: str, diff_text: str, user_hint: str, cfg: dict) -> str:
    max_chars = int(cfg.get("max_diff_chars", 16000))
    hint_block = f"TASK CONTEXT:\n{user_hint}\n\n" if user_hint.strip() else ""
    user_prompt = f"{hint_block}STAGED GIT DIFF:\n{diff_text[:max_chars]}"
    data = _post_llm_json(provider, model, COMMIT_MSG_SYSTEM_PROMPT, user_prompt, cfg, temperature=0.2, timeout=60)
    msg = str(data.get("commit_message", "")).strip()
    if not msg:
        raise RuntimeError("LLM returned an empty commit message.")
    return msg


def generate_commit_plan(
    project: dict,
    goal: str,
    selected_files: list[str],
    start_date_str: str,
    allowed_days: list[int],
    default_time: str,
    num_commits: int,
    cfg: dict,
) -> list[dict]:
    repo = Path(project["repo_path"]).resolve()
    repo_files = selected_files or list_repo_files(repo, max_files=120)
    user_prompt = (
        f"GOAL:\n{goal}\n\n"
        f"TARGET NUMBER OF COMMITS: {num_commits}\n"
        f"DEFAULT TIME (HH:MM): {default_time}\n"
        f"AVAILABLE REPO FILES:\n" + ("\n".join(repo_files) if repo_files else "(empty repo)")
    )
    data = _post_llm_json(
        project["provider"],
        project.get("model", ""),
        PLAN_GEN_SYSTEM_PROMPT,
        user_prompt,
        cfg,
        temperature=0.3,
        timeout=90,
    )
    raw_tasks = data.get("tasks", [])
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise RuntimeError("LLM returned no tasks in commit plan.")

    base_date = date.fromisoformat(start_date_str)
    valid_days = sorted(set(allowed_days)) if allowed_days else list(range(7))

    def _next_allowed_date(offset: int) -> str:
        cur = base_date
        while cur.weekday() not in valid_days:
            cur += timedelta(days=1)
        remaining = max(0, int(offset))
        while remaining > 0:
            cur += timedelta(days=1)
            if cur.weekday() in valid_days:
                remaining -= 1
        return cur.isoformat()

    planned = []
    for idx, item in enumerate(raw_tasks):
        mode = db.normalize_mode(item.get("mode", "ai_update"))
        if mode not in TASK_MODES:
            mode = "ai_update"
        t_str = str(item.get("time_hhmm", default_time)).strip()
        if not re.match(r"^\d{2}:\d{2}$", t_str):
            t_str = default_time
        planned.append({
            "name": str(item.get("name", f"Planned Commit {idx + 1}")).strip(),
            "mode": mode,
            "files": [str(f).strip().replace("\\", "/") for f in item.get("files", []) if str(f).strip()],
            "prompt": str(item.get("prompt", "")).strip(),
            "commit_message": str(item.get("commit_message", "")).strip(),
            "once_date": _next_allowed_date(item.get("day_offset", idx)),
            "time_hhmm": t_str,
            "include": True,
        })
    return planned


# ───────────────────────── Git Branch, Pull, Commit, Push, Diff, Revert ─────────────────────────

def ensure_branch(repo: Path, branch: str) -> None:
    if not branch:
        return
    head_check = run_git(["rev-parse", "--verify", "HEAD"], repo, check=False)
    if head_check.returncode != 0:
        run_git(["checkout", "-B", branch], repo)
        return
    current = run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo).stdout.strip()
    if current == branch:
        return
    exists = run_git(["rev-parse", "--verify", branch], repo, check=False).returncode == 0
    if exists:
        run_git(["checkout", branch], repo)
    else:
        run_git(["checkout", "-b", branch], repo)


def pull_branch_clean(repo: Path, branch: str) -> tuple[bool, str]:
    """Fast-forward pull from origin/<branch> cleanly when remote exists and is reachable."""
    rem = run_git(["remote", "get-url", "origin"], repo, check=False)
    if rem.returncode != 0:
        return False, "No origin remote configured"

    if run_git(["rev-parse", "--verify", "HEAD"], repo, check=False).returncode != 0:
        return False, "Unborn repository"

    target = branch.strip() or run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo).stdout.strip()
    fetch_res = run_git(["fetch", "origin", target], repo, check=False)
    if fetch_res.returncode != 0:
        err = (fetch_res.stderr or fetch_res.stdout).strip()
        low = err.lower()
        if "couldn't find remote ref" in low or "does not appear to be a git repository" in low:
            return False, f"Remote branch '{target}' does not exist yet"
        if any(h in low for h in NETWORK_ERR_HINTS):
            raise PushNetworkError(err[:300])
        raise RuntimeError(f"git fetch failed: {err[:300]}")

    merge_res = run_git(["merge", "--ff-only", "FETCH_HEAD"], repo, check=False)
    if merge_res.returncode != 0:
        err = (merge_res.stderr or merge_res.stdout).strip()
        raise RuntimeError(f"Cannot fast-forward cleanly from origin/{target}: {err[:300]}")
    return True, f"Pulled latest origin/{target}"


def build_commit_command(
    message: str,
    sign_off: bool = False,
    sign_off_by: str = "",
    gpg_sign: bool = False,
    only_paths: list[str] | None = None,
) -> list[str]:
    cmd = ["commit"]
    parts = [p.strip() for p in message.strip().split("\n\n") if p.strip()]
    if not parts:
        parts = ["chore: automated commit"]

    custom_by = sign_off_by.strip()
    if sign_off and custom_by:
        trailer = custom_by if custom_by.lower().startswith("signed-off-by:") else f"Signed-off-by: {custom_by}"
        if not any(trailer.lower() in p.lower() for p in parts):
            parts.append(trailer)
    elif sign_off:
        cmd.append("-s")

    if gpg_sign:
        cmd.append("-S")

    if only_paths:
        cmd.append("--only")

    for part in parts:
        cmd.extend(["-m", part])

    if only_paths:
        cmd.append("--")
        cmd.extend(only_paths)
    return cmd


def push_branch(repo: Path, branch: str) -> None:
    target = branch or run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo).stdout.strip()
    res = run_git(["push", "-u", "origin", target], repo, check=False)
    if res.returncode != 0:
        err = (res.stderr or res.stdout).strip()
        if any(h in err.lower() for h in NETWORK_ERR_HINTS):
            raise PushNetworkError(err[:300])
        raise RuntimeError(f"git push failed: {err[:300]}")


def get_commit_diff(repo_path: str, commit_hash: str) -> str:
    repo = Path(repo_path).resolve()
    if not (repo / ".git").exists():
        raise RuntimeError(f"Not a git repository: {repo}")
    res = run_git(["show", "--stat", "--patch", "--no-color", commit_hash], repo, check=False)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip()[:400])
    return res.stdout


def parse_unified_diff(diff_text: str) -> dict:
    """Split `git show --stat --patch` output into commit header and per-file patch sections."""
    header_lines: list[str] = []
    files: list[dict] = []
    current: dict | None = None

    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if current is not None:
                current["content"] = "".join(current.pop("_lines"))
                files.append(current)
            parts = line.strip().split(" b/", 1)
            path = parts[1] if len(parts) == 2 else line.strip().removeprefix("diff --git ")
            current = {"path": path, "additions": 0, "deletions": 0, "_lines": [line]}
        elif current is None:
            header_lines.append(line)
        else:
            current["_lines"].append(line)
            if line.startswith("+") and not line.startswith("+++ "):
                current["additions"] += 1
            elif line.startswith("-") and not line.startswith("--- "):
                current["deletions"] += 1

    if current is not None:
        current["content"] = "".join(current.pop("_lines"))
        files.append(current)

    return {
        "header": "".join(header_lines),
        "files": files,
        "total_additions": sum(f["additions"] for f in files),
        "total_deletions": sum(f["deletions"] for f in files),
    }


def revert_commit(
    repo_path: str,
    branch: str,
    commit_hash: str,
    auto_push: bool = False,
    sign_off: bool = False,
    sign_off_by: str = "",
    gpg_sign: bool = False,
) -> tuple[str, str, str]:
    """Revert a commit safely. Returns (revert_hash, revert_message, status: 'committed'|'push_pending')."""
    repo = Path(repo_path).resolve()
    if not (repo / ".git").exists():
        raise RuntimeError(f"Not a git repository: {repo}")

    dirty_unstaged = run_git(["diff", "--quiet"], repo, check=False).returncode != 0
    dirty_staged = run_git(["diff", "--cached", "--quiet"], repo, check=False).returncode != 0
    if dirty_unstaged or dirty_staged:
        raise RuntimeError("Working tree has uncommitted changes to tracked files. Commit or stash them before reverting.")

    if branch.strip():
        ensure_branch(repo, branch.strip())

    cmd = ["revert", "--no-edit"]
    parents_res = run_git(["rev-list", "--parents", "-n", "1", commit_hash], repo, check=False)
    if parents_res.returncode == 0 and len(parents_res.stdout.strip().split()) > 2:
        cmd.extend(["-m", "1"])

    if sign_off and not sign_off_by.strip():
        cmd.append("-s")
    if gpg_sign:
        cmd.append("-S")
    cmd.append(commit_hash)

    res = run_git(cmd, repo, check=False)
    if res.returncode != 0:
        run_git(["revert", "--abort"], repo, check=False)
        err = (res.stderr or res.stdout).strip()
        raise RevertConflictError(f"Revert conflict / error (aborted cleanly):\n{err[:400]}")

    if sign_off and sign_off_by.strip():
        raw_msg = run_git(["log", "-1", "--pretty=%B"], repo).stdout.strip()
        trailer = sign_off_by.strip()
        if not trailer.lower().startswith("signed-off-by:"):
            trailer = f"Signed-off-by: {trailer}"
        if trailer.lower() not in raw_msg.lower():
            amend_cmd = ["commit", "--amend", "-m", raw_msg, "-m", trailer]
            if gpg_sign:
                amend_cmd.append("-S")
            run_git(amend_cmd, repo)

    revert_hash = run_git(["rev-parse", "--short", "HEAD"], repo).stdout.strip()
    revert_msg = run_git(["log", "-1", "--pretty=%s"], repo).stdout.strip()

    status = "committed"
    if auto_push:
        try:
            push_branch(repo, branch.strip())
        except PushNetworkError:
            status = "push_pending"
    return revert_hash, revert_msg, status


def _restore_backups(repo: Path, backups: dict[str, bytes | None]) -> None:
    for rel, prev_bytes in backups.items():
        tp = safe_path(repo, rel)
        if prev_bytes is None:
            tp.unlink(missing_ok=True)
        else:
            tp.parent.mkdir(parents=True, exist_ok=True)
            tp.write_bytes(prev_bytes)


def _run_verify_or_rollback(repo: Path, verify_cmd: str, backups: dict[str, bytes | None]) -> None:
    cmd = (verify_cmd or "").strip()
    if not cmd:
        return
    v_res = subprocess.run(
        cmd, cwd=str(repo), shell=True, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW
    )
    if v_res.returncode != 0:
        _restore_backups(repo, backups)
        raise RuntimeError(f"Verify failed: {(v_res.stderr or v_res.stdout)[:300]}")


def _commit_isolated_paths(
    repo: Path,
    target_rels: list[str],
    commit_message: str,
    use_ai_msg: bool,
    project: dict,
    task: dict,
    cfg: dict,
    sign_off: bool,
    sign_off_by: str,
    gpg_sign: bool,
) -> tuple[str, str]:
    """Stage & commit ONLY target_rels, strictly isolated from unrelated staged files.
    Returns (commit_hash, full_subject) or ("", "") if target files have no diff.
    """
    cleaned = [r.strip().replace("\\", "/") for r in target_rels if r and r.strip()]
    is_wildcard = (not cleaned) or ("*" in cleaned)

    if is_wildcard:
        run_git(["add", "-A"], repo)
        staged_diff = run_git(["diff", "--cached"], repo, check=False).stdout
        if not staged_diff.strip():
            return "", ""
        msg = commit_message.strip()
        if not msg and use_ai_msg:
            msg = generate_commit_message(
                provider=project["provider"],
                model=project.get("model", ""),
                diff_text=staged_diff,
                user_hint=task.get("prompt", "") or task.get("name", ""),
                cfg=cfg,
            )
        if not msg:
            msg = f"chore: {task['name']}"
        cmd = build_commit_command(msg, sign_off=sign_off, sign_off_by=sign_off_by, gpg_sign=gpg_sign)
        res = run_git(cmd, repo, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"git commit failed: {(res.stderr or res.stdout).strip()[:400]}")
        return (
            run_git(["rev-parse", "--short", "HEAD"], repo).stdout.strip(),
            run_git(["log", "-1", "--pretty=%s"], repo).stdout.strip(),
        )

    unique_targets = list(dict.fromkeys(cleaned))
    for rel in unique_targets:
        safe_path(repo, rel)

    has_head = run_git(["rev-parse", "--verify", "HEAD"], repo, check=False).returncode == 0
    if has_head:
        untracked_res = run_git(["ls-files", "--others", "--exclude-standard", "--", *unique_targets], repo, check=False)
        untracked = [ln.strip() for ln in untracked_res.stdout.splitlines() if ln.strip()]
        if untracked:
            run_git(["add", "-N", "--", *untracked], repo)
        try:
            target_diff = run_git(["diff", "HEAD", "--", *unique_targets], repo, check=False).stdout
            if not target_diff.strip():
                if untracked:
                    run_git(["reset", "--", *untracked], repo, check=False)
                return "", ""

            msg = commit_message.strip()
            if not msg and use_ai_msg:
                msg = generate_commit_message(
                    provider=project["provider"],
                    model=project.get("model", ""),
                    diff_text=target_diff,
                    user_hint=task.get("prompt", "") or task.get("name", ""),
                    cfg=cfg,
                )
            if not msg:
                msg = f"chore: {task['name']}"

            cmd = build_commit_command(
                msg,
                sign_off=sign_off,
                sign_off_by=sign_off_by,
                gpg_sign=gpg_sign,
                only_paths=unique_targets,
            )
            res = run_git(cmd, repo, check=False)
            if res.returncode != 0:
                if untracked:
                    run_git(["reset", "--", *untracked], repo, check=False)
                raise RuntimeError(f"git commit failed: {(res.stderr or res.stdout).strip()[:400]}")
            return (
                run_git(["rev-parse", "--short", "HEAD"], repo).stdout.strip(),
                run_git(["log", "-1", "--pretty=%s"], repo).stdout.strip(),
            )
        except Exception:
            if untracked:
                run_git(["reset", "--", *untracked], repo, check=False)
            raise

    # Unborn repo (no HEAD commit yet): temporarily preserve any unrelated staged files
    prev_staged = [
        ln.strip() for ln in run_git(["diff", "--cached", "--name-only"], repo, check=False).stdout.splitlines()
        if ln.strip()
    ]
    unrelated_staged = [p for p in prev_staged if p not in set(unique_targets)]
    if unrelated_staged:
        run_git(["rm", "--cached", "--", *unrelated_staged], repo, check=False)
    try:
        for rel in unique_targets:
            if safe_path(repo, rel).exists():
                run_git(["add", "--", rel], repo)
        staged_diff = run_git(["diff", "--cached"], repo, check=False).stdout
        if not staged_diff.strip():
            return "", ""
        msg = commit_message.strip()
        if not msg and use_ai_msg:
            msg = generate_commit_message(
                provider=project["provider"],
                model=project.get("model", ""),
                diff_text=staged_diff,
                user_hint=task.get("prompt", "") or task.get("name", ""),
                cfg=cfg,
            )
        if not msg:
            msg = f"chore: {task['name']}"
        cmd = build_commit_command(msg, sign_off=sign_off, sign_off_by=sign_off_by, gpg_sign=gpg_sign)
        res = run_git(cmd, repo, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"git commit failed: {(res.stderr or res.stdout).strip()[:400]}")
        return (
            run_git(["rev-parse", "--short", "HEAD"], repo).stdout.strip(),
            run_git(["log", "-1", "--pretty=%s"], repo).stdout.strip(),
        )
    finally:
        if unrelated_staged:
            existing_unrel = [p for p in unrelated_staged if safe_path(repo, p).exists()]
            if existing_unrel:
                run_git(["add", "--", *existing_unrel], repo, check=False)


def parse_approved_preview(preview_json: str | None) -> dict | None:
    if not (preview_json or "").strip():
        return None
    try:
        data = json.loads(preview_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not data.get("approved"):
        return None
    files = [f for f in data.get("files", []) if f.get("include", True) and f.get("path")]
    if not files:
        return None
    return {
        "approved": True,
        "commit_message": str(data.get("commit_message", "")).strip(),
        "files": files,
    }


def execute_task(project: dict, task: dict, cfg: dict) -> dict:
    """Execute one task according to its mode: repo_stage, file_replace, or ai_update.
    Returns dict: {commit_hash, commit_message, final_status, commit_status, signed_off, gpg_signed}.
    """
    repo = Path(project["repo_path"]).resolve()
    if not (repo / ".git").exists():
        raise RuntimeError(f"Not a git repository: {repo}")

    branch = project.get("branch", "").strip()
    ensure_branch(repo, branch)

    mode = db.normalize_mode(task.get("mode"))
    rel_files = json.loads(task.get("files_json") or "[]")
    custom_msg = (task.get("commit_message") or "").strip()
    use_ai_msg = bool(task.get("use_ai_msg", False))
    sign_off = bool(task.get("sign_off", project.get("default_sign_off", 1)))
    sign_off_by = (task.get("sign_off_by") or "").strip()
    gpg_sign = bool(task.get("gpg_sign", project.get("default_gpg_sign", 0)))

    final_idle_or_done = "done" if task["schedule_type"] == "once" else "idle"

    def _empty_result() -> dict:
        return {
            "commit_hash": "",
            "commit_message": "",
            "final_status": final_idle_or_done,
            "commit_status": "",
            "signed_off": sign_off,
            "gpg_signed": gpg_sign,
        }

    commit_hash = ""
    full_subject = ""

    if mode == "repo_stage":
        commit_hash, full_subject = _commit_isolated_paths(
            repo=repo,
            target_rels=rel_files,
            commit_message=custom_msg,
            use_ai_msg=use_ai_msg,
            project=project,
            task=task,
            cfg=cfg,
            sign_off=sign_off,
            sign_off_by=sign_off_by,
            gpg_sign=gpg_sign,
        )

    elif mode == "file_replace":
        replacements = json.loads(task.get("replacements_json") or "[]")
        if not replacements:
            raise RuntimeError("No replacement file pairs configured for this task.")

        try:
            pulled, pmsg = pull_branch_clean(repo, branch)
            if pulled:
                db.add_log("INFO", f"[{project['name']}] {pmsg}")
        except PushNetworkError as exc:
            db.add_log("WARN", f"[{project['name']}] Offline during pre-replace pull; continuing locally ({exc})")

        staged_payloads: list[tuple[str, bytes]] = []
        for item in replacements:
            target_rel = str(item.get("target_rel", "")).strip().replace("\\", "/")
            if not target_rel:
                raise RuntimeError("Replacement pair is missing target repo path.")
            safe_path(repo, target_rel)
            if item.get("storage_mode", "vault") == "vault":
                vrel = str(item.get("vault_rel", "")).strip()
                if not vrel:
                    raise RuntimeError(f"Missing Vault snapshot for '{target_rel}'. Re-save or re-snapshot the task.")
                src_path = db.resolve_vault_file(vrel)
            else:
                src_path = Path(str(item.get("source_path", "")).strip())
            if not src_path.is_file():
                raise RuntimeError(f"Replacement source file not found: {src_path}")
            staged_payloads.append((target_rel, src_path.read_bytes()))

        backups: dict[str, bytes | None] = {}
        target_rels: list[str] = []
        try:
            for target_rel, data_bytes in staged_payloads:
                tpath = safe_path(repo, target_rel)
                if target_rel not in backups:
                    backups[target_rel] = tpath.read_bytes() if tpath.exists() else None
                tpath.parent.mkdir(parents=True, exist_ok=True)
                tpath.write_bytes(data_bytes)
                target_rels.append(target_rel)

            _run_verify_or_rollback(repo, project.get("verify_cmd", ""), backups)

            commit_hash, full_subject = _commit_isolated_paths(
                repo=repo,
                target_rels=target_rels,
                commit_message=custom_msg,
                use_ai_msg=use_ai_msg,
                project=project,
                task=task,
                cfg=cfg,
                sign_off=sign_off,
                sign_off_by=sign_off_by,
                gpg_sign=gpg_sign,
            )
        except Exception:
            _restore_backups(repo, backups)
            raise

    elif mode == "ai_update":
        approved_preview = parse_approved_preview(task.get("preview_json"))
        backups: dict[str, bytes | None] = {}
        changed_rels: list[str] = []
        commit_message = custom_msg

        try:
            if approved_preview is not None:
                for fitem in approved_preview["files"]:
                    rel = str(fitem["path"]).strip().replace("\\", "/")
                    tpath = safe_path(repo, rel)
                    if rel not in backups:
                        backups[rel] = tpath.read_bytes() if tpath.exists() else None
                    tpath.parent.mkdir(parents=True, exist_ok=True)
                    tpath.write_text(str(fitem.get("proposed", "")), encoding="utf-8")
                    changed_rels.append(rel)
                if not commit_message:
                    commit_message = approved_preview.get("commit_message", "")
            else:
                threshold = int(cfg.get("patch_line_threshold", 250))
                file_entries = []
                for rel in rel_files:
                    if rel == "*":
                        continue
                    p = safe_path(repo, rel)
                    text = p.read_text(encoding="utf-8") if p.exists() else ""
                    lc = len(text.splitlines())
                    fmode = "patch" if (p.exists() and lc > threshold) else "full"
                    file_entries.append({"path": rel, "mode": fmode, "lines": lc, "content": text})

                result = call_llm_edits(
                    provider=project["provider"],
                    model=project.get("model", ""),
                    prompt=task["prompt"],
                    file_entries=file_entries,
                    cfg=cfg,
                )
                changes = result.get("changes", [])
                if not changes:
                    return _empty_result()

                for ch in changes:
                    rel = str(ch["path"]).strip().replace("\\", "/")
                    tpath = safe_path(repo, rel)
                    if rel not in backups:
                        backups[rel] = tpath.read_bytes() if tpath.exists() else None
                    ch_mode = ch.get("mode", "patch" if ch.get("patch") else "full")
                    if ch_mode == "patch" or (ch.get("patch") and "content" not in ch):
                        patcher.apply_patch_file(tpath, ch["patch"])
                    else:
                        tpath.parent.mkdir(parents=True, exist_ok=True)
                        tpath.write_text(ch["content"], encoding="utf-8")
                    changed_rels.append(rel)

                if not commit_message:
                    commit_message = str(result.get("commit_message", "")).strip()

            _run_verify_or_rollback(repo, project.get("verify_cmd", ""), backups)

            commit_hash, full_subject = _commit_isolated_paths(
                repo=repo,
                target_rels=changed_rels,
                commit_message=commit_message or f"chore: {task['name']}",
                use_ai_msg=False,
                project=project,
                task=task,
                cfg=cfg,
                sign_off=sign_off,
                sign_off_by=sign_off_by,
                gpg_sign=gpg_sign,
            )
        except Exception:
            _restore_backups(repo, backups)
            raise
    else:
        raise ValueError(f"Unknown task mode: {mode}")

    if not commit_hash:
        return _empty_result()

    commit_status = "committed"
    final_status = final_idle_or_done
    if project.get("auto_push"):
        try:
            push_branch(repo, branch)
        except PushNetworkError:
            commit_status = "push_pending"
            final_status = "push_pending"

    return {
        "commit_hash": commit_hash,
        "commit_message": full_subject,
        "final_status": final_status,
        "commit_status": commit_status,
        "signed_off": sign_off,
        "gpg_signed": gpg_sign,
    }
