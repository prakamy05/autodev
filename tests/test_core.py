import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Isolate DB, Vault & config into a temp directory before importing db
TMP_APP = Path(tempfile.mkdtemp(prefix="autodev_test_"))
os.environ["APPDATA"] = str(TMP_APP)

import agent
import db
import patcher
import scheduler
import ui_theme


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=str(cwd), text=True).strip()


class TestPatcher(unittest.TestCase):
    def test_exact_and_crlf_preservation(self):
        orig = "def add(a, b):\r\n    return a + b\r\n\r\ndef sub(a, b):\r\n    return a - b\r\n"
        patch = (
            "<<<<<<< SEARCH\n"
            "def add(a, b):\n"
            "    return a + b\n"
            "=======\n"
            "def add(a: int, b: int) -> int:\n"
            "    return a + b\n"
            ">>>>>>> REPLACE\n"
        )
        out = patcher.apply_patch_text(orig, patch)
        self.assertIn("def add(a: int, b: int) -> int:\r\n", out)
        self.assertIsNone(re.search(r"(?<!\r)\n", out))

    def test_ambiguous_rejected(self):
        orig = "x = 1\ny = 2\nx = 1\n"
        patch = "<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n"
        with self.assertRaises(patcher.PatchError):
            patcher.apply_patch_text(orig, patch)


