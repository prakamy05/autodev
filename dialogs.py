import copy
import difflib
import json
import threading
import tkinter as tk
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import agent
import db
import ui_theme

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MODE_LABEL_TO_KEY = {label: key for key, label in agent.TASK_MODES.items()}
MODE_KEY_TO_LABEL = agent.TASK_MODES


class ProjectDialog(tk.Toplevel):
    def __init__(self, parent, project=None, on_save=None):
        super().__init__(parent)
        self.title("Repository Settings")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        ui_theme.style_toplevel(self)
        self.project = project
        self.on_save = on_save
        cfg = db.load_config()

        f = ttk.Frame(self, padding=16)
        f.pack(fill="both", expand=True)
        pad = {"padx": 6, "pady": 5}

        self.name_var = tk.StringVar(value=project["name"] if project else "")
        self.path_var = tk.StringVar(value=project["repo_path"] if project else "")
        self.branch_var = tk.StringVar(value=project["branch"] if project else cfg.get("default_branch", "autodev/scheduled"))
        self.provider_var = tk.StringVar(value=project["provider"] if project else cfg.get("default_provider", "gemini"))
        self.model_var = tk.StringVar(
            value=project["model"] if project else cfg.get("default_model", agent.PROVIDERS["gemini"]["default_model"])
        )
        self.verify_var = tk.StringVar(value=project["verify_cmd"] if project else "")
        self.autopush_var = tk.BooleanVar(value=bool(project["auto_push"]) if project else bool(cfg.get("default_auto_push", True)))
        self.signoff_var = tk.BooleanVar(
            value=bool(project.get("default_sign_off", cfg.get("default_sign_off", True)))
            if project else bool(cfg.get("default_sign_off", True))
        )
        self.gpg_var = tk.BooleanVar(
            value=bool(project.get("default_gpg_sign", cfg.get("default_gpg_sign", False)))
            if project else bool(cfg.get("default_gpg_sign", False))
        )

        ttk.Label(f, text="Display Name").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(f, textvariable=self.name_var, width=44).grid(row=0, column=1, columnspan=2, sticky="ew", **pad)

        ttk.Label(f, text="Local Folder").grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(f, textvariable=self.path_var, width=34).grid(row=1, column=1, sticky="ew", **pad)
        ttk.Button(f, text="Browse...", command=self._browse).grid(row=1, column=2, **pad)

        ttk.Label(f, text="Target Branch").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(f, textvariable=self.branch_var, width=44).grid(row=2, column=1, columnspan=2, sticky="ew", **pad)

        ttk.Label(f, text="LLM Provider").grid(row=3, column=0, sticky="w", **pad)
        cb = ttk.Combobox(f, textvariable=self.provider_var, values=list(agent.PROVIDERS.keys()), state="readonly", width=20)
        cb.grid(row=3, column=1, sticky="w", **pad)
        cb.bind("<<ComboboxSelected>>", lambda _e: self.model_var.set(agent.PROVIDERS[self.provider_var.get()]["default_model"]))

        ttk.Label(f, text="Model ID").grid(row=4, column=0, sticky="w", **pad)
        ttk.Entry(f, textvariable=self.model_var, width=44).grid(row=4, column=1, columnspan=2, sticky="ew", **pad)

        ttk.Label(f, text="Verify Cmd (opt.)").grid(row=5, column=0, sticky="w", **pad)
        ttk.Entry(f, textvariable=self.verify_var, width=44).grid(row=5, column=1, columnspan=2, sticky="ew", **pad)

        ttk.Checkbutton(f, text="Auto-push commits to origin", variable=self.autopush_var, style="Bg.TCheckbutton").grid(row=6, column=1, columnspan=2, sticky="w", **pad)
        ttk.Checkbutton(f, text="Default Sign-off (-s / Signed-off-by trailer)", variable=self.signoff_var, style="Bg.TCheckbutton").grid(row=7, column=1, columnspan=2, sticky="w", **pad)
        ttk.Checkbutton(f, text="Default GPG/SSH Commit Sign (-S)", variable=self.gpg_var, style="Bg.TCheckbutton").grid(row=8, column=1, columnspan=2, sticky="w", **pad)

        btns = ttk.Frame(f)
        btns.grid(row=9, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left", padx=4)
        ttk.Button(btns, text="Save Repository", style="Accent.TButton", command=self._save).pack(side="left", padx=4)

        self.bind("<Escape>", lambda _e: self.destroy())
        ui_theme.center_window(self, parent)

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(title="Select Local Git Repository", parent=self)
        if chosen:
            p = Path(chosen)
            if not (p / ".git").exists():
                if messagebox.askyesno("Not a Git Repo", "Initialize a Git repository in this folder?", parent=self):
                    agent.init_repo(p)
            self.path_var.set(str(p))
            if not self.name_var.get().strip():
                self.name_var.set(p.name)

    def _save(self) -> None:
        if not self.name_var.get().strip() or not self.path_var.get().strip():
            messagebox.showwarning("Missing Fields", "Enter a display name and folder path.", parent=self)
            return
        db.upsert_project({
            "id": self.project["id"] if self.project else None,
            "name": self.name_var.get().strip(),
            "repo_path": self.path_var.get().strip(),
            "branch": self.branch_var.get().strip(),
            "provider": self.provider_var.get(),
            "model": self.model_var.get().strip(),
            "auto_push": self.autopush_var.get(),
            "verify_cmd": self.verify_var.get().strip(),
            "default_sign_off": self.signoff_var.get(),
            "default_gpg_sign": self.gpg_var.get(),
        })
        if self.on_save:
            self.on_save()
        self.destroy()


class ReplacementPairDialog(tk.Toplevel):
    """Add or edit one (Target Repo File <- External Replacement File) pair."""

    def __init__(self, parent, repo_path: str, existing: dict | None = None, on_save=None):
        super().__init__(parent)
        self.title("External Replacement File Pair")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        ui_theme.style_toplevel(self)
        self.repo_root = Path(repo_path).resolve()
        self.existing = existing or {}
        self.on_save = on_save

        f = ttk.Frame(self, padding=16)
        f.pack(fill="both", expand=True)
        pad = {"padx": 6, "pady": 4}

        self.target_var = tk.StringVar(value=self.existing.get("target_rel", ""))
        self.source_var = tk.StringVar(value=self.existing.get("source_path", ""))
        self.storage_var = tk.StringVar(value=self.existing.get("storage_mode", "vault"))

        ttk.Label(f, text="Target File in Repo").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(f, textvariable=self.target_var, width=42).grid(row=0, column=1, sticky="ew", **pad)
        ttk.Button(f, text="Pick in Repo...", command=self._pick_target).grid(row=0, column=2, **pad)
        ttk.Label(
            f,
            text="Existing file to overwrite, or type a new relative path (e.g. src/module.py).",
            style="Muted.TLabel",
        ).grid(row=1, column=1, columnspan=2, sticky="w", padx=6)

        ttk.Label(f, text="Replacement File (PC)").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(f, textvariable=self.source_var, width=42).grid(row=2, column=1, sticky="ew", **pad)
        ttk.Button(f, text="Browse PC...", command=self._pick_source).grid(row=2, column=2, **pad)

        mode_box = ttk.LabelFrame(f, text="Version Storage", padding=10)
        mode_box.grid(row=3, column=0, columnspan=3, sticky="ew", padx=6, pady=(10, 4))
        ttk.Radiobutton(
            mode_box,
            text="Snapshot to Vault (Default) — freezes a copy per task so Day 1/2/3 can replace the same file differently",
            variable=self.storage_var,
            value="vault",
        ).pack(anchor="w", pady=2)
        ttk.Radiobutton(
            mode_box,
            text="Read Live — reads the external file from disk at scheduled run time",
            variable=self.storage_var,
            value="live",
        ).pack(anchor="w", pady=2)

        btns = ttk.Frame(f)
        btns.grid(row=4, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left", padx=4)
        ttk.Button(btns, text="Save Pair", style="Accent.TButton", command=self._save).pack(side="left", padx=4)

        self.bind("<Escape>", lambda _e: self.destroy())
        ui_theme.center_window(self, parent)

    def _pick_target(self) -> None:
        chosen = filedialog.askopenfilename(title="Select Target File Inside Repository", initialdir=str(self.repo_root), parent=self)
        if not chosen:
            return
        try:
            rel = str(Path(chosen).resolve().relative_to(self.repo_root)).replace("\\", "/")
            self.target_var.set(rel)
        except ValueError:
            messagebox.showwarning("Outside Repo", "Pick a file inside the linked repository folder, or type a relative path.", parent=self)

    def _pick_source(self) -> None:
        chosen = filedialog.askopenfilename(title="Select Replacement File From Anywhere on PC", parent=self)
        if not chosen:
            return
        self.source_var.set(chosen)
        if not self.target_var.get().strip():
            self.target_var.set(Path(chosen).name)

    def _save(self) -> None:
        target_rel = self.target_var.get().strip().replace("\\", "/")
        source_path = self.source_var.get().strip()
        storage_mode = self.storage_var.get()

        if not target_rel:
            messagebox.showwarning("Missing Target", "Enter or pick a target relative path in the repo.", parent=self)
            return
        try:
            agent.safe_path(self.repo_root, target_rel)
        except ValueError as exc:
            messagebox.showwarning("Invalid Target Path", str(exc), parent=self)
            return

        existing_vault = self.existing.get("vault_rel", "")
        source_changed = source_path != self.existing.get("source_path", "")
        needs_src_file = (storage_mode == "live") or source_changed or not existing_vault
        if needs_src_file and (not source_path or not Path(source_path).is_file()):
            messagebox.showwarning("Missing Replacement File", "Pick an existing replacement file from your PC.", parent=self)
            return

        result = {
            "target_rel": target_rel,
            "source_path": source_path,
            "storage_mode": storage_mode,
            "vault_rel": existing_vault if storage_mode == "vault" and not source_changed else "",
            "refresh_snapshot": bool(storage_mode == "vault" and (source_changed or not existing_vault)),
        }
        if self.on_save:
            self.on_save(result)
        self.destroy()


class AIPreviewDialog(tk.Toplevel):
    """Side-by-side diff & code editor to review/approve AI Code Update previews."""

    def __init__(self, parent, preview_data: dict, on_approve=None):
        super().__init__(parent)
        self.title("AI Code Update — Review Side-by-Side Diff & Approve")
        self.geometry("1160x720")
        self.minsize(880, 540)
        self.transient(parent)
        self.grab_set()
        p = ui_theme.style_toplevel(self)
        self.data = copy.deepcopy(preview_data)
        self.on_approve = on_approve
        self._current_idx: int | None = None
        self._syncing_scroll = False

        # Header
        hdr = tk.Frame(self, bg=p["topbar_bg"], padx=16, pady=12)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text="AI Code Update Preview — Review Side-by-Side Diff Before Scheduling",
            bg=p["topbar_bg"], fg="#f0f6fc", font=("Segoe UI", 11, "bold"), anchor="w",
        ).pack(fill="x")
        self.summary_lbl = tk.Label(hdr, text="", bg=p["topbar_bg"], fg="#8b949e", font=("Segoe UI", 9), anchor="w")
        self.summary_lbl.pack(fill="x", pady=(2, 0))

        # Main split: file list (left) + tabs (right)
        pane = ttk.PanedWindow(self, orient="horizontal")
        pane.pack(fill="both", expand=True, padx=10, pady=8)

        left = ttk.LabelFrame(pane, text="Files to Modify", padding=6)
        self.file_list = tk.Listbox(left, width=32, font=("Segoe UI", 9), activestyle="none", exportselection=False)
        ui_theme.style_listbox(self.file_list)
        fscroll = ttk.Scrollbar(left, orient="vertical", command=self.file_list.yview)
        self.file_list.configure(yscrollcommand=fscroll.set)
        fscroll.pack(side="right", fill="y")
        self.file_list.pack(fill="both", expand=True)
        self.file_list.bind("<<ListboxSelect>>", self._on_select_file)
        self.file_list.bind("<Double-1>", lambda _e: self._toggle_include())
        ttk.Button(left, text="Toggle Include / Exclude", command=self._toggle_include).pack(fill="x", pady=(6, 0))
        pane.add(left, weight=1)

        right = ttk.Frame(pane)
        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="both", expand=True)
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab_change)

        # Tab 1: Side-by-Side Diff
        sbs = ttk.Frame(self.nb, padding=6)
        self.nb.add(sbs, text="  Side-by-Side Diff  ")

        sbs_hdr = ttk.Frame(sbs)
        sbs_hdr.pack(fill="x", pady=(0, 4))
        tk.Label(sbs_hdr, text="Original (Current Repo File)", bg=p["bg"], fg=p["diff_del_fg"], font=("Segoe UI", 9, "bold"), anchor="w").pack(side="left", expand=True, fill="x")
        tk.Label(sbs_hdr, text="Proposed (AI Update)", bg=p["bg"], fg=p["diff_add_fg"], font=("Segoe UI", 9, "bold"), anchor="w").pack(side="left", expand=True, fill="x")

        sbs_body = ttk.Frame(sbs)
        sbs_body.pack(fill="both", expand=True)
        sbs_body.columnconfigure(0, weight=1)
        sbs_body.columnconfigure(1, weight=1)
        sbs_body.rowconfigure(0, weight=1)

        self.orig_text = tk.Text(sbs_body, wrap="none")
        self.prop_text = tk.Text(sbs_body, wrap="none")
        ui_theme.style_text_widget(self.orig_text, mono=True, size=9)
        ui_theme.style_text_widget(self.prop_text, mono=True, size=9)
        self.sbs_yscroll = ttk.Scrollbar(sbs_body, orient="vertical", command=self._on_yscroll)
        oxscroll = ttk.Scrollbar(sbs_body, orient="horizontal", command=self.orig_text.xview)
        pxscroll = ttk.Scrollbar(sbs_body, orient="horizontal", command=self.prop_text.xview)

        self.orig_text.configure(yscrollcommand=self._on_orig_yview, xscrollcommand=oxscroll.set)
        self.prop_text.configure(yscrollcommand=self._on_prop_yview, xscrollcommand=pxscroll.set)

        self.orig_text.grid(row=0, column=0, sticky="nsew", padx=(0, 2))
        self.prop_text.grid(row=0, column=1, sticky="nsew", padx=(2, 0))
        self.sbs_yscroll.grid(row=0, column=2, sticky="ns")
        oxscroll.grid(row=1, column=0, sticky="ew", padx=(0, 2))
        pxscroll.grid(row=1, column=1, sticky="ew", padx=(2, 0))

        for txt in (self.orig_text, self.prop_text):
            ui_theme.configure_diff_tags(txt, size=9)
            txt.bind("<MouseWheel>", self._on_mousewheel)

        # Tab 2: Editable Proposed Code
        ed_tab = ttk.Frame(self.nb, padding=6)
        self.nb.add(ed_tab, text="  Edit Proposed Code  ")
        ttk.Label(
            ed_tab,
            text="Edit the proposed file content directly below. Switch back to Side-by-Side Diff to see updated highlights.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(0, 4))
        ed_body = ttk.Frame(ed_tab)
        ed_body.pack(fill="both", expand=True)
        self.edit_text = tk.Text(ed_body, wrap="none", undo=True)
        ui_theme.style_text_widget(self.edit_text, mono=True, size=10)
        eyscroll = ttk.Scrollbar(ed_body, orient="vertical", command=self.edit_text.yview)
        exscroll = ttk.Scrollbar(ed_body, orient="horizontal", command=self.edit_text.xview)
        self.edit_text.configure(yscrollcommand=eyscroll.set, xscrollcommand=exscroll.set)
        eyscroll.pack(side="right", fill="y")
        exscroll.pack(side="bottom", fill="x")
        self.edit_text.pack(fill="both", expand=True)

        pane.add(right, weight=4)

        # Proposed commit message & approval footer
        msg_frame = ttk.LabelFrame(self, text="Proposed Commit Message (Editable)", padding=8)
        msg_frame.pack(fill="x", padx=10, pady=(0, 6))
        self.msg_box = tk.Text(msg_frame, height=2, wrap="word")
        ui_theme.style_text_widget(self.msg_box, mono=False, size=9)
        self.msg_box.pack(fill="x")
        self.msg_box.insert("1.0", self.data.get("commit_message", ""))

        foot = ttk.Frame(self, padding=(10, 4, 10, 10))
        foot.pack(fill="x")
        ttk.Label(
            foot,
            text="Approved changes are saved verbatim on the task and apply deterministically (100% offline-capable) on the scheduled day.",
            style="Muted.TLabel",
        ).pack(side="left")
        ttk.Button(foot, text="Cancel", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(foot, text="Approve & Attach Preview", style="Accent.TButton", command=self._approve).pack(side="right", padx=4)

        self.bind("<Escape>", lambda _e: self.destroy())
        self._refresh_file_list(select_idx=0)
        ui_theme.center_window(self, parent)

    def _on_yscroll(self, *args) -> None:
        self.orig_text.yview(*args)
        self.prop_text.yview(*args)

    def _on_orig_yview(self, first, last) -> None:
        self.sbs_yscroll.set(first, last)
        if not self._syncing_scroll:
            self._syncing_scroll = True
            self.prop_text.yview_moveto(first)
            self._syncing_scroll = False

    def _on_prop_yview(self, first, last) -> None:
        self.sbs_yscroll.set(first, last)
        if not self._syncing_scroll:
            self._syncing_scroll = True
            self.orig_text.yview_moveto(first)
            self._syncing_scroll = False

    def _on_mousewheel(self, event) -> str:
        delta = -1 * int(event.delta / 120) if event.delta else 0
        if delta:
            self.orig_text.yview_scroll(delta, "units")
            self.prop_text.yview_scroll(delta, "units")
        return "break"

    def _flush_editor(self) -> None:
        if self._current_idx is None:
            return
        files = self.data.get("files", [])
        if 0 <= self._current_idx < len(files):
            edited = self.edit_text.get("1.0", "end-1c")
            fitem = files[self._current_idx]
            if edited != fitem.get("proposed", ""):
                fitem["proposed"] = edited
                adds, dels = agent.compute_text_diff_stats(fitem.get("original", ""), edited)
                fitem["additions"] = adds
                fitem["deletions"] = dels

    def _refresh_file_list(self, select_idx: int | None = None) -> None:
        self.file_list.delete(0, "end")
        files = self.data.get("files", [])
        inc_cnt = tot_add = tot_del = 0
        for f in files:
            inc = bool(f.get("include", True))
            if inc:
                inc_cnt += 1
                tot_add += int(f.get("additions", 0))
                tot_del += int(f.get("deletions", 0))
            mark = "[✓]" if inc else "[ ]"
            self.file_list.insert("end", f"{mark} {f['path']}  (+{f.get('additions', 0)} / -{f.get('deletions', 0)})")
        self.summary_lbl.config(
            text=f"{inc_cnt} / {len(files)} file(s) included  •  +{tot_add} additions  /  -{tot_del} deletions"
        )
        if files and select_idx is not None:
            idx = max(0, min(select_idx, len(files) - 1))
            self.file_list.selection_set(idx)
            self._load_file(idx)

    def _on_select_file(self, _evt=None) -> None:
        sel = self.file_list.curselection()
        if not sel:
            return
        new_idx = sel[0]
        if new_idx == self._current_idx:
            return
        self._flush_editor()
        self._refresh_file_list(select_idx=new_idx)

    def _on_tab_change(self, _evt=None) -> None:
        if self._current_idx is None:
            return
        self._flush_editor()
        if self.nb.index(self.nb.select()) == 0:
            self._render_side_by_side(self.data["files"][self._current_idx])
            self._refresh_file_list(select_idx=self._current_idx)

    def _load_file(self, idx: int) -> None:
        self._current_idx = idx
        fitem = self.data["files"][idx]
        self._render_side_by_side(fitem)
        self.edit_text.delete("1.0", "end")
        self.edit_text.insert("1.0", fitem.get("proposed", ""))

    def _render_side_by_side(self, fitem: dict) -> None:
        orig_lines = fitem.get("original", "").splitlines()
        prop_lines = fitem.get("proposed", "").splitlines()
        sm = difflib.SequenceMatcher(None, orig_lines, prop_lines)

        self.orig_text.config(state="normal")
        self.prop_text.config(state="normal")
        self.orig_text.delete("1.0", "end")
        self.prop_text.delete("1.0", "end")

        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                for k in range(i2 - i1):
                    self.orig_text.insert("end", f"{i1 + k + 1:4d} | {orig_lines[i1 + k]}\n")
                    self.prop_text.insert("end", f"{j1 + k + 1:4d} | {prop_lines[j1 + k]}\n")
            elif tag == "delete":
                for k in range(i1, i2):
                    self.orig_text.insert("end", f"{k + 1:4d} - {orig_lines[k]}\n", "del")
                    self.prop_text.insert("end", "     |\n", "empty")
            elif tag == "insert":
                for k in range(j1, j2):
                    self.orig_text.insert("end", "     |\n", "empty")
                    self.prop_text.insert("end", f"{k + 1:4d} + {prop_lines[k]}\n", "add")
            elif tag == "replace":
                span = max(i2 - i1, j2 - j1)
                for k in range(span):
                    if i1 + k < i2:
                        self.orig_text.insert("end", f"{i1 + k + 1:4d} - {orig_lines[i1 + k]}\n", "del")
                    else:
                        self.orig_text.insert("end", "     |\n", "empty")
                    if j1 + k < j2:
                        self.prop_text.insert("end", f"{j1 + k + 1:4d} + {prop_lines[j1 + k]}\n", "add")
                    else:
                        self.prop_text.insert("end", "     |\n", "empty")

        self.orig_text.config(state="disabled")
        self.prop_text.config(state="disabled")

    def _toggle_include(self) -> None:
        sel = self.file_list.curselection()
        if not sel:
            return
        idx = sel[0]
        self._flush_editor()
        self.data["files"][idx]["include"] = not bool(self.data["files"][idx].get("include", True))
        self._refresh_file_list(select_idx=idx)

    def _approve(self) -> None:
        self._flush_editor()
        included = [f for f in self.data.get("files", []) if f.get("include", True)]
        if not included:
            messagebox.showwarning("No Files Included", "Include at least one file to approve the preview.", parent=self)
            return
        self.data["approved"] = True
        self.data["commit_message"] = self.msg_box.get("1.0", "end").strip()
        if self.on_approve:
            self.on_approve(self.data)
        self.destroy()


class TaskDialog(tk.Toplevel):
    def __init__(self, parent, projects: list[dict], task=None, on_save=None, preselect_project_id: int | None = None):
        super().__init__(parent)
        self.title("Edit Scheduled Task" if task else "Schedule New Day Task")
        self.resizable(True, True)
        self.minsize(760, 680)
        self.transient(parent)
        self.grab_set()
        self.palette = ui_theme.style_toplevel(self)
        self.task = task
        self.on_save = on_save
        cfg = db.load_config()
        self.projects_by_label = {f"{p['name']} ({p['provider']})": p for p in projects}

        default_lbl = next(iter(self.projects_by_label.keys()))
        target_pid = task["project_id"] if task else preselect_project_id
        if target_pid is not None:
            for lbl, p in self.projects_by_label.items():
                if p["id"] == target_pid:
                    default_lbl = lbl
                    break
        default_proj = self.projects_by_label[default_lbl]

        initial_mode = db.normalize_mode(task.get("mode") if task else "repo_stage")
        if initial_mode not in MODE_KEY_TO_LABEL:
            initial_mode = "repo_stage"

        self.proj_var = tk.StringVar(value=default_lbl)
        self.mode_var = tk.StringVar(value=MODE_KEY_TO_LABEL[initial_mode])
        self.name_var = tk.StringVar(value=task["name"] if task else "")
        self.files_var = tk.StringVar(value=", ".join(json.loads(task["files_json"])) if task else "")
        self.use_ai_msg_var = tk.BooleanVar(value=bool(task.get("use_ai_msg", False)) if task else False)
        self.ai_hint_var = tk.StringVar(value=(task["prompt"] if task and initial_mode != "ai_update" else ""))

        self.replacements: list[dict] = (
            json.loads(task.get("replacements_json") or "[]") if task else []
        )
        self.preview_data: dict | None = None
        if task and (task.get("preview_json") or "").strip():
            try:
                self.preview_data = json.loads(task["preview_json"])
            except json.JSONDecodeError:
                self.preview_data = None

        self.signoff_var = tk.BooleanVar(
            value=bool(task.get("sign_off", default_proj.get("default_sign_off", cfg.get("default_sign_off", True))))
            if task else bool(default_proj.get("default_sign_off", cfg.get("default_sign_off", True)))
        )
        self.signoff_by_var = tk.StringVar(
            value=(task.get("sign_off_by", "") if task else cfg.get("default_sign_off_by", ""))
        )
        self.gpg_var = tk.BooleanVar(
            value=bool(task.get("gpg_sign", default_proj.get("default_gpg_sign", cfg.get("default_gpg_sign", False))))
            if task else bool(default_proj.get("default_gpg_sign", cfg.get("default_gpg_sign", False)))
        )
        self.sched_type = tk.StringVar(value=task["schedule_type"] if task else "weekly")
        self.once_date = tk.StringVar(value=task["once_date"] if task and task["once_date"] else date.today().isoformat())
        hh, mm = (task["time_hhmm"] if task else "09:30").split(":")
        self.hour_var, self.min_var = tk.StringVar(value=hh), tk.StringVar(value=mm)
        self.enabled_var = tk.BooleanVar(value=bool(task["enabled"]) if task else True)
        selected_days = set(json.loads(task["days_json"])) if task else {0, 1, 2, 3, 4}
        self.day_vars = [tk.BooleanVar(value=(i in selected_days)) for i in range(7)]

        f = ttk.Frame(self, padding=16)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)
        pad = {"padx": 6, "pady": 4}

        ttk.Label(f, text="Repository").grid(row=0, column=0, sticky="w", **pad)
        p_cb = ttk.Combobox(f, textvariable=self.proj_var, values=list(self.projects_by_label.keys()), state="readonly", width=50)
        p_cb.grid(row=0, column=1, sticky="ew", **pad)
        p_cb.bind("<<ComboboxSelected>>", self._on_repo_change)

        ttk.Label(f, text="Task Mode").grid(row=1, column=0, sticky="w", **pad)
        m_cb = ttk.Combobox(f, textvariable=self.mode_var, values=list(agent.TASK_MODES.values()), state="readonly", width=50)
        m_cb.grid(row=1, column=1, sticky="ew", **pad)
        m_cb.bind("<<ComboboxSelected>>", lambda _e: self._sync_mode_ui())

        ttk.Label(f, text="Task Name").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(f, textvariable=self.name_var, width=52).grid(row=2, column=1, sticky="ew", **pad)

        self.mode_container = ttk.Frame(f)
        self.mode_container.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=(8, 6))
        f.rowconfigure(3, weight=1)

        self._build_mode_panels(task, initial_mode)

        ttk.Label(f, text="Commit Message").grid(row=4, column=0, sticky="nw", **pad)
        self.msg_box = tk.Text(f, width=52, height=2, wrap="word")
        ui_theme.style_text_widget(self.msg_box, mono=False, size=9)
        self.msg_box.grid(row=4, column=1, sticky="ew", **pad)
        if task and task.get("commit_message"):
            self.msg_box.insert("1.0", task["commit_message"])
        self.msg_hint = ttk.Label(f, text="", style="Muted.TLabel")
        self.msg_hint.grid(row=5, column=1, sticky="w", padx=6)

        sig_frame = ttk.LabelFrame(f, text="Commit Sign-Off & Signing", padding=10)
        sig_frame.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(8, 4), padx=4)
        top_sig = ttk.Frame(sig_frame, style="Surface.TFrame")
        top_sig.pack(fill="x")
        ttk.Checkbutton(top_sig, text="Sign-off commit (-s / Signed-off-by)", variable=self.signoff_var).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(top_sig, text="GPG / SSH Sign (-S)", variable=self.gpg_var).pack(side="left")
        bot_sig = ttk.Frame(sig_frame, style="Surface.TFrame")
        bot_sig.pack(fill="x", pady=(6, 0))
        ttk.Label(bot_sig, text="Custom Signed-off-by (opt.):", style="Surface.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(bot_sig, textvariable=self.signoff_by_var, width=40).pack(side="left", fill="x", expand=True)

        sched_row = ttk.Frame(f)
        sched_row.grid(row=7, column=1, sticky="w", **pad)
        ttk.Label(f, text="Schedule").grid(row=7, column=0, sticky="w", **pad)
        ttk.Radiobutton(sched_row, text="Weekly (Day-wise)", variable=self.sched_type, value="weekly", style="Bg.TRadiobutton", command=self._toggle_sched).pack(side="left", padx=(0, 12))
        ttk.Radiobutton(sched_row, text="One-Time (Date)", variable=self.sched_type, value="once", style="Bg.TRadiobutton", command=self._toggle_sched).pack(side="left")

        self.days_frame = ttk.Frame(f)
        self.days_frame.grid(row=8, column=1, sticky="w", **pad)
        for i, lbl in enumerate(DAY_NAMES):
            ttk.Checkbutton(self.days_frame, text=lbl, variable=self.day_vars[i], style="Bg.TCheckbutton").pack(side="left", padx=2)

        self.date_frame = ttk.Frame(f)
        self.date_frame.grid(row=9, column=1, sticky="w", **pad)
        ttk.Label(self.date_frame, text="Date (YYYY-MM-DD):").pack(side="left", padx=(0, 6))
        ttk.Entry(self.date_frame, textvariable=self.once_date, width=14).pack(side="left")

        tf = ttk.Frame(f)
        tf.grid(row=10, column=1, sticky="w", **pad)
        ttk.Label(f, text="Time (24h local)").grid(row=10, column=0, sticky="w", **pad)
        ttk.Spinbox(tf, from_=0, to=23, format="%02.0f", textvariable=self.hour_var, width=4).pack(side="left")
        ttk.Label(tf, text=" : ").pack(side="left")
        ttk.Spinbox(tf, from_=0, to=59, format="%02.0f", textvariable=self.min_var, width=4).pack(side="left")
        ttk.Checkbutton(tf, text="Enabled", variable=self.enabled_var, style="Bg.TCheckbutton").pack(side="left", padx=(18, 0))

        btns = ttk.Frame(f)
        btns.grid(row=11, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left", padx=4)
        ttk.Button(btns, text="Save Task", style="Accent.TButton", command=self._save).pack(side="left", padx=4)

        self.bind("<Escape>", lambda _e: self.destroy())
        self._refresh_repl_tree()
        self._update_preview_badge()
        self._sync_mode_ui()
        self._toggle_sched()
        ui_theme.center_window(self, parent)

    def _build_mode_panels(self, task: dict | None, initial_mode: str) -> None:
        # ── Panel 1: repo_stage (In-Repo File Commit) ──
        p1 = ttk.LabelFrame(self.mode_container, text="1. In-Repo File Commit (Strictly Isolated Staging)", padding=10)
        r1 = ttk.Frame(p1, style="Surface.TFrame")
        r1.pack(fill="x", pady=2)
        ttk.Label(r1, text="Target Repo Files:", width=17, style="Surface.TLabel").pack(side="left")
        ttk.Entry(r1, textvariable=self.files_var).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(r1, text="Pick...", width=7, command=self._pick_files).pack(side="left", padx=2)
        ttk.Button(r1, text="Changed", width=8, command=self._add_changed_files).pack(side="left", padx=2)
        ttk.Button(r1, text="All (*)", width=6, command=lambda: self.files_var.set("*")).pack(side="left", padx=2)

        ttk.Checkbutton(
            p1,
            text="Auto-generate commit message with AI if Commit Message is left blank",
            variable=self.use_ai_msg_var,
            command=self._sync_mode_ui,
        ).pack(anchor="w", pady=(8, 4))

        r1h = ttk.Frame(p1, style="Surface.TFrame")
        r1h.pack(fill="x", pady=2)
        ttk.Label(r1h, text="AI Hint (optional):", width=17, style="Surface.TLabel").pack(side="left")
        self.repo_hint_entry = ttk.Entry(r1h, textvariable=self.ai_hint_var)
        self.repo_hint_entry.pack(side="left", fill="x", expand=True)

        ttk.Label(
            p1,
            text="Checks & stages ONLY the selected files (unrelated staged files remain untouched). 100% offline with a manual commit message.",
            style="SurfaceMuted.TLabel",
            wraplength=670,
        ).pack(anchor="w", pady=(8, 0))

        # ── Panel 2: file_replace (Replace Repo File — External) ──
        p2 = ttk.LabelFrame(self.mode_container, text="2. External Replacement Pairs (Vault Snapshot or Live Disk Read)", padding=10)
        self.repl_tree = ttk.Treeview(
            p2, columns=("target", "source", "storage"), show="headings", selectmode="browse", height=5
        )
        self.repl_tree.heading("target", text="Target File in Repo")
        self.repl_tree.heading("source", text="External Source File")
        self.repl_tree.heading("storage", text="Storage")
        self.repl_tree.column("target", width=190, anchor="w")
        self.repl_tree.column("source", width=330, anchor="w")
        self.repl_tree.column("storage", width=135, anchor="w")
        self.repl_tree.pack(fill="both", expand=True)
        self.repl_tree.bind("<Double-1>", lambda _e: self._edit_repl_pair())

        p2b = ttk.Frame(p2, style="Surface.TFrame", padding=(0, 8, 0, 2))
        p2b.pack(fill="x")
        ttk.Button(p2b, text="+ Add Pair", style="Accent.TButton", command=self._add_repl_pair).pack(side="left", padx=2)
        ttk.Button(p2b, text="Edit", command=self._edit_repl_pair).pack(side="left", padx=2)
        ttk.Button(p2b, text="Toggle Vault / Live", command=self._toggle_repl_storage).pack(side="left", padx=2)
        ttk.Button(p2b, text="Re-Snapshot", command=self._resnapshot_repl_pair).pack(side="left", padx=2)
        ttk.Button(p2b, text="Remove", style="Danger.TButton", command=self._remove_repl_pair).pack(side="right", padx=2)

        ttk.Checkbutton(
            p2,
            text="Auto-generate commit message with AI if Commit Message is left blank",
            variable=self.use_ai_msg_var,
            command=self._sync_mode_ui,
        ).pack(anchor="w", pady=(6, 0))
        ttk.Label(
            p2,
            text="On run: pulls latest cleanly, backs up targets, copies replacements, runs verify_cmd (auto-rollback on fail), commits only target files.",
            style="SurfaceMuted.TLabel",
            wraplength=670,
        ).pack(anchor="w", pady=(2, 0))

        # ── Panel 3: ai_update (AI Code Update — Review & Apply) ──
        p3 = ttk.LabelFrame(self.mode_container, text="3. AI Code Update (Generate Preview, Review Side-by-Side Diff & Approve)", padding=10)
        r3f = ttk.Frame(p3, style="Surface.TFrame")
        r3f.pack(fill="x", pady=2)
        ttk.Label(r3f, text="Target Repo Files:", width=17, style="Surface.TLabel").pack(side="left")
        ttk.Entry(r3f, textvariable=self.files_var).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(r3f, text="Pick...", width=7, command=self._pick_files).pack(side="left", padx=2)
        ttk.Button(r3f, text="Changed", width=8, command=self._add_changed_files).pack(side="left", padx=2)

        ttk.Label(p3, text="Prompt Instructions:", style="Surface.TLabel").pack(anchor="w", pady=(6, 2))
        self.prompt_box = tk.Text(p3, width=52, height=4, wrap="word")
        ui_theme.style_text_widget(self.prompt_box, mono=False, size=9)
        self.prompt_box.pack(fill="x")
        if task and initial_mode == "ai_update":
            self.prompt_box.insert("1.0", task["prompt"])

        p3b = ttk.Frame(p3, style="Surface.TFrame", padding=(0, 8, 0, 2))
        p3b.pack(fill="x")
        self.gen_prev_btn = ttk.Button(p3b, text="Generate Preview", style="Accent.TButton", command=self._generate_preview)
        self.gen_prev_btn.pack(side="left", padx=(0, 4))
        self.review_prev_btn = ttk.Button(p3b, text="Review / Edit Diff...", command=self._open_preview_dialog)
        self.review_prev_btn.pack(side="left", padx=4)
        self.clear_prev_btn = ttk.Button(p3b, text="Clear Preview", command=self._clear_preview)
        self.clear_prev_btn.pack(side="left", padx=4)

        self.preview_status_lbl = tk.Label(p3, text="", bg=self.palette["surface"], fg=self.palette["text_muted"], font=("Segoe UI", 9), anchor="w")
        self.preview_status_lbl.pack(fill="x", pady=(6, 0))

        self.mode_panels = {
            "repo_stage": p1,
            "file_replace": p2,
            "ai_update": p3,
        }

    def _current_mode(self) -> str:
        return MODE_LABEL_TO_KEY[self.mode_var.get()]

    def _on_repo_change(self, _evt=None) -> None:
        if not self.task:
            p = self.projects_by_label[self.proj_var.get()]
            self.signoff_var.set(bool(p.get("default_sign_off", True)))
            self.gpg_var.set(bool(p.get("default_gpg_sign", False)))

    def _sync_mode_ui(self) -> None:
        mode = self._current_mode()
        for k, panel in self.mode_panels.items():
            if k == mode:
                panel.pack(fill="both", expand=True)
            else:
                panel.pack_forget()

        if mode == "repo_stage":
            self.repo_hint_entry.config(state="normal" if self.use_ai_msg_var.get() else "disabled")
            self.msg_hint.config(
                text="Leave blank to let AI generate from target diff (AI message ticked), or enter a manual message for 100% offline commit."
                if self.use_ai_msg_var.get()
                else "Required for 100% offline manual commit (or tick 'Auto-generate commit message with AI' above)."
            )
        elif mode == "file_replace":
            self.msg_hint.config(
                text="Leave blank to let AI generate from replacement diff, or enter a manual message for offline local commit."
                if self.use_ai_msg_var.get()
                else "Required manual commit message (or tick 'Auto-generate commit message with AI' above)."
            )
        else:
            self.msg_hint.config(
                text="Pre-filled when you approve a preview; optional override if running AI dynamically at scheduled time."
            )

    def _pick_files(self) -> None:
        proj = self.projects_by_label[self.proj_var.get()]
        root = Path(proj["repo_path"]).resolve()
        paths = filedialog.askopenfilenames(title="Select Target Files", initialdir=str(root), parent=self)
        if not paths:
            return
        rels = []
        for p in paths:
            try:
                rels.append(str(Path(p).resolve().relative_to(root)).replace("\\", "/"))
            except ValueError:
                pass
        existing = [s.strip() for s in self.files_var.get().split(",") if s.strip() and s.strip() != "*"]
        self.files_var.set(", ".join(dict.fromkeys(existing + rels)))

    def _add_changed_files(self) -> None:
        proj = self.projects_by_label[self.proj_var.get()]
        changed = agent.list_git_changes(Path(proj["repo_path"]))
        if not changed:
            messagebox.showinfo("No Changes", "No uncommitted or untracked files detected in this repo.", parent=self)
            return
        existing = [s.strip() for s in self.files_var.get().split(",") if s.strip() and s.strip() != "*"]
        self.files_var.set(", ".join(dict.fromkeys(existing + changed)))

    # ── Mode 2 Replacement Pair Actions ──

    def _refresh_repl_tree(self) -> None:
        self.repl_tree.delete(*self.repl_tree.get_children())
        for idx, item in enumerate(self.replacements):
            smode = item.get("storage_mode", "vault")
            if smode == "vault":
                slbl = "Vault (Pending Save)" if (item.get("refresh_snapshot") or not item.get("vault_rel")) else "Vault (Snapshotted)"
            else:
                slbl = "Live (Disk)"
            self.repl_tree.insert(
                "", "end", iid=str(idx),
                values=(item.get("target_rel", ""), item.get("source_path", ""), slbl),
            )

    def _add_repl_pair(self) -> None:
        proj = self.projects_by_label[self.proj_var.get()]

        def _on_add(pair: dict):
            self.replacements.append(pair)
            self._refresh_repl_tree()

        ReplacementPairDialog(self, proj["repo_path"], on_save=_on_add)

    def _edit_repl_pair(self) -> None:
        sel = self.repl_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        proj = self.projects_by_label[self.proj_var.get()]

        def _on_edit(pair: dict):
            self.replacements[idx] = pair
            self._refresh_repl_tree()

        ReplacementPairDialog(self, proj["repo_path"], existing=self.replacements[idx], on_save=_on_edit)

    def _toggle_repl_storage(self) -> None:
        sel = self.repl_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        item = self.replacements[idx]
        if item.get("storage_mode", "vault") == "vault":
            item["storage_mode"] = "live"
            item["vault_rel"] = ""
            item["refresh_snapshot"] = False
        else:
            item["storage_mode"] = "vault"
            item["refresh_snapshot"] = True
        self._refresh_repl_tree()

    def _resnapshot_repl_pair(self) -> None:
        sel = self.repl_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        item = self.replacements[idx]
        item["storage_mode"] = "vault"
        item["refresh_snapshot"] = True
        self._refresh_repl_tree()

    def _remove_repl_pair(self) -> None:
        sel = self.repl_tree.selection()
        if not sel:
            return
        self.replacements.pop(int(sel[0]))
        self._refresh_repl_tree()

    # ── Mode 3 AI Preview Actions ──

    def _update_preview_badge(self) -> None:
        p = self.palette
        if self.preview_data and self.preview_data.get("approved"):
            inc = [f for f in self.preview_data.get("files", []) if f.get("include", True)]
            self.preview_status_lbl.config(
                text=f"✓ Approved preview attached ({len(inc)} file(s)) — applies verbatim & offline-ready on scheduled day.",
                fg=p["diff_add_fg"],
            )
            self.review_prev_btn.config(state="normal")
            self.clear_prev_btn.config(state="normal")
        elif self.preview_data and self.preview_data.get("files"):
            self.preview_status_lbl.config(
                text="Draft preview generated (not approved yet) — click 'Review / Edit Diff...' to approve.",
                fg=p["log_tags"]["WARN"],
            )
            self.review_prev_btn.config(state="normal")
            self.clear_prev_btn.config(state="normal")
        else:
            self.preview_status_lbl.config(
                text="No preview attached — optional fallback will call AI at scheduled run time.",
                fg=p["text_muted"],
            )
            self.review_prev_btn.config(state="disabled")
            self.clear_prev_btn.config(state="disabled")

    def _generate_preview(self) -> None:
        prompt = self.prompt_box.get("1.0", "end").strip()
        if not prompt:
            messagebox.showwarning("Missing Prompt", "Enter your AI prompt instructions first.", parent=self)
            return
        proj = self.projects_by_label[self.proj_var.get()]
        rel_files = [s.strip().replace("\\", "/") for s in self.files_var.get().split(",") if s.strip()]
        cfg = db.load_config()

        self.gen_prev_btn.config(state="disabled")
        self.preview_status_lbl.config(
            text="Generating AI preview (no repo files modified yet)...",
            fg=self.palette["accent"],
        )

        def _work():
            try:
                prev = agent.preview_ai_update(proj, prompt, rel_files, cfg)
                self.after(0, lambda pv=prev: self._on_preview_ready(pv) if self.winfo_exists() else None)
            except Exception as exc:
                err_msg = str(exc)
                self.after(0, lambda m=err_msg: self._on_preview_error(m) if self.winfo_exists() else None)

        threading.Thread(target=_work, daemon=True).start()

    def _on_preview_ready(self, prev: dict) -> None:
        self.gen_prev_btn.config(state="normal")
        self.preview_data = prev
        self._update_preview_badge()
        self._open_preview_dialog()

    def _on_preview_error(self, err: str) -> None:
        self.gen_prev_btn.config(state="normal")
        self._update_preview_badge()
        messagebox.showerror("AI Preview Failed", err, parent=self)

    def _open_preview_dialog(self) -> None:
        if not self.preview_data:
            return

        def _on_approved(approved_dict: dict):
            self.preview_data = approved_dict
            if approved_dict.get("commit_message"):
                self.msg_box.delete("1.0", "end")
                self.msg_box.insert("1.0", approved_dict["commit_message"])
            self._update_preview_badge()

        AIPreviewDialog(self, self.preview_data, on_approve=_on_approved)

    def _clear_preview(self) -> None:
        self.preview_data = None
        self._update_preview_badge()

    # ── Schedule & Save ──

    def _toggle_sched(self) -> None:
        weekly = self.sched_type.get() == "weekly"
        for w in self.days_frame.winfo_children():
            w.configure(state="normal" if weekly else "disabled")
        for w in self.date_frame.winfo_children():
            w.configure(state="disabled" if weekly else "normal")

    def _save(self) -> None:
        name = self.name_var.get().strip()
        mode = self._current_mode()
        commit_msg = self.msg_box.get("1.0", "end").strip()
        use_ai_msg = self.use_ai_msg_var.get()

        if not name:
            messagebox.showwarning("Missing Name", "Enter a task name.", parent=self)
            return

        if mode == "repo_stage":
            if not commit_msg and not use_ai_msg:
                messagebox.showwarning(
                    "Commit Message Required",
                    "Enter a manual commit message, or tick 'Auto-generate commit message with AI if blank'.",
                    parent=self,
                )
                return
            prompt = self.ai_hint_var.get().strip()
            files = [s.strip().replace("\\", "/") for s in self.files_var.get().split(",") if s.strip()]
            preview_json = ""
            replacements_json = "[]"
        elif mode == "file_replace":
            if not self.replacements:
                messagebox.showwarning("No Replacement Pairs", "Add at least one (Target Repo File <- External File) pair.", parent=self)
                return
            if not commit_msg and not use_ai_msg:
                messagebox.showwarning(
                    "Commit Message Required",
                    "Enter a manual commit message, or tick 'Auto-generate commit message with AI if blank'.",
                    parent=self,
                )
                return
            prompt = ""
            files = [r["target_rel"] for r in self.replacements if r.get("target_rel")]
            preview_json = ""
            replacements_json = json.dumps(self.replacements)
        else:
            prompt = self.prompt_box.get("1.0", "end").strip()
            has_approved = bool(self.preview_data and self.preview_data.get("approved"))
            if not prompt and not has_approved:
                messagebox.showwarning(
                    "Prompt or Approved Preview Required",
                    "Enter prompt instructions (and optionally click Generate Preview to review & approve).",
                    parent=self,
                )
                return
            files = [s.strip().replace("\\", "/") for s in self.files_var.get().split(",") if s.strip()]
            preview_json = json.dumps(self.preview_data) if has_approved else ""
            replacements_json = "[]"
            use_ai_msg = False

        days = [i for i, v in enumerate(self.day_vars) if v.get()]
        if self.sched_type.get() == "weekly" and not days:
            messagebox.showwarning("Days Required", "Pick at least one weekday.", parent=self)
            return
        if self.sched_type.get() == "once":
            try:
                date.fromisoformat(self.once_date.get().strip())
            except ValueError:
                messagebox.showwarning("Invalid Date", "Use YYYY-MM-DD format.", parent=self)
                return

        try:
            hh, mm = int(self.hour_var.get()), int(self.min_var.get())
            assert 0 <= hh <= 23 and 0 <= mm <= 59
        except (ValueError, AssertionError):
            messagebox.showwarning("Invalid Time", "Hour must be 00–23 and minute 00–59.", parent=self)
            return

        proj = self.projects_by_label[self.proj_var.get()]
        try:
            db.upsert_task({
                "id": self.task["id"] if self.task else None,
                "project_id": proj["id"],
                "name": name,
                "mode": mode,
                "prompt": prompt,
                "files_json": json.dumps(files),
                "commit_message": commit_msg,
                "use_ai_msg": use_ai_msg,
                "replacements_json": replacements_json,
                "preview_json": preview_json,
                "sign_off": self.signoff_var.get(),
                "sign_off_by": self.signoff_by_var.get().strip(),
                "gpg_sign": self.gpg_var.get(),
                "schedule_type": self.sched_type.get(),
                "days_json": json.dumps(days),
                "time_hhmm": f"{hh:02d}:{mm:02d}",
                "once_date": self.once_date.get().strip(),
                "enabled": self.enabled_var.get(),
            })
        except Exception as exc:
            messagebox.showerror("Save Failed", str(exc), parent=self)
            return

        if self.on_save:
            self.on_save()
        self.destroy()


class PlanGeneratorDialog(tk.Toplevel):
    def __init__(self, parent, projects: list[dict], on_save=None):
        super().__init__(parent)
        self.title("AI Day-Wise Commit Plan Generator")
        self.geometry("860x640")
        self.minsize(740, 520)
        self.transient(parent)
        self.grab_set()
        ui_theme.style_toplevel(self)
        self.on_save = on_save
        self.projects_by_label = {f"{p['name']} ({p['provider']})": p for p in projects}
        self.generated_tasks: list[dict] = []
        cfg = db.load_config()

        top = ttk.LabelFrame(self, text="1. Describe Goal & Schedule Constraints", padding=10)
        top.pack(fill="x", padx=12, pady=(12, 6))

        self.proj_var = tk.StringVar(value=next(iter(self.projects_by_label.keys())))
        self.files_var = tk.StringVar()
        self.start_date = tk.StringVar(value=date.today().isoformat())
        self.time_var = tk.StringVar(value="10:00")
        self.count_var = tk.StringVar(value="5")
        self.signoff_var = tk.BooleanVar(value=bool(cfg.get("default_sign_off", True)))
        self.gpg_var = tk.BooleanVar(value=bool(cfg.get("default_gpg_sign", False)))
        self.day_vars = [tk.BooleanVar(value=(i < 5)) for i in range(7)]

        r0 = ttk.Frame(top, style="Surface.TFrame")
        r0.pack(fill="x", pady=2)
        ttk.Label(r0, text="Repository:", width=12, style="Surface.TLabel").pack(side="left")
        ttk.Combobox(r0, textvariable=self.proj_var, values=list(self.projects_by_label.keys()), state="readonly", width=32).pack(side="left", padx=(0, 12))
        ttk.Label(r0, text="Commits:", style="Surface.TLabel").pack(side="left", padx=(0, 4))
        ttk.Spinbox(r0, from_=1, to=20, textvariable=self.count_var, width=4).pack(side="left", padx=(0, 12))
        ttk.Label(r0, text="Start:", style="Surface.TLabel").pack(side="left", padx=(0, 4))
        ttk.Entry(r0, textvariable=self.start_date, width=11).pack(side="left", padx=(0, 12))
        ttk.Label(r0, text="Time:", style="Surface.TLabel").pack(side="left", padx=(0, 4))
        ttk.Entry(r0, textvariable=self.time_var, width=6).pack(side="left")

        r1 = ttk.Frame(top, style="Surface.TFrame")
        r1.pack(fill="x", pady=4)
        ttk.Label(r1, text="Active Days:", width=12, style="Surface.TLabel").pack(side="left")
        for i, lbl in enumerate(DAY_NAMES):
            ttk.Checkbutton(r1, text=lbl, variable=self.day_vars[i]).pack(side="left", padx=2)
        ttk.Checkbutton(r1, text="Sign-off (-s)", variable=self.signoff_var).pack(side="right", padx=6)
        ttk.Checkbutton(r1, text="GPG (-S)", variable=self.gpg_var).pack(side="right", padx=6)

        r2 = ttk.Frame(top, style="Surface.TFrame")
        r2.pack(fill="x", pady=3)
        ttk.Label(r2, text="Focus Files:", width=12, style="Surface.TLabel").pack(side="left")
        ttk.Entry(r2, textvariable=self.files_var).pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(r2, text="Pick...", command=self._pick_files).pack(side="left")

        ttk.Label(top, text="Goal / Feature Roadmap:", style="Surface.TLabel").pack(anchor="w", pady=(6, 2))
        self.goal_box = tk.Text(top, height=3, wrap="word")
        ui_theme.style_text_widget(self.goal_box, mono=False, size=9)
        self.goal_box.pack(fill="x")

        act = ttk.Frame(top, style="Surface.TFrame")
        act.pack(fill="x", pady=(8, 0))
        self.gen_btn = ttk.Button(act, text="Generate Day-Wise Commit Plan", style="Accent.TButton", command=self._generate)
        self.gen_btn.pack(side="left")
        self.status_lbl = ttk.Label(act, text="", style="SurfaceMuted.TLabel")
        self.status_lbl.pack(side="left", padx=12)

        mid = ttk.LabelFrame(self, text="2. Preview Generated Schedule (Double-click row to toggle include/exclude)", padding=10)
        mid.pack(fill="both", expand=True, padx=12, pady=6)

        cols = ("inc", "date", "time", "mode", "name", "commit_msg", "files")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="browse")
        for k, lbl, w in [
            ("inc", "Add", 46), ("date", "Date", 90), ("time", "Time", 56), ("mode", "Mode", 96),
            ("name", "Task", 150), ("commit_msg", "Commit Message", 215), ("files", "Files", 145),
        ]:
            self.tree.heading(k, text=lbl)
            self.tree.column(k, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", self._toggle_row)

        bot = ttk.Frame(self, padding=(12, 6, 12, 12))
        bot.pack(fill="x")
        ttk.Button(bot, text="Remove Selected", style="Danger.TButton", command=self._remove_row).pack(side="left")
        ttk.Button(bot, text="Cancel", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(bot, text="Add Selected to Schedule", style="Accent.TButton", command=self._commit_plan).pack(side="right", padx=4)

        self.bind("<Escape>", lambda _e: self.destroy())
        ui_theme.center_window(self, parent)

    def _pick_files(self) -> None:
        proj = self.projects_by_label[self.proj_var.get()]
        root = Path(proj["repo_path"]).resolve()
        paths = filedialog.askopenfilenames(title="Select Focus Files", initialdir=str(root), parent=self)
        rels = []
        for p in paths:
            try:
                rels.append(str(Path(p).resolve().relative_to(root)).replace("\\", "/"))
            except ValueError:
                pass
        if rels:
            self.files_var.set(", ".join(rels))

    def _generate(self) -> None:
        goal = self.goal_box.get("1.0", "end").strip()
        if not goal:
            messagebox.showwarning("Missing Goal", "Describe what you want the LLM to plan.", parent=self)
            return
        try:
            date.fromisoformat(self.start_date.get().strip())
            num = int(self.count_var.get())
        except ValueError:
            messagebox.showwarning("Invalid Input", "Check start date (YYYY-MM-DD) and commit count.", parent=self)
            return

        proj = self.projects_by_label[self.proj_var.get()]
        days = [i for i, v in enumerate(self.day_vars) if v.get()]
        files = [s.strip() for s in self.files_var.get().split(",") if s.strip()]
        t_str = self.time_var.get().strip() or "10:00"
        cfg = db.load_config()

        self.gen_btn.config(state="disabled")
        self.status_lbl.config(text="Asking LLM to generate plan...")

        def _work():
            try:
                items = agent.generate_commit_plan(proj, goal, files, self.start_date.get().strip(), days, t_str, num, cfg)
                self.after(0, lambda it=items: self._on_generated(it) if self.winfo_exists() else None)
            except Exception as exc:
                err_msg = str(exc)
                self.after(0, lambda m=err_msg: self._on_gen_error(m) if self.winfo_exists() else None)

        threading.Thread(target=_work, daemon=True).start()

    def _on_generated(self, items: list[dict]) -> None:
        self.generated_tasks = items
        self._render_tree()
        self.gen_btn.config(state="normal")
        self.status_lbl.config(text=f"Generated {len(items)} scheduled commit(s).")

    def _on_gen_error(self, err: str) -> None:
        self.gen_btn.config(state="normal")
        self.status_lbl.config(text="Failed.")
        messagebox.showerror("Plan Generator Error", err, parent=self)

    def _render_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for idx, it in enumerate(self.generated_tasks):
            self.tree.insert(
                "", "end", iid=str(idx),
                values=(
                    "Yes" if it["include"] else "No",
                    it["once_date"],
                    it["time_hhmm"],
                    it["mode"],
                    it["name"],
                    it["commit_message"],
                    ", ".join(it["files"]),
                ),
            )

    def _toggle_row(self, _evt=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        self.generated_tasks[idx]["include"] = not self.generated_tasks[idx]["include"]
        self._render_tree()

    def _remove_row(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        self.generated_tasks.pop(int(sel[0]))
        self._render_tree()

    def _commit_plan(self) -> None:
        selected = [it for it in self.generated_tasks if it.get("include")]
        if not selected:
            messagebox.showinfo("Nothing Selected", "Generate a plan and include at least one row.", parent=self)
            return
        proj = self.projects_by_label[self.proj_var.get()]
        cfg = db.load_config()
        payloads = []
        for it in selected:
            payloads.append({
                "project_id": proj["id"],
                "name": it["name"],
                "mode": it["mode"],
                "prompt": it["prompt"],
                "files_json": json.dumps(it["files"]),
                "commit_message": it["commit_message"],
                "use_ai_msg": not bool(it["commit_message"]),
                "sign_off": self.signoff_var.get(),
                "sign_off_by": cfg.get("default_sign_off_by", ""),
                "gpg_sign": self.gpg_var.get(),
                "schedule_type": "once",
                "days_json": "[]",
                "time_hhmm": it["time_hhmm"],
                "once_date": it["once_date"],
                "enabled": True,
            })
        db.bulk_insert_tasks(payloads)
        db.add_log("INFO", f"[{proj['name']}] Added {len(payloads)} AI-planned commits to schedule")
        if self.on_save:
            self.on_save()
        self.destroy()


class DiffViewerDialog(tk.Toplevel):
    def __init__(self, parent, commit_row: dict, on_revert=None):
        super().__init__(parent)
        self.commit_row = commit_row
        self.on_revert = on_revert
        self.raw_diff = ""
        self.parsed = {"header": "", "files": [], "total_additions": 0, "total_deletions": 0}
        self._matches: list[tuple[str, str]] = []
        self._match_idx = -1

        chash = commit_row["commit_hash"]
        self.title(f"Diff Viewer — {chash} ({commit_row['project_name']})")
        self.geometry("1060x690")
        self.minsize(780, 500)
        self.transient(parent)
        p = ui_theme.style_toplevel(self)

        hdr = tk.Frame(self, bg=p["topbar_bg"], padx=16, pady=12)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text=f"{chash}  •  {commit_row['commit_message']}",
            bg=p["topbar_bg"], fg="#f0f6fc", font=("Segoe UI", 11, "bold"), anchor="w",
        ).pack(fill="x")

        badges = [f"Repo: {commit_row['project_name']}", f"Status: {commit_row['status']}"]
        if commit_row.get("signed_off"):
            badges.append("Signed-off (-s)")
        if commit_row.get("gpg_signed"):
            badges.append("GPG Signed (-S)")
        if commit_row.get("reverted_by"):
            badges.append(f"Reverted by: {commit_row['reverted_by']}")
        self.meta_lbl = tk.Label(
            hdr, text="  |  ".join(badges),
            bg=p["topbar_bg"], fg="#8b949e", font=("Segoe UI", 9), anchor="w",
        )
        self.meta_lbl.pack(fill="x", pady=(2, 0))

        tb = ttk.Frame(self, padding=(10, 8))
        tb.pack(fill="x")
        ttk.Label(tb, text="Find:").pack(side="left", padx=(0, 6))
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(tb, textvariable=self.search_var, width=28)
        self.search_entry.pack(side="left", padx=(0, 6))
        self.search_var.trace_add("write", lambda *_: self._run_search())
        self.search_entry.bind("<Return>", lambda _e: self._jump_match(1))
        self.search_entry.bind("<Shift-Return>", lambda _e: self._jump_match(-1))
        ttk.Button(tb, text="Prev", width=6, command=lambda: self._jump_match(-1)).pack(side="left", padx=2)
        ttk.Button(tb, text="Next", width=6, command=lambda: self._jump_match(1)).pack(side="left", padx=2)
        self.match_lbl = ttk.Label(tb, text="", style="Muted.TLabel")
        self.match_lbl.pack(side="left", padx=(8, 12))

        self.wrap_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(tb, text="Wrap lines", variable=self.wrap_var, style="Bg.TCheckbutton", command=self._toggle_wrap).pack(side="right")

        pane = ttk.PanedWindow(self, orient="horizontal")
        pane.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        left = ttk.LabelFrame(pane, text="Changed Files", padding=6)
        self.file_list = tk.Listbox(left, width=30, font=("Segoe UI", 9), activestyle="none", exportselection=False)
        ui_theme.style_listbox(self.file_list)
        fscroll = ttk.Scrollbar(left, orient="vertical", command=self.file_list.yview)
        self.file_list.configure(yscrollcommand=fscroll.set)
        fscroll.pack(side="right", fill="y")
        self.file_list.pack(fill="both", expand=True)
        self.file_list.bind("<<ListboxSelect>>", self._on_file_select)
        pane.add(left, weight=1)

        right = ttk.Frame(pane)
        self.text = tk.Text(right, wrap="none")
        ui_theme.style_text_widget(self.text, mono=True, size=10)
        ui_theme.configure_diff_tags(self.text, size=10)
        yscroll = ttk.Scrollbar(right, orient="vertical", command=self.text.yview)
        xscroll = ttk.Scrollbar(right, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        yscroll.pack(side="right", fill="y")
        xscroll.pack(side="bottom", fill="x")
        self.text.pack(fill="both", expand=True)
        pane.add(right, weight=4)

        self.text.insert("1.0", "Loading git diff...")
        self.text.config(state="disabled")

        foot = ttk.Frame(self, padding=(10, 6, 10, 10))
        foot.pack(fill="x")
        self.stats_lbl = ttk.Label(foot, text="", style="Muted.TLabel")
        self.stats_lbl.pack(side="left")

        ttk.Button(foot, text="Close", command=self.destroy).pack(side="right", padx=3)
        self.revert_btn = ttk.Button(foot, text="Revert Commit...", style="Danger.TButton", command=self._request_revert)
        self.revert_btn.pack(side="right", padx=3)
        if commit_row.get("status") == "reverted" or not self.on_revert:
            self.revert_btn.config(state="disabled")
        ttk.Button(foot, text="Copy Diff", command=self._copy_diff).pack(side="right", padx=3)
        ttk.Button(foot, text="Copy Hash", command=self._copy_hash).pack(side="right", padx=3)

        self.bind("<Control-f>", lambda _e: (self.search_entry.focus_set(), self.search_entry.select_range(0, "end")))
        self.bind("<Escape>", lambda _e: self.destroy())
        ui_theme.center_window(self, parent)

        threading.Thread(target=self._load_diff, daemon=True).start()

    def _load_diff(self) -> None:
        try:
            diff_text = agent.get_commit_diff(self.commit_row["repo_path"], self.commit_row["commit_hash"])
            self.after(0, lambda d=diff_text: self._on_loaded(d) if self.winfo_exists() else None)
        except Exception as exc:
            err_msg = f"Failed to load diff:\n{exc}"
            self.after(0, lambda m=err_msg: self._on_loaded(m) if self.winfo_exists() else None)

    def _on_loaded(self, diff_text: str) -> None:
        self.raw_diff = diff_text
        self.parsed = agent.parse_unified_diff(diff_text)

        self.file_list.delete(0, "end")
        n_files = len(self.parsed["files"])
        self.file_list.insert("end", f"All Files ({n_files})")
        for f in self.parsed["files"]:
            self.file_list.insert("end", f"{f['path']}  (+{f['additions']} / -{f['deletions']})")
        self.file_list.selection_set(0)

        self._render_text(diff_text)
        self.stats_lbl.config(
            text=f"{n_files} file(s)  •  +{self.parsed['total_additions']} additions  /  -{self.parsed['total_deletions']} deletions"
        )

    def _on_file_select(self, _evt=None) -> None:
        sel = self.file_list.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx == 0:
            self._render_text(self.raw_diff)
        else:
            f = self.parsed["files"][idx - 1]
            self._render_text(f["content"])
        if self.search_var.get().strip():
            self._run_search()

    def _render_text(self, content: str) -> None:
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        for line in content.splitlines(keepends=True):
            tag = None
            if line.startswith(("diff --git ", "index ", "--- ", "+++ ")):
                tag = "file"
            elif line.startswith("@@"):
                tag = "hunk"
            elif line.startswith("+"):
                tag = "add"
            elif line.startswith("-"):
                tag = "del"
            elif line.startswith(("commit ", "Author:", "Date:")):
                tag = "meta"
            if tag:
                self.text.insert("end", line, tag)
            else:
                self.text.insert("end", line)
        self.text.config(state="disabled")

    def _toggle_wrap(self) -> None:
        self.text.config(wrap="word" if self.wrap_var.get() else "none")

    def _run_search(self) -> None:
        self.text.tag_remove("match", "1.0", "end")
        self.text.tag_remove("match_active", "1.0", "end")
        self._matches.clear()
        self._match_idx = -1

        query = self.search_var.get().strip()
        if not query:
            self.match_lbl.config(text="")
            return

        start = "1.0"
        while True:
            pos = self.text.search(query, start, stopindex="end", nocase=True)
            if not pos:
                break
            end = f"{pos}+{len(query)}c"
            self.text.tag_add("match", pos, end)
            self._matches.append((pos, end))
            start = end

        if self._matches:
            self._jump_match(1)
        else:
            self.match_lbl.config(text="0 matches")

    def _jump_match(self, delta: int) -> None:
        if not self._matches:
            return
        self.text.tag_remove("match_active", "1.0", "end")
        self._match_idx = (self._match_idx + delta) % len(self._matches)
        pos, end = self._matches[self._match_idx]
        self.text.tag_add("match_active", pos, end)
        self.text.see(pos)
        self.match_lbl.config(text=f"{self._match_idx + 1} / {len(self._matches)}")

    def _copy_diff(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.raw_diff)

    def _copy_hash(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.commit_row["commit_hash"])

    def _request_revert(self) -> None:
        if self.on_revert:
            self.revert_btn.config(state="disabled")
            self.on_revert(self.commit_row)
            self.destroy()
