import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

import agent
import db


def latest_due_slot(task: dict, now: datetime) -> str | None:
    if not task["enabled"] or task["status"] in ("running", "queued", "pending_network", "push_pending", "done"):
        return None

    hh, mm = map(int, task["time_hhmm"].split(":"))

    if task["schedule_type"] == "once":
        if not task["once_date"]:
            return None
        slot = datetime.fromisoformat(f"{task['once_date']}T{hh:02d}:{mm:02d}:00")
        slot_str = slot.strftime("%Y-%m-%dT%H:%M")
        if slot <= now and slot_str != task["last_scheduled_slot"]:
            return slot_str
        return None

    created_dt = datetime.fromisoformat(task["created_at"])
    days = set(json.loads(task["days_json"] or "[]"))
    if not days:
        return None

    for back in range(7):
        day = now.date() - timedelta(days=back)
        if day.weekday() not in days:
            continue
        slot = datetime.combine(day, dtime(hh, mm))
        if slot <= now and slot >= created_dt:
            slot_str = slot.strftime("%Y-%m-%dT%H:%M")
            if slot_str != task["last_scheduled_slot"]:
                return slot_str
            return None
    return None


def _task_needs_cloud(task: dict, proj: dict) -> bool:
    if agent.PROVIDERS[proj["provider"]]["local"]:
        return False

    mode = db.normalize_mode(task.get("mode"))
    has_manual_msg = bool((task.get("commit_message") or "").strip())
    use_ai_msg = bool(task.get("use_ai_msg", False))

    if mode in ("repo_stage", "file_replace"):
        return use_ai_msg and not has_manual_msg

    if mode == "ai_update":
        # Pre-approved previews apply 100% offline with zero LLM calls
        if agent.parse_approved_preview(task.get("preview_json")) is not None:
            return False
        return True

    return True