class TestDbModesAndScheduler(unittest.TestCase):
    def setUp(self):
        db.DB_PATH = TMP_APP / "test.db"
        db.CONFIG_PATH = TMP_APP / "config.json"
        if db.DB_PATH.exists():
            db.DB_PATH.unlink()
        vdir = TMP_APP / "vault"
        if vdir.exists():
            shutil.rmtree(vdir)
        db.init_db()

    def test_theme_palettes_complete(self):
        dark = ui_theme.get_palette("dark")
        light = ui_theme.get_palette("light")
        self.assertEqual(set(dark.keys()), set(light.keys()))
        self.assertEqual(set(dark["status_tags"].keys()), set(light["status_tags"].keys()))

    def test_crud_legacy_migration_and_commit_history(self):
        pid = db.upsert_project({"name": "Demo", "repo_path": str(TMP_APP), "branch": "main", "provider": "gemini"})
        tid = db.upsert_task({
            "project_id": pid,
            "name": "Stage readme",
            "mode": "stage_direct",
            "files_json": '["README.md"]',
            "commit_message": "docs: add readme",
            "use_ai_msg": False,
            "sign_off": True,
            "schedule_type": "weekly",
            "days_json": json.dumps([datetime.now().weekday()]),
            "time_hhmm": "00:01",
            "enabled": True,
        })
        task = db.get_task(tid)
        self.assertEqual(task["mode"], "repo_stage")
        self.assertEqual(task["commit_message"], "docs: add readme")
        self.assertEqual(task["sign_off"], 1)

        cid = db.record_commit(pid, "abc1234", "docs: add readme", mode="repo_stage", task_id=tid, signed_off=True)
        cm = db.get_commit(cid)
        self.assertEqual(cm["commit_hash"], "abc1234")
        self.assertEqual(cm["signed_off"], 1)

    def test_file_replace_vault_snapshot_duplicate_and_cleanup(self):
        pid = db.upsert_project({"name": "Demo", "repo_path": str(TMP_APP), "branch": "main", "provider": "gemini"})
        ext_src = TMP_APP / "external_draft.py"
        ext_src.write_text("VERSION = 1\n", encoding="utf-8")

        tid1 = db.upsert_task({
            "project_id": pid,
            "name": "Day 1 replace",
            "mode": "file_replace",
            "replacements_json": json.dumps([{
                "target_rel": "app/config.py",
                "source_path": str(ext_src),
                "storage_mode": "vault",
            }]),
            "commit_message": "chore: day 1 config",
        })

        ext_src.write_text("VERSION = 2\n", encoding="utf-8")
        tid2 = db.upsert_task({
            "project_id": pid,
            "name": "Day 2 replace",
            "mode": "file_replace",
            "replacements_json": json.dumps([{
                "target_rel": "app/config.py",
                "source_path": str(ext_src),
                "storage_mode": "vault",
            }]),
            "commit_message": "chore: day 2 config",
        })

        # Delete original external file; Vault copies stay independent and intact
        ext_src.unlink()
        r1 = json.loads(db.get_task(tid1)["replacements_json"])[0]
        r2 = json.loads(db.get_task(tid2)["replacements_json"])[0]
        self.assertEqual(db.resolve_vault_file(r1["vault_rel"]).read_text(encoding="utf-8"), "VERSION = 1\n")
        self.assertEqual(db.resolve_vault_file(r2["vault_rel"]).read_text(encoding="utf-8"), "VERSION = 2\n")

        # Duplicating Day 1 clones its vault snapshot cleanly into its own task folder
        tid_dup = db.duplicate_task(tid1)
        self.assertIsNotNone(tid_dup)
        dup_task = db.get_task(tid_dup)
        self.assertEqual(dup_task["enabled"], 0)
        r_dup = json.loads(dup_task["replacements_json"])[0]
        self.assertNotEqual(r_dup["vault_rel"], r1["vault_rel"])
        self.assertEqual(db.resolve_vault_file(r_dup["vault_rel"]).read_text(encoding="utf-8"), "VERSION = 1\n")

        vault_path_1 = db.resolve_vault_file(r1["vault_rel"])
        db.delete_task(tid1)
        self.assertFalse(vault_path_1.exists())
        self.assertTrue(db.resolve_vault_file(r_dup["vault_rel"]).exists())

    def test_task_needs_cloud_across_three_modes(self):
        proj = {"provider": "gemini"}
        self.assertFalse(scheduler._task_needs_cloud({"mode": "repo_stage", "commit_message": "feat: x", "use_ai_msg": 0}, proj))
        self.assertTrue(scheduler._task_needs_cloud({"mode": "repo_stage", "commit_message": "", "use_ai_msg": 1}, proj))
        self.assertFalse(scheduler._task_needs_cloud({"mode": "repo_stage", "commit_message": "manual", "use_ai_msg": 1}, proj))

        self.assertFalse(scheduler._task_needs_cloud({"mode": "file_replace", "commit_message": "chore: swap", "use_ai_msg": 0}, proj))
        self.assertTrue(scheduler._task_needs_cloud({"mode": "file_replace", "commit_message": "", "use_ai_msg": 1}, proj))

        approved = json.dumps({"approved": True, "commit_message": "feat: ok", "files": [{"path": "a.py", "proposed": "x=1", "include": True}]})
        self.assertFalse(scheduler._task_needs_cloud({"mode": "ai_update", "preview_json": approved}, proj))
        self.assertTrue(scheduler._task_needs_cloud({"mode": "ai_update", "preview_json": ""}, proj))
        self.assertFalse(scheduler._task_needs_cloud({"mode": "ai_update", "preview_json": ""}, {"provider": "ollama"}))

    def test_ai_preview_generation_in_memory(self):
        repo = TMP_APP / "preview_repo"
        repo.mkdir(exist_ok=True)
        (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

        fake_llm = {
            "commit_message": "feat(calc): add type hints",
            "changes": [{
                "path": "calc.py",
                "mode": "full",
                "content": "def add(a: int, b: int) -> int:\n    return a + b\n",
            }],
        }
        proj = {"repo_path": str(repo), "provider": "gemini", "model": ""}
        with mock.patch.object(agent, "call_llm_edits", return_value=fake_llm):
            prev = agent.preview_ai_update(proj, "Add type hints", ["calc.py"], db.load_config())

        self.assertFalse(prev["approved"])
        self.assertEqual(prev["commit_message"], "feat(calc): add type hints")
        self.assertEqual(len(prev["files"]), 1)
        self.assertEqual(prev["files"][0]["additions"], 1)
        self.assertEqual(prev["files"][0]["deletions"], 1)
        self.assertEqual((repo / "calc.py").read_text(encoding="utf-8"), "def add(a, b):\n    return a + b\n")

    def test_build_commit_command_signoff_and_isolated_paths(self):
        cmd_s = agent.build_commit_command("feat: add api\n\nAdds endpoint", sign_off=True)
        self.assertIn("-s", cmd_s)
        self.assertEqual(cmd_s.count("-m"), 2)

        cmd_custom = agent.build_commit_command(
            "feat: add api",
            sign_off=True,
            sign_off_by="Alice Dev <alice@example.com>",
            gpg_sign=True,
            only_paths=["src/a.py", "src/b.py"],
        )
        self.assertNotIn("-s", cmd_custom)
        self.assertIn("-S", cmd_custom)
        self.assertIn("--only", cmd_custom)
        self.assertIn("Signed-off-by: Alice Dev <alice@example.com>", cmd_custom)
        self.assertEqual(cmd_custom[-3:], ["--", "src/a.py", "src/b.py"])

    def test_parse_unified_diff(self):
        sample = (
            "commit abc1234\nAuthor: Dev <dev@example.com>\nDate: Mon\n\n"
            "diff --git a/a.py b/a.py\n"
            "--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,2 @@\n-old\n+new\n context\n"
            "diff --git a/dir/b.py b/dir/b.py\n"
            "--- a/dir/b.py\n+++ b/dir/b.py\n@@ -1 +1,2 @@\n keep\n+added\n"
        )
        parsed = agent.parse_unified_diff(sample)
        self.assertEqual(len(parsed["files"]), 2)
        self.assertEqual(parsed["files"][0]["path"], "a.py")
        self.assertEqual(parsed["files"][0]["additions"], 1)
        self.assertEqual(parsed["files"][0]["deletions"], 1)
        self.assertEqual(parsed["files"][1]["path"], "dir/b.py")
        self.assertEqual(parsed["total_additions"], 2)
        self.assertEqual(parsed["total_deletions"], 1)

    @unittest.skipUnless(shutil.which("git"), "git binary not installed in test environment")
    def test_three_modes_isolated_commit_diff_and_revert(self):
        repo = TMP_APP / "repo"
        if repo.exists():
            shutil.rmtree(repo)
        repo.mkdir(exist_ok=True)
        agent.init_repo(repo, "main")
        _git(repo, "config", "user.name", "Test Bot")
        _git(repo, "config", "user.email", "bot@example.com")

        (repo / "base.txt").write_text("hello\n", encoding="utf-8")
        _git(repo, "add", "base.txt")
        _git(repo, "commit", "-m", "chore: init")

        (repo / "unrelated_staged.txt").write_text("keep staged\n", encoding="utf-8")
        _git(repo, "add", "unrelated_staged.txt")

        (repo / "feature.py").write_text("print('hi')\n", encoding="utf-8")
        proj = {
            "id": 1, "name": "Demo", "repo_path": str(repo), "branch": "main",
            "provider": "gemini", "model": "", "auto_push": 0, "verify_cmd": "",
            "default_sign_off": 1, "default_gpg_sign": 0,
        }
        task1 = {
            "id": 1, "name": "Stage feature", "mode": "repo_stage", "prompt": "",
            "files_json": '["feature.py"]', "commit_message": "feat: add feature script",
            "use_ai_msg": 0, "sign_off": 1, "sign_off_by": "Custom Signer <signer@example.com>",
            "gpg_sign": 0, "schedule_type": "once",
        }
        res1 = agent.execute_task(proj, task1, db.load_config())
        self.assertTrue(res1["commit_hash"])
        diff1 = agent.get_commit_diff(str(repo), res1["commit_hash"])
        self.assertIn("Signed-off-by: Custom Signer <signer@example.com>", diff1)
        self.assertIn("+print('hi')", diff1)
        self.assertNotIn("unrelated_staged.txt", diff1)
        self.assertIn("unrelated_staged.txt", _git(repo, "diff", "--cached", "--name-only"))
        _git(repo, "reset", "--", "unrelated_staged.txt")

        ext = TMP_APP / "ext_v2.py"
        ext.write_text("print('v2')\n", encoding="utf-8")
        pid = db.upsert_project(proj)
        tid2 = db.upsert_task({
            "project_id": pid, "name": "Replace feature", "mode": "file_replace",
            "replacements_json": json.dumps([{"target_rel": "feature.py", "source_path": str(ext), "storage_mode": "vault"}]),
            "commit_message": "feat: replace feature with v2", "schedule_type": "once",
        })
        ext.unlink()
        res2 = agent.execute_task(proj, db.get_task(tid2), db.load_config())
        self.assertIn("+print('v2')", agent.get_commit_diff(str(repo), res2["commit_hash"]))

        preview = json.dumps({
            "approved": True,
            "commit_message": "feat: ai approved v3",
            "files": [{"path": "feature.py", "proposed": "print('v3')\n", "include": True}],
        })
        task3 = {
            "id": 3, "name": "AI update", "mode": "ai_update", "prompt": "v3",
            "files_json": '["feature.py"]', "commit_message": "", "preview_json": preview,
            "sign_off": 1, "sign_off_by": "", "gpg_sign": 0, "schedule_type": "once",
        }
        res3 = agent.execute_task(proj, task3, db.load_config())
        self.assertEqual(res3["commit_message"], "feat: ai approved v3")
        self.assertEqual((repo / "feature.py").read_text(encoding="utf-8"), "print('v3')\n")

        rhash, rmsg, rstatus = agent.revert_commit(str(repo), "main", res3["commit_hash"], auto_push=False, sign_off=True)
        self.assertTrue(rhash)
        self.assertIn("Revert", rmsg)
        self.assertEqual(rstatus, "committed")
        self.assertEqual((repo / "feature.py").read_text(encoding="utf-8"), "print('v2')\n")

    def test_due_slot_once(self):
        past = datetime.now() - timedelta(minutes=5)
        t = {
            "enabled": 1,
            "status": "idle",
            "schedule_type": "once",
            "once_date": past.date().isoformat(),
            "time_hhmm": past.strftime("%H:%M"),
            "last_scheduled_slot": "",
        }
        slot = scheduler.latest_due_slot(t, datetime.now())
        self.assertIsNotNone(slot)


if __name__ == "__main__":
    unittest.main(verbosity=2)