class LocalScheduler:
    def __init__(self):
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._proj_locks: dict[int, threading.Lock] = {}
        self._meta_lock = threading.Lock()
        self._in_flight_tasks: set[int] = set()
        self._in_flight_commits: set[int] = set()
        self.online: bool = False
        self.was_online: bool = False
        self.ui_version: int = 0

    def _bump(self) -> None:
        with self._meta_lock:
            self.ui_version += 1

    def get_project_lock(self, project_id: int) -> threading.Lock:
        with self._meta_lock:
            return self._proj_locks.setdefault(int(project_id), threading.Lock())

    def start(self) -> None:
        cfg = db.load_config()
        self._executor = ThreadPoolExecutor(max_workers=max(1, int(cfg.get("max_parallel", 4))))
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._executor:
            self._executor.shutdown(wait=False, cancel_futures=True)

    def wake(self) -> None:
        self._wake.set()

    def trigger_now(self, task_id: int) -> None:
        task = db.get_task(task_id)
        if not task:
            return
        now_slot = datetime.now().strftime("%Y-%m-%dT%H:%M")
        db.update_task_fields(task_id, status="pending_network", pending_slot=now_slot, last_error="")
        db.add_log("INFO", f"Queued manual run for '{task['name']}'")
        self._bump()
        self.wake()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:
                db.add_log("ERROR", f"Scheduler tick error: {exc}")
            poll = max(5, int(db.load_config().get("poll_seconds", 15)))
            self._wake.wait(timeout=poll)
            self._wake.clear()

    def _tick(self) -> None:
        cfg = db.load_config()
        now = datetime.now()
        online_now = agent.is_internet_up()
        self.online = online_now

        if online_now and not self.was_online:
            db.add_log("INFO", "Internet detected — checking pending queue")
        elif not online_now and self.was_online:
            db.add_log("WARN", "Internet offline — cloud tasks stay Pending until restored")
        self.was_online = online_now
        self._bump()

        # 1. Detect newly due or missed day/time slots
        for t in db.list_tasks():
            slot = latest_due_slot(t, now)
            if slot:
                db.update_task_fields(
                    t["id"],
                    status="pending_network",
                    pending_slot=slot,
                    last_scheduled_slot=slot,
                    last_error="",
                )
                db.add_log("INFO", f"Slot due ({slot}): '{t['name']}' marked pending")
                self._bump()

        # 2. Dispatch eligible pending_network / push_pending tasks in parallel
        for t in db.list_tasks():
            tid = t["id"]
            if t["status"] not in ("pending_network", "push_pending"):
                continue
            with self._meta_lock:
                if tid in self._in_flight_tasks:
                    continue

            proj = db.get_project(t["project_id"])
            if not proj:
                continue

            if t["status"] == "push_pending":
                if not online_now:
                    continue
                self._submit_task(tid, self._do_push_task, proj, t)
                continue

            if _task_needs_cloud(t, proj) and not agent.is_provider_online(proj["provider"], cfg):
                continue

            self._submit_task(tid, self._do_execute, proj, t, cfg)

        # 3. Retry any push_pending revert/manual commits not already tracked by a push_pending task
        if online_now:
            active_push_task_ids = {
                t["id"] for t in db.list_tasks() if t["status"] in ("push_pending", "queued", "running")
            }
            for cm in db.list_commits(limit=100):
                cid = cm["id"]
                if cm["status"] != "push_pending":
                    continue
                if cm.get("task_id") in active_push_task_ids:
                    continue
                with self._meta_lock:
                    if cid in self._in_flight_commits:
                        continue
                proj = db.get_project(cm["project_id"])
                if not proj:
                    continue
                with self._meta_lock:
                    self._in_flight_commits.add(cid)
                self._executor.submit(self._run_commit_guard, cid, proj, cm)

    def _submit_task(self, task_id: int, fn, *args) -> None:
        with self._meta_lock:
            self._in_flight_tasks.add(task_id)
        db.update_task_fields(task_id, status="queued")
        self._bump()
        self._executor.submit(self._run_task_guard, task_id, fn, *args)

    def _run_task_guard(self, task_id: int, fn, *args) -> None:
        try:
            fn(*args)
        finally:
            with self._meta_lock:
                self._in_flight_tasks.discard(task_id)
            self._bump()

    def _run_commit_guard(self, commit_id: int, proj: dict, cm: dict) -> None:
        try:
            lock = self.get_project_lock(proj["id"])
            with lock:
                agent.push_branch(Path(proj["repo_path"]).resolve(), proj.get("branch", "").strip())
                new_status = "revert_commit" if cm.get("reverts_hash") else "committed"
                db.update_commit_fields(commit_id, status=new_status, last_error="")
                db.add_log("OK", f"[{proj['name']}] Pushed pending commit {cm['commit_hash']}")
        except agent.PushNetworkError as exc:
            db.update_commit_fields(commit_id, last_error=f"Waiting for internet: {exc}"[:300])
        except Exception as exc:
            db.update_commit_fields(commit_id, last_error=str(exc)[:300])
            db.add_log("ERROR", f"[{proj['name']}] Push retry failed for {cm['commit_hash']}: {exc}")
        finally:
            with self._meta_lock:
                self._in_flight_commits.discard(commit_id)
            self._bump()

    def _do_execute(self, proj: dict, task: dict, cfg: dict) -> None:
        lock = self.get_project_lock(proj["id"])
        with lock:
            db.update_task_fields(task["id"], status="running", last_error="")
            self._bump()
            try:
                res = agent.execute_task(proj, task, cfg)
                chash = res["commit_hash"]
                final_status = res["final_status"]

                if chash:
                    db.record_commit(
                        project_id=proj["id"],
                        task_id=task["id"],
                        task_name=task["name"],
                        commit_hash=chash,
                        commit_message=res["commit_message"],
                        mode=task.get("mode", "repo_stage"),
                        signed_off=res["signed_off"],
                        gpg_signed=res["gpg_signed"],
                        status=res["commit_status"],
                        last_error="" if res["commit_status"] != "push_pending" else "Committed locally; waiting for internet to push",
                    )

                db.update_task_fields(
                    task["id"],
                    status=final_status,
                    last_commit=chash or task["last_commit"],
                    last_error="" if final_status != "push_pending" else "Committed locally; waiting for internet to push",
                )
                label = f"commit {chash}" if chash else "no staged diff"
                db.add_log("OK", f"[{proj['name']}] '{task['name']}' -> {label} ({final_status})")
            except agent.NetworkUnavailableError as exc:
                db.update_task_fields(
                    task["id"],
                    status="pending_network",
                    last_error=f"Waiting for internet: {exc}"[:300],
                )
                db.add_log("WARN", f"[{proj['name']}] '{task['name']}' stayed pending: {exc}")
            except Exception as exc:
                db.update_task_fields(task["id"], status="failed", last_error=str(exc)[:400])
                db.add_log("ERROR", f"[{proj['name']}] '{task['name']}' failed: {exc}")

    def _do_push_task(self, proj: dict, task: dict) -> None:
        lock = self.get_project_lock(proj["id"])
        with lock:
            try:
                agent.push_branch(Path(proj["repo_path"]).resolve(), proj.get("branch", "").strip())
                final_status = "done" if task["schedule_type"] == "once" else "idle"
                db.update_task_fields(task["id"], status=final_status, last_error="")
                for cm in db.list_commits(project_id=proj["id"], limit=50):
                    if cm["status"] == "push_pending":
                        new_cm_status = "revert_commit" if cm.get("reverts_hash") else "committed"
                        db.update_commit_fields(cm["id"], status=new_cm_status, last_error="")
                db.add_log("OK", f"[{proj['name']}] Pushed pending commit {task['last_commit']}")
            except agent.PushNetworkError as exc:
                db.update_task_fields(
                    task["id"],
                    status="push_pending",
                    last_error=f"Waiting for internet to push: {exc}"[:300],
                )
            except Exception as exc:
                db.update_task_fields(task["id"], status="failed", last_error=str(exc)[:400])
                db.add_log("ERROR", f"[{proj['name']}] Pending push failed: {exc}")
