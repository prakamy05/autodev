import json
import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import agent
import db
import ui_theme
import win_system
from dialogs import DAY_NAMES, DiffViewerDialog, PlanGeneratorDialog, ProjectDialog, TaskDialog
from scheduler import LocalScheduler
from wizard import SetupWizard

STATUS_LABELS = {
    "idle": "Scheduled",
    "pending_network": "Pending (No Internet)",
    "push_pending": "Push Pending (Offline)",
    "queued": "Queued",
    "running": "Running...",
    "done": "Completed",
    "failed": "Failed",
}

MODE_SHORT = {
    "repo_stage": "1. In-Repo",
    "file_replace": "2. Replace File",
    "ai_update": "3. AI Update",
    "revert": "Revert",
    "llm_edit": "3. AI Update",
    "stage_ai_msg": "1. In-Repo",
    "stage_direct": "1. In-Repo",
}

MODE_FILTER_MAP = {
    "All Modes": None,
    "1. In-Repo File Commit": "repo_stage",
    "2. Replace Repo File (External)": "file_replace",
    "3. AI Code Update (Review & Apply)": "ai_update",
}

COMMIT_STATUS_LABELS = {
    "committed": "Committed",
    "push_pending": "Push Pending",
    "reverted": "Reverted",
    "revert_commit": "Revert Commit",
}


class AutoDevApp(tk.Tk):
    def __init__(self, start_minimized: bool = False):
        super().__init__()
        self.title("AutoDev Local")
        self.geometry("1240x760")
        self.minsize(1020, 620)

        cfg = db.load_config()
        self.theme_name = cfg.get("theme", "dark")
        self.palette = ui_theme.apply_theme(self, self.theme_name)
        self.active_view = "schedule"

        self.scheduler = LocalScheduler()
        self._last_ui_ver = -1
        self.tray = win_system.TrayController(
            on_show=lambda: self.after(0, self._restore_window),
            on_check_now=lambda: self.after(0, self.scheduler.wake),
            on_quit=lambda: self.after(0, self._quit_app),
        )

        self._build_topbar()
        self._build_shell()
        self._build_statusbar()
        self._bind_shortcuts()
        self._refresh_all()
        self._show_view("schedule")

        self.protocol("WM_DELETE_WINDOW", self._on_close_button)
        self.tray.start()
        self.scheduler.start()
        self.after(1000, self._poll)

        if start_minimized and win_system.TRAY_AVAILABLE:
            self.withdraw()
        elif not cfg.get("setup_complete"):
            self.after(200, self._open_wizard)

    # ───────────────────────── Shell & Chrome ─────────────────────────

    def _build_topbar(self) -> None:
        p = self.palette
        self.topbar = tk.Frame(self, bg=p["topbar_bg"], height=56)
        self.topbar.pack(fill="x")
        self.topbar.pack_propagate(False)

        brand = tk.Frame(self.topbar, bg=p["topbar_bg"])
        brand.pack(side="left", padx=(16, 12))
        tk.Label(brand, text="AutoDev Local", bg=p["topbar_bg"], fg="#f0f6fc", font=("Segoe UI", 12, "bold")).pack(side="left")
        tk.Label(
            brand, text=" v2 ", bg="#21262d", fg="#8b949e", font=("Segoe UI", 8, "bold"), padx=4, pady=1
        ).pack(side="left", padx=(8, 0))

        self.net_badge = tk.Label(self.topbar, text=" ● Checking... ", bg="#30363d", fg="#e6edf3", font=("Segoe UI", 8, "bold"), padx=9, pady=3)
        self.net_badge.pack(side="left", padx=6)
        self.queue_lbl = tk.Label(self.topbar, text="Pending: 0  •  Running: 0", bg=p["topbar_bg"], fg="#8b949e", font=("Segoe UI", 9))
        self.queue_lbl.pack(side="left", padx=10)

        right = tk.Frame(self.topbar, bg=p["topbar_bg"])
        right.pack(side="right", padx=14)
        self.theme_btn = tk.Button(
            right,
            text="Light Mode" if self.theme_name == "dark" else "Dark Mode",
            bg="#21262d", fg="#e6edf3", activebackground="#30363d", activeforeground="#ffffff",
            bd=0, relief="flat", padx=10, pady=5, font=("Segoe UI", 8), cursor="hand2",
            command=self._toggle_theme,
        )
        self.theme_btn.pack(side="right", padx=(6, 0))
        ttk.Button(right, text="+ New Task", style="Accent.TButton", command=self._add_task).pack(side="right", padx=4)
        ttk.Button(right, text="+ AI Plan", command=self._open_plan_generator).pack(side="right", padx=4)
        ttk.Button(right, text="Check Pending", command=self._force_check).pack(side="right", padx=4)

        self.topbar_sep = tk.Frame(self, bg=p["border"], height=1)
        self.topbar_sep.pack(fill="x")

    def _build_shell(self) -> None:
        p = self.palette
        self.container = ttk.Frame(self)
        self.container.pack(fill="both", expand=True)

        self.sidebar = tk.Frame(self.container, bg=p["sidebar_bg"], width=210)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        self.sidebar_sep = tk.Frame(self.container, bg=p["border"], width=1)
        self.sidebar_sep.pack(side="left", fill="y")

        self.sidebar_hdr = tk.Label(
            self.sidebar, text="WORKSPACE", bg=p["sidebar_bg"], fg=p["text_muted"],
            font=("Segoe UI", 8, "bold"), anchor="w", padx=18, pady=12,
        )
        self.sidebar_hdr.pack(fill="x")

        self.nav_items: dict[str, tuple[tk.Frame, tk.Frame, tk.Button]] = {}
        self.nav_base_labels = {
            "schedule": "Schedule",
            "queue": "Queue & History",
            "repos": "Repositories",
            "settings": "Settings",
            "logs": "Activity Logs",
        }
        for key, label in self.nav_base_labels.items():
            row = tk.Frame(self.sidebar, bg=p["sidebar_bg"])
            row.pack(fill="x", pady=1)
            bar = tk.Frame(row, bg=p["sidebar_bg"], width=3)
            bar.pack(side="left", fill="y")
            btn = tk.Button(
                row, text=f"  {label}", anchor="w", bd=0, relief="flat",
                bg=p["sidebar_bg"], fg=p["text"], activebackground=p["sidebar_hover"],
                activeforeground=p["text"], font=("Segoe UI", 10), padx=12, pady=10,
                cursor="hand2", command=lambda k=key: self._show_view(k),
            )
            btn.pack(side="left", fill="x", expand=True)
            btn.bind("<Enter>", lambda _e, k=key: self._on_nav_hover(k, True))
            btn.bind("<Leave>", lambda _e, k=key: self._on_nav_hover(k, False))
            self.nav_items[key] = (row, bar, btn)

        self.sidebar_footer = tk.Label(
            self.sidebar,
            text="Shortcuts:\nCtrl+N  New Task\nCtrl+P  AI Plan\nF5       Check Pending",
            bg=p["sidebar_bg"], fg=p["text_muted"], font=("Segoe UI", 8),
            justify="left", anchor="w", padx=18, pady=14,
        )
        self.sidebar_footer.pack(side="bottom", fill="x")

        self.content = ttk.Frame(self.container, padding=16)
        self.content.pack(side="left", fill="both", expand=True)

        self.views = {
            "schedule": self._build_schedule_view(),
            "queue": self._build_queue_history_view(),
            "repos": self._build_repos_view(),
            "settings": self._build_settings_view(),
            "logs": self._build_logs_view(),
        }

    def _build_statusbar(self) -> None:
        p = self.palette
        self.status_sep = tk.Frame(self, bg=p["border"], height=1)
        self.status_sep.pack(fill="x")
        self.statusbar = tk.Frame(self, bg=p["surface"], height=26)
        self.statusbar.pack(fill="x")
        self.statusbar.pack_propagate(False)
        self.status_left = tk.Label(
            self.statusbar, text="Ready", bg=p["surface"], fg=p["text_muted"],
            font=("Segoe UI", 8), padx=12, anchor="w",
        )
        self.status_left.pack(side="left", fill="x", expand=True)
        cfg = db.load_config()
        self.status_right = tk.Label(
            self.statusbar,
            text=f"Poll: {cfg.get('poll_seconds', 15)}s  •  Parallel: {cfg.get('max_parallel', 4)}  •  Theme: {self.theme_name.title()}",
            bg=p["surface"], fg=p["text_muted"], font=("Segoe UI", 8), padx=12, anchor="e",
        )
        self.status_right.pack(side="right")

    def _set_status(self, msg: str) -> None:
        if hasattr(self, "status_left"):
            self.status_left.config(text=msg)

    def _bind_shortcuts(self) -> None:
        self.bind("<Control-n>", lambda _e: self._add_task())
        self.bind("<Control-p>", lambda _e: self._open_plan_generator())
        self.bind("<F5>", lambda _e: self._force_check())

    def _on_nav_hover(self, key: str, entering: bool) -> None:
        if key == self.active_view:
            return
        p = self.palette
        row, bar, btn = self.nav_items[key]
        bg = p["sidebar_hover"] if entering else p["sidebar_bg"]
        row.config(bg=bg)
        bar.config(bg=bg)
        btn.config(bg=bg)

    def _show_view(self, key: str) -> None:
        self.active_view = key
        p = self.palette
        for k, v in self.views.items():
            v.pack_forget() if k != key else v.pack(fill="both", expand=True)
            row, bar, btn = self.nav_items[k]
            if k == key:
                row.config(bg=p["sidebar_active_bg"])
                bar.config(bg=p["accent"])
                btn.config(bg=p["sidebar_active_bg"], fg=p["sidebar_active_fg"], font=("Segoe UI", 10, "bold"))
            else:
                row.config(bg=p["sidebar_bg"])
                bar.config(bg=p["sidebar_bg"])
                btn.config(bg=p["sidebar_bg"], fg=p["text"], font=("Segoe UI", 10, "normal"))

    def _toggle_theme(self) -> None:
        new_theme = "light" if self.theme_name == "dark" else "dark"
        self._apply_theme_live(new_theme, save=True)

    def _apply_theme_live(self, theme_name: str, save: bool = False) -> None:
        self.theme_name = "light" if str(theme_name).lower() == "light" else "dark"
        if save:
            cfg = db.load_config()
            cfg["theme"] = self.theme_name
            db.save_config(cfg)
        if hasattr(self, "s_theme"):
            self.s_theme.set(self.theme_name)

        p = ui_theme.apply_theme(self, self.theme_name)
        self.palette = p

        # Update tk.Frame / tk.Label / tk.Text chrome
        self.topbar.config(bg=p["topbar_bg"])
        self.topbar_sep.config(bg=p["border"])
        self.theme_btn.config(text="Light Mode" if self.theme_name == "dark" else "Dark Mode")

        self.sidebar.config(bg=p["sidebar_bg"])
        self.sidebar_sep.config(bg=p["border"])
        self.sidebar_hdr.config(bg=p["sidebar_bg"], fg=p["text_muted"])
        self.sidebar_footer.config(bg=p["sidebar_bg"], fg=p["text_muted"])

        self.status_sep.config(bg=p["border"])
        self.statusbar.config(bg=p["surface"])
        self.status_left.config(bg=p["surface"], fg=p["text_muted"])
        cfg = db.load_config()
        self.status_right.config(
            bg=p["surface"], fg=p["text_muted"],
            text=f"Poll: {cfg.get('poll_seconds', 15)}s  •  Parallel: {cfg.get('max_parallel', 4)}  •  Theme: {self.theme_name.title()}",
        )

        # Update KPI cards
        for card_frame, val_lbl, sub_lbl in self.kpi_cards.values():
            card_frame.config(bg=p["surface"], highlightbackground=p["border"])
            val_lbl.config(bg=p["surface"], fg=p["text"])
            sub_lbl.config(bg=p["surface"], fg=p["text_muted"])

        # Update scrollable settings canvas
        if hasattr(self, "settings_canvas"):
            self.settings_canvas.config(bg=p["bg"])

        # Update Treeview status tags & log widget
        for tree in (self.sched_tree, self.queue_tree, self.commit_tree):
            ui_theme.configure_status_tags(tree)

        ui_theme.style_text_widget(self.log_text, mono=True, size=9)
        for lvl, fg in p["log_tags"].items():
            self.log_text.tag_configure(f"log_{lvl}", foreground=fg)

        self._show_view(self.active_view)
        self._refresh_logs()
        self._set_status(f"Switched to {self.theme_name.title()} theme")

    # ───────────────────────── View 1: Schedule ─────────────────────────

    def _build_schedule_view(self) -> ttk.Frame:
        f = ttk.Frame(self.content)
        p = self.palette

        # KPI Summary Strip
        kpi_row = ttk.Frame(f)
        kpi_row.pack(fill="x", pady=(0, 12))
        self.kpi_cards: dict[str, tuple[tk.Frame, tk.Label, tk.Label]] = {}
        for idx, (key, title) in enumerate([
            ("tasks", "SCHEDULED TASKS"),
            ("pending", "PENDING / QUEUE"),
            ("commits", "RECORDED COMMITS"),
            ("repos", "LINKED REPOS"),
        ]):
            card = tk.Frame(kpi_row, bg=p["surface"], highlightthickness=1, highlightbackground=p["border"], padx=14, pady=10)
            card.pack(side="left", fill="x", expand=True, padx=(0 if idx == 0 else 8, 0))
            sub = tk.Label(card, text=title, bg=p["surface"], fg=p["text_muted"], font=("Segoe UI", 8, "bold"), anchor="w")
            sub.pack(fill="x")
            val = tk.Label(card, text="0", bg=p["surface"], fg=p["text"], font=("Segoe UI", 16, "bold"), anchor="w")
            val.pack(fill="x", pady=(2, 0))
            self.kpi_cards[key] = (card, val, sub)

        # Header & Filters
        hdr = ttk.Frame(f)
        hdr.pack(fill="x", pady=(0, 8))
        ttk.Label(hdr, text="Prompt & Commit Schedule", style="Title.TLabel").pack(side="left")

        flt = ttk.Frame(hdr)
        flt.pack(side="right")
        ttk.Label(flt, text="Search:", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        self.sched_search_var = tk.StringVar()
        self.sched_search_var.trace_add("write", lambda *_: self._refresh_tasks())
        ttk.Entry(flt, textvariable=self.sched_search_var, width=20).pack(side="left", padx=(0, 8))

        self.mode_filter_var = tk.StringVar(value="All Modes")
        m_cb = ttk.Combobox(flt, textvariable=self.mode_filter_var, values=list(MODE_FILTER_MAP.keys()), state="readonly", width=22)
        m_cb.pack(side="left", padx=(0, 8))
        m_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_tasks())

        self.filter_var = tk.StringVar(value="All Repositories")
        self.filter_cb = ttk.Combobox(flt, textvariable=self.filter_var, state="readonly", width=20)
        self.filter_cb.pack(side="left")
        self.filter_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_tasks())

        # Table + Scrollbar
        tframe = ttk.Frame(f)
        tframe.pack(fill="both", expand=True)
        cols = ("status", "project", "mode", "task", "when", "sign", "msg")
        self.sched_tree = ttk.Treeview(tframe, columns=cols, show="headings", selectmode="browse")
        for key, lbl, w in [
            ("status", "Status", 148), ("project", "Repository", 125), ("mode", "Mode", 118),
            ("task", "Task", 170), ("when", "Day / Time", 145), ("sign", "Sign", 56), ("msg", "Commit Msg / Notes", 230),
        ]:
            self.sched_tree.heading(key, text=lbl)
            self.sched_tree.column(key, width=w, anchor="w")
        ui_theme.configure_status_tags(self.sched_tree)
        ui_theme.attach_tree_sorting(self.sched_tree)
        s_yscroll = ttk.Scrollbar(tframe, orient="vertical", command=self.sched_tree.yview)
        self.sched_tree.configure(yscrollcommand=s_yscroll.set)
        s_yscroll.pack(side="right", fill="y")
        self.sched_tree.pack(fill="both", expand=True)
        self.sched_tree.bind("<Double-1>", lambda _e: self._edit_task(self.sched_tree))

        # Right-click context menu on schedule rows
        self.sched_menu = tk.Menu(self, tearoff=0)
        self.sched_menu.add_command(label="Run Now", command=lambda: self._run_task(self.sched_tree))
        self.sched_menu.add_command(label="Edit Task...", command=lambda: self._edit_task(self.sched_tree))
        self.sched_menu.add_command(label="Duplicate Task", command=lambda: self._duplicate_task(self.sched_tree))
        self.sched_menu.add_command(label="Toggle Enable", command=lambda: self._toggle_task(self.sched_tree))
        self.sched_menu.add_separator()
        self.sched_menu.add_command(label="Delete Task", command=lambda: self._delete_task(self.sched_tree))
        self.sched_tree.bind("<Button-3>", self._show_sched_menu)

        tb = ttk.Frame(f, padding=(0, 10, 0, 0))
        tb.pack(fill="x")
        ttk.Button(tb, text="+ Add Task", style="Accent.TButton", command=self._add_task).pack(side="left", padx=(0, 4))
        ttk.Button(tb, text="+ AI Plan", command=self._open_plan_generator).pack(side="left", padx=3)
        ttk.Button(tb, text="Edit", command=lambda: self._edit_task(self.sched_tree)).pack(side="left", padx=3)
        ttk.Button(tb, text="Duplicate", command=lambda: self._duplicate_task(self.sched_tree)).pack(side="left", padx=3)
        ttk.Button(tb, text="Toggle Enable", command=lambda: self._toggle_task(self.sched_tree)).pack(side="left", padx=3)
        ttk.Button(tb, text="Run Now", command=lambda: self._run_task(self.sched_tree)).pack(side="left", padx=3)
        ttk.Button(tb, text="Delete", style="Danger.TButton", command=lambda: self._delete_task(self.sched_tree)).pack(side="right")
        return f

    # ───────────────────────── View 2: Queue & Commit History ─────────────────────────

    def _build_queue_history_view(self) -> ttk.Frame:
        f = ttk.Frame(self.content)
        ttk.Label(f, text="Queue & Commit History", style="Title.TLabel").pack(anchor="w", pady=(0, 10))

        pane = ttk.PanedWindow(f, orient="vertical")
        pane.pack(fill="both", expand=True)

        # Top pane: Active / Pending / Failed Task Queue
        q_frame = ttk.LabelFrame(pane, text="Active & Pending Task Queue", padding=8)
        qt_wrap = ttk.Frame(q_frame, style="Surface.TFrame")
        qt_wrap.pack(fill="both", expand=True)
        qcols = ("status", "project", "mode", "task", "when", "info")
        self.queue_tree = ttk.Treeview(qt_wrap, columns=qcols, show="headings", selectmode="browse", height=6)
        for key, lbl, w in [
            ("status", "Status", 160), ("project", "Repository", 125), ("mode", "Mode", 115),
            ("task", "Task", 170), ("when", "Slot / Time", 145), ("info", "Notes / Error", 250),
        ]:
            self.queue_tree.heading(key, text=lbl)
            self.queue_tree.column(key, width=w, anchor="w")
        ui_theme.configure_status_tags(self.queue_tree)
        ui_theme.attach_tree_sorting(self.queue_tree)
        qyscroll = ttk.Scrollbar(qt_wrap, orient="vertical", command=self.queue_tree.yview)
        self.queue_tree.configure(yscrollcommand=qyscroll.set)
        qyscroll.pack(side="right", fill="y")
        self.queue_tree.pack(fill="both", expand=True)
        qtb = ttk.Frame(q_frame, style="Surface.TFrame", padding=(0, 8, 0, 0))
        qtb.pack(fill="x")
        ttk.Button(qtb, text="Retry Selected", style="Accent.TButton", command=lambda: self._run_task(self.queue_tree)).pack(side="left", padx=(0, 4))
        ttk.Button(qtb, text="Check All Pending", command=self._force_check).pack(side="left", padx=3)
        pane.add(q_frame, weight=1)

        # Bottom pane: Commit History with Diff Viewer, Filters & One-Click Revert
        c_frame = ttk.LabelFrame(pane, text="Commit History (Double-click row to View Diff)", padding=8)

        flt = ttk.Frame(c_frame, style="Surface.TFrame", padding=(0, 0, 0, 8))
        flt.pack(fill="x")
        ttk.Label(flt, text="Repo:", style="SurfaceMuted.TLabel").pack(side="left", padx=(0, 4))
        self.commit_repo_var = tk.StringVar(value="All Repositories")
        self.commit_repo_cb = ttk.Combobox(flt, textvariable=self.commit_repo_var, state="readonly", width=22)
        self.commit_repo_cb.pack(side="left", padx=(0, 12))
        self.commit_repo_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_commits())

        ttk.Label(flt, text="Search:", style="SurfaceMuted.TLabel").pack(side="left", padx=(0, 4))
        self.commit_search_var = tk.StringVar()
        self.commit_search_var.trace_add("write", lambda *_: self._refresh_commits())
        ttk.Entry(flt, textvariable=self.commit_search_var, width=28).pack(side="left", fill="x", expand=True)

        ct_wrap = ttk.Frame(c_frame, style="Surface.TFrame")
        ct_wrap.pack(fill="both", expand=True)
        ccols = ("status", "hash", "project", "msg", "mode", "sign", "when", "note")
        self.commit_tree = ttk.Treeview(ct_wrap, columns=ccols, show="headings", selectmode="browse", height=9)
        for key, lbl, w in [
            ("status", "Status", 108), ("hash", "Hash", 76), ("project", "Repository", 120),
            ("msg", "Commit Message", 275), ("mode", "Mode", 105), ("sign", "Sign", 56),
            ("when", "Timestamp", 132), ("note", "Reverted By / Error", 145),
        ]:
            self.commit_tree.heading(key, text=lbl)
            self.commit_tree.column(key, width=w, anchor="w")
        ui_theme.configure_status_tags(self.commit_tree)
        ui_theme.attach_tree_sorting(self.commit_tree)
        cyscroll = ttk.Scrollbar(ct_wrap, orient="vertical", command=self.commit_tree.yview)
        self.commit_tree.configure(yscrollcommand=cyscroll.set)
        cyscroll.pack(side="right", fill="y")
        self.commit_tree.pack(fill="both", expand=True)
        self.commit_tree.bind("<Double-1>", lambda _e: self._open_diff_viewer())

        self.commit_menu = tk.Menu(self, tearoff=0)
        self.commit_menu.add_command(label="View Diff", command=self._open_diff_viewer)
        self.commit_menu.add_command(label="Copy Commit Hash", command=self._copy_selected_commit_hash)
        self.commit_menu.add_separator()
        self.commit_menu.add_command(label="Revert Commit...", command=self._revert_selected_commit)
        self.commit_tree.bind("<Button-3>", self._show_commit_menu)

        ctb = ttk.Frame(c_frame, style="Surface.TFrame", padding=(0, 8, 0, 0))
        ctb.pack(fill="x")
        ttk.Button(ctb, text="View Diff", style="Accent.TButton", command=self._open_diff_viewer).pack(side="left", padx=(0, 4))
        ttk.Button(ctb, text="Copy Hash", command=self._copy_selected_commit_hash).pack(side="left", padx=3)
        ttk.Button(ctb, text="Revert Commit", style="Danger.TButton", command=self._revert_selected_commit).pack(side="left", padx=3)
        ttk.Button(ctb, text="Refresh", command=self._refresh_commits).pack(side="right")
        pane.add(c_frame, weight=2)
        return f

    # ───────────────────────── View 3: Repositories ─────────────────────────

    def _build_repos_view(self) -> ttk.Frame:
        f = ttk.Frame(self.content)
        ttk.Label(f, text="Linked Repositories", style="Title.TLabel").pack(anchor="w", pady=(0, 10))

        tframe = ttk.Frame(f)
        tframe.pack(fill="both", expand=True)
        self.proj_tree = ttk.Treeview(
            tframe, columns=("name", "path", "branch", "provider", "sign", "push"), show="headings", selectmode="browse"
        )
        for key, lbl, w in [
            ("name", "Name", 150), ("path", "Local Path", 340), ("branch", "Branch", 135),
            ("provider", "Provider / Model", 210), ("sign", "Sign", 65), ("push", "Push", 58),
        ]:
            self.proj_tree.heading(key, text=lbl)
            self.proj_tree.column(key, width=w, anchor="w")
        ui_theme.attach_tree_sorting(self.proj_tree)
        pyscroll = ttk.Scrollbar(tframe, orient="vertical", command=self.proj_tree.yview)
        self.proj_tree.configure(yscrollcommand=pyscroll.set)
        pyscroll.pack(side="right", fill="y")
        self.proj_tree.pack(fill="both", expand=True)
        self.proj_tree.bind("<Double-1>", lambda _e: self._edit_project())

        self.proj_menu = tk.Menu(self, tearoff=0)
        self.proj_menu.add_command(label="+ New Task for Repo", command=self._add_task_for_selected_repo)
        self.proj_menu.add_command(label="Edit Repository...", command=self._edit_project)
        self.proj_menu.add_command(label="Open Folder", command=self._open_repo_folder)
        self.proj_menu.add_separator()
        self.proj_menu.add_command(label="Remove Repository", command=self._delete_project)
        self.proj_tree.bind("<Button-3>", self._show_proj_menu)

        pb = ttk.Frame(f, padding=(0, 10, 0, 0))
        pb.pack(fill="x")
        ttk.Button(pb, text="+ Link Repo", style="Accent.TButton", command=lambda: ProjectDialog(self, on_save=self._refresh_all)).pack(side="left", padx=(0, 4))
        ttk.Button(pb, text="+ New Task for Repo", command=self._add_task_for_selected_repo).pack(side="left", padx=3)
        ttk.Button(pb, text="Edit", command=self._edit_project).pack(side="left", padx=3)
        ttk.Button(pb, text="Open Folder", command=self._open_repo_folder).pack(side="left", padx=3)
        ttk.Button(pb, text="Remove", style="Danger.TButton", command=self._delete_project).pack(side="right")
        return f

    # ───────────────────────── View 4: Settings (Scrollable) ─────────────────────────

    def _build_settings_view(self) -> ttk.Frame:
        wrap = ttk.Frame(self.content)
        hdr = ttk.Frame(wrap)
        hdr.pack(fill="x", pady=(0, 10))
        ttk.Label(hdr, text="Settings & Preferences", style="Title.TLabel").pack(side="left")
        ttk.Button(hdr, text="Re-run Setup Wizard", command=self._open_wizard).pack(side="right")

        # Scrollable canvas so settings never clip on 1366x768 or 150% Windows DPI
        scroll_wrap = ttk.Frame(wrap)
        scroll_wrap.pack(fill="both", expand=True)
        self.settings_canvas = tk.Canvas(scroll_wrap, bg=self.palette["bg"], highlightthickness=0, bd=0)
        vbar = ttk.Scrollbar(scroll_wrap, orient="vertical", command=self.settings_canvas.yview)
        self.settings_canvas.configure(yscrollcommand=vbar.set)
        vbar.pack(side="right", fill="y")
        self.settings_canvas.pack(side="left", fill="both", expand=True)

        outer = ttk.Frame(self.settings_canvas, padding=(0, 0, 10, 10))
        win_id = self.settings_canvas.create_window((0, 0), window=outer, anchor="nw")
        outer.bind("<Configure>", lambda _e: self.settings_canvas.configure(scrollregion=self.settings_canvas.bbox("all")))
        self.settings_canvas.bind("<Configure>", lambda e: self.settings_canvas.itemconfigure(win_id, width=e.width))

        cfg = db.load_config()
        g_env = agent.inspect_git_env()

        # Section 1: API Keys
        llm = ttk.LabelFrame(outer, text="LLM API Keys (Local Only: %APPDATA%\\AutoDevLocal\\config.json)", padding=12)
        llm.pack(fill="x", pady=(0, 10))
        self.cfg_vars = {}
        self.test_lbl = ttk.Label(llm, text="", style="SurfaceMuted.TLabel")
        for r, (k, lbl, secret, prov_name) in enumerate([
            ("gemini_api_key", "Gemini API Key", True, "gemini"),
            ("groq_api_key", "Groq API Key", True, "groq"),
            ("openrouter_api_key", "OpenRouter API Key", True, "openrouter"),
            ("ollama_url", "Ollama Local URL", False, "ollama"),
        ]):
            ttk.Label(llm, text=lbl, width=22, style="Surface.TLabel").grid(row=r, column=0, sticky="w", pady=3)
            v = tk.StringVar(value=str(cfg.get(k, "")))
            self.cfg_vars[k] = v
            ttk.Entry(llm, textvariable=v, width=48, show="*" if secret else "").grid(row=r, column=1, sticky="w", pady=3, padx=(0, 8))
            ttk.Button(llm, text="Test", width=7, command=lambda p=prov_name, var=v: self._test_settings_key(p, var.get())).grid(row=r, column=2, pady=3)
        self.test_lbl.grid(row=4, column=1, columnspan=2, sticky="w", pady=(6, 0))

        # Section 2: Git Identity & Signing Key
        gitf = ttk.LabelFrame(outer, text=f"Git Identity & Signing ({g_env['version'] or 'not found'})", padding=12)
        gitf.pack(fill="x", pady=(0, 10))
        self.s_git_name = tk.StringVar(value=g_env["user_name"])
        self.s_git_email = tk.StringVar(value=g_env["user_email"])
        self.s_git_key = tk.StringVar(value=g_env["signing_key"])
        self.s_git_fmt = tk.StringVar(value=g_env["gpg_format"] or "openpgp")
        self.s_signoff_by = tk.StringVar(value=cfg.get("default_sign_off_by", ""))

        ttk.Label(gitf, text="user.name", width=22, style="Surface.TLabel").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(gitf, textvariable=self.s_git_name, width=38).grid(row=0, column=1, sticky="w", pady=3)
        ttk.Label(gitf, text="user.email", width=22, style="Surface.TLabel").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(gitf, textvariable=self.s_git_email, width=38).grid(row=1, column=1, sticky="w", pady=3)
        ttk.Label(gitf, text="Default Signed-off-by", width=22, style="Surface.TLabel").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Entry(gitf, textvariable=self.s_signoff_by, width=38).grid(row=2, column=1, sticky="w", pady=3)
        ttk.Label(gitf, text="GPG/SSH Key & Format", width=22, style="Surface.TLabel").grid(row=3, column=0, sticky="w", pady=3)
        sf = ttk.Frame(gitf, style="Surface.TFrame")
        sf.grid(row=3, column=1, sticky="w", pady=3)
        ttk.Combobox(sf, textvariable=self.s_git_fmt, values=["openpgp", "ssh"], state="readonly", width=9).pack(side="left", padx=(0, 6))
        ttk.Entry(sf, textvariable=self.s_git_key, width=27).pack(side="left")

        # Section 3: Preferences, Appearance & Windows Integration
        pref = ttk.LabelFrame(outer, text="Scheduling, Patching, Appearance & Windows Tray", padding=12)
        pref.pack(fill="x", pady=(0, 12))
        for r, (k, lbl) in enumerate([
            ("poll_seconds", "Check Interval (sec)"),
            ("max_parallel", "Max Parallel Projects"),
            ("patch_line_threshold", "SEARCH/REPLACE Threshold (lines)"),
        ]):
            ttk.Label(pref, text=lbl, width=30, style="Surface.TLabel").grid(row=r, column=0, sticky="w", pady=3)
            v = tk.StringVar(value=str(cfg.get(k, "")))
            self.cfg_vars[k] = v
            ttk.Entry(pref, textvariable=v, width=10).grid(row=r, column=1, sticky="w", pady=3)

        ttk.Label(pref, text="UI Theme", width=30, style="Surface.TLabel").grid(row=3, column=0, sticky="w", pady=3)
        self.s_theme = tk.StringVar(value=self.theme_name)
        t_cb = ttk.Combobox(pref, textvariable=self.s_theme, values=["dark", "light"], state="readonly", width=10)
        t_cb.grid(row=3, column=1, sticky="w", pady=3)
        t_cb.bind("<<ComboboxSelected>>", lambda _e: self._apply_theme_live(self.s_theme.get(), save=False))

        self.s_signoff = tk.BooleanVar(value=bool(cfg.get("default_sign_off", True)))
        self.s_gpg = tk.BooleanVar(value=bool(cfg.get("default_gpg_sign", False)))
        self.s_tray = tk.BooleanVar(value=bool(cfg.get("minimize_to_tray", True)))
        self.s_startup = tk.BooleanVar(value=win_system.is_startup_enabled())

        ttk.Checkbutton(pref, text="Default Sign-off commits (-s)", variable=self.s_signoff).grid(row=0, column=2, sticky="w", padx=20)
        ttk.Checkbutton(pref, text="Default GPG/SSH Sign (-S)", variable=self.s_gpg).grid(row=1, column=2, sticky="w", padx=20)
        ttk.Checkbutton(pref, text="Minimize to system tray on close", variable=self.s_tray).grid(row=2, column=2, sticky="w", padx=20)
        ttk.Checkbutton(pref, text="Start with Windows (minimized)", variable=self.s_startup).grid(row=3, column=2, sticky="w", padx=20)

        ttk.Button(outer, text="Save All Settings", style="Accent.TButton", command=self._save_settings).pack(anchor="w")
        return wrap

    # ───────────────────────── View 5: Activity Logs ─────────────────────────

    def _build_logs_view(self) -> ttk.Frame:
        f = ttk.Frame(self.content)
        hdr = ttk.Frame(f)
        hdr.pack(fill="x", pady=(0, 8))
        ttk.Label(hdr, text="Activity Logs", style="Title.TLabel").pack(side="left")

        rbar = ttk.Frame(hdr)
        rbar.pack(side="right")
        ttk.Label(rbar, text="Level:", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        self.log_level_var = tk.StringVar(value="All")
        l_cb = ttk.Combobox(rbar, textvariable=self.log_level_var, values=["All", "OK", "INFO", "WARN", "ERROR"], state="readonly", width=8)
        l_cb.pack(side="left", padx=(0, 8))
        l_cb.bind("<<ComboboxSelected>>", lambda _e: self._refresh_logs())

        ttk.Label(rbar, text="Filter:", style="Muted.TLabel").pack(side="left", padx=(0, 4))
        self.log_search_var = tk.StringVar()
        self.log_search_var.trace_add("write", lambda *_: self._refresh_logs())
        ttk.Entry(rbar, textvariable=self.log_search_var, width=22).pack(side="left", padx=(0, 10))

        ttk.Button(rbar, text="Refresh", command=self._refresh_logs).pack(side="left", padx=2)
        ttk.Button(rbar, text="Copy", command=self._copy_logs).pack(side="left", padx=2)
        ttk.Button(rbar, text="Clear", style="Danger.TButton", command=self._clear_logs).pack(side="left", padx=2)

        lframe = ttk.Frame(f)
        lframe.pack(fill="both", expand=True)
        self.log_text = tk.Text(lframe, state="disabled", wrap="none")
        ui_theme.style_text_widget(self.log_text, mono=True, size=9)
        for lvl, fg in self.palette["log_tags"].items():
            self.log_text.tag_configure(f"log_{lvl}", foreground=fg)
        lyscroll = ttk.Scrollbar(lframe, orient="vertical", command=self.log_text.yview)
        lxscroll = ttk.Scrollbar(lframe, orient="horizontal", command=self.log_text.xview)
        self.log_text.configure(yscrollcommand=lyscroll.set, xscrollcommand=lxscroll.set)
        lyscroll.pack(side="right", fill="y")
        lxscroll.pack(side="bottom", fill="x")
        self.log_text.pack(fill="both", expand=True)
        return f

    # ───────────────────────── Refresh Helpers ─────────────────────────

    def _format_sched(self, t: dict) -> str:
        prefix = "" if t["enabled"] else "[OFF] "
        if t["schedule_type"] == "once":
            return f"{prefix}Once {t['once_date']} {t['time_hhmm']}"
        days = sorted(json.loads(t["days_json"] or "[]"))
        return f"{prefix}{','.join(DAY_NAMES[d] for d in days)} @ {t['time_hhmm']}"

    def _sign_badge(self, sign_off: int, gpg_signed: int) -> str:
        parts = []
        if sign_off:
            parts.append("-s")
        if gpg_signed:
            parts.append("-S")
        return " ".join(parts) or "-"

    def _refresh_all(self) -> None:
        projs = db.list_projects()
        self.proj_tree.delete(*self.proj_tree.get_children())
        names = ["All Repositories"]
        for p in projs:
            names.append(p["name"])
            self.proj_tree.insert(
                "", "end", iid=str(p["id"]),
                values=(
                    p["name"], p["repo_path"], p["branch"],
                    f"{p['provider']} / {p['model']}",
                    self._sign_badge(p.get("default_sign_off", 1), p.get("default_gpg_sign", 0)),
                    "Yes" if p["auto_push"] else "No",
                ),
            )
        self.filter_cb["values"] = names
        if self.filter_var.get() not in names:
            self.filter_var.set("All Repositories")
        self.kpi_cards["repos"][1].config(text=str(len(projs)))
        self._refresh_tasks()
        self._refresh_commits()
        self._refresh_logs()

    def _refresh_tasks(self) -> None:
        filt = self.filter_var.get()
        mode_filt = MODE_FILTER_MAP.get(self.mode_filter_var.get())
        query = self.sched_search_var.get().strip().lower()

        self.sched_tree.delete(*self.sched_tree.get_children())
        self.queue_tree.delete(*self.queue_tree.get_children())
        pending_cnt = running_cnt = failed_cnt = enabled_cnt = 0

        tasks = db.list_tasks()
        for t in tasks:
            st = t["status"]
            if t["enabled"]:
                enabled_cnt += 1
            if st in ("pending_network", "push_pending", "queued"):
                pending_cnt += 1
            if st == "running":
                running_cnt += 1
            if st == "failed":
                failed_cnt += 1

            mode_key = db.normalize_mode(t.get("mode", "repo_stage"))
            mode_lbl = MODE_SHORT.get(mode_key, mode_key)
            if mode_key == "ai_update" and agent.parse_approved_preview(t.get("preview_json")) is not None:
                mode_lbl = "3. AI (Approved)"
            elif mode_key == "file_replace":
                try:
                    n_pairs = len(json.loads(t.get("replacements_json") or "[]"))
                    mode_lbl = f"2. Replace ({n_pairs})"
                except json.JSONDecodeError:
                    pass
            sign_lbl = self._sign_badge(t.get("sign_off", 1), t.get("gpg_sign", 0))
            msg_note = t.get("commit_message", "").splitlines()[0] if t.get("commit_message") else (
                "(AI commit msg)" if t.get("use_ai_msg") else (t["last_error"] or "")
            )

            repo_ok = filt == "All Repositories" or t["project_name"] == filt
            mode_ok = mode_filt is None or mode_key == mode_filt
            hay = f"{t['name']} {t['project_name']} {mode_lbl} {msg_note}".lower()
            search_ok = not query or query in hay

            if repo_ok and mode_ok and search_ok:
                self.sched_tree.insert(
                    "", "end", iid=str(t["id"]), tags=(st,),
                    values=(STATUS_LABELS.get(st, st), t["project_name"], mode_lbl, t["name"], self._format_sched(t), sign_lbl, msg_note),
                )
            if st in ("pending_network", "push_pending", "queued", "running", "failed"):
                self.queue_tree.insert(
                    "", "end", iid=str(t["id"]), tags=(st,),
                    values=(STATUS_LABELS.get(st, st), t["project_name"], mode_lbl, t["name"], t["pending_slot"] or self._format_sched(t), t["last_error"] or ""),
                )

        active_push_task_ids = {t["id"] for t in tasks if t["status"] in ("push_pending", "queued", "running")}
        pending_cnt += sum(
            1 for cm in db.list_commits(limit=100)
            if cm["status"] == "push_pending" and cm.get("task_id") not in active_push_task_ids
        )
        self.queue_lbl.config(text=f"Pending: {pending_cnt}  •  Running: {running_cnt}")
        self.kpi_cards["tasks"][1].config(text=f"{enabled_cnt} / {len(tasks)}")
        self.kpi_cards["pending"][1].config(text=str(pending_cnt + running_cnt))

        # Live badge count on Queue & History sidebar nav item
        badge_total = pending_cnt + running_cnt + failed_cnt
        q_lbl = f"  Queue & History ({badge_total})" if badge_total > 0 else "  Queue & History"
        self.nav_items["queue"][2].config(text=q_lbl)
        self.tray.update_status(self.scheduler.online, pending_cnt, running_cnt)

    def _refresh_commits(self) -> None:
        repo_names = ["All Repositories"] + [p["name"] for p in db.list_projects()]
        self.commit_repo_cb["values"] = repo_names
        if self.commit_repo_var.get() not in repo_names:
            self.commit_repo_var.set("All Repositories")

        selected_repo = self.commit_repo_var.get()
        query = self.commit_search_var.get().strip().lower()
        all_commits = db.list_commits(limit=200)
        self.kpi_cards["commits"][1].config(text=str(len(all_commits)))

        self.commit_tree.delete(*self.commit_tree.get_children())
        for cm in all_commits:
            if selected_repo != "All Repositories" and cm["project_name"] != selected_repo:
                continue
            haystack = f"{cm['commit_hash']} {cm['commit_message']} {cm.get('task_name', '')} {cm['status']}".lower()
            if query and query not in haystack:
                continue
            st = cm["status"]
            note = f"By {cm['reverted_by']}" if cm.get("reverted_by") else (
                f"Reverts {cm['reverts_hash']}" if cm.get("reverts_hash") else (cm.get("last_error") or "")
            )
            self.commit_tree.insert(
                "", "end", iid=str(cm["id"]), tags=(st,),
                values=(
                    COMMIT_STATUS_LABELS.get(st, st),
                    cm["commit_hash"],
                    cm["project_name"],
                    cm["commit_message"],
                    MODE_SHORT.get(cm["mode"], cm["mode"]),
                    self._sign_badge(cm["signed_off"], cm["gpg_signed"]),
                    cm["created_at"].replace("T", " "),
                    note,
                ),
            )

    def _refresh_logs(self) -> None:
        lvl_filt = self.log_level_var.get() if hasattr(self, "log_level_var") else "All"
        q = self.log_search_var.get().strip().lower() if hasattr(self, "log_search_var") else ""

        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        for row in reversed(db.list_logs(250)):
            lvl = row["level"].strip().upper()
            if lvl_filt != "All" and lvl != lvl_filt:
                continue
            line = f"[{row['ts']}] {lvl:5} {row['message']}\n"
            if q and q not in line.lower():
                continue
            tag = f"log_{lvl}" if lvl in ("OK", "INFO", "WARN", "ERROR") else "log_INFO"
            self.log_text.insert("end", line, tag)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _poll(self) -> None:
        p = self.palette
        if self.scheduler.online:
            self.net_badge.config(text=" ● Online ", bg=p["success"], fg="#ffffff")
        else:
            self.net_badge.config(text=" ● Offline (Queuing) ", bg=p["warn"], fg="#ffffff")
        if self.scheduler.ui_version != self._last_ui_ver:
            self._last_ui_ver = self.scheduler.ui_version
            self._refresh_tasks()
            self._refresh_commits()
            self._refresh_logs()
        self.after(1000, self._poll)

    # ───────────────────────── Actions ─────────────────────────

    def _sel(self, tree: ttk.Treeview) -> int | None:
        s = tree.selection()
        return int(s[0]) if s else None

    def _force_check(self) -> None:
        self.scheduler.wake()
        self._set_status("Checking schedule & pending queue...")

    def _open_wizard(self) -> None:
        SetupWizard(self, on_complete=self._refresh_all)

    def _add_task(self, preselect_project_id: int | None = None) -> None:
        projs = db.list_projects()
        if not projs:
            self._show_view("repos")
            messagebox.showinfo("No Repository Linked", "Link a local repository first.")
            return
        TaskDialog(self, projs, on_save=self._refresh_all, preselect_project_id=preselect_project_id)

    def _add_task_for_selected_repo(self) -> None:
        pid = self._sel(self.proj_tree)
        self._add_task(preselect_project_id=pid)

    def _open_plan_generator(self) -> None:
        projs = db.list_projects()
        if not projs:
            self._show_view("repos")
            messagebox.showinfo("No Repository Linked", "Link a local repository first.")
            return
        PlanGeneratorDialog(self, projs, on_save=self._refresh_all)

    def _show_sched_menu(self, event) -> None:
        row_id = self.sched_tree.identify_row(event.y)
        if row_id:
            self.sched_tree.selection_set(row_id)
            self.sched_menu.tk_popup(event.x_root, event.y_root)

    def _show_proj_menu(self, event) -> None:
        row_id = self.proj_tree.identify_row(event.y)
        if row_id:
            self.proj_tree.selection_set(row_id)
            self.proj_menu.tk_popup(event.x_root, event.y_root)

    def _edit_task(self, tree: ttk.Treeview) -> None:
        tid = self._sel(tree)
        if tid:
            TaskDialog(self, db.list_projects(), db.get_task(tid), on_save=self._refresh_all)

    def _duplicate_task(self, tree: ttk.Treeview) -> None:
        tid = self._sel(tree)
        if not tid:
            return
        try:
            new_id = db.duplicate_task(tid)
            if new_id:
                self._refresh_all()
                self._set_status("Duplicated task (disabled by default — edit schedule/files to enable)")
                TaskDialog(self, db.list_projects(), db.get_task(new_id), on_save=self._refresh_all)
        except Exception as exc:
            messagebox.showerror("Duplicate Failed", str(exc))

    def _toggle_task(self, tree: ttk.Treeview) -> None:
        tid = self._sel(tree)
        if tid:
            t = db.get_task(tid)
            new_state = 0 if t["enabled"] else 1
            db.update_task_fields(tid, enabled=new_state)
            self._refresh_tasks()
            self._set_status(f"{'Enabled' if new_state else 'Disabled'} task '{t['name']}'")

    def _run_task(self, tree: ttk.Treeview) -> None:
        tid = self._sel(tree)
        if tid:
            self.scheduler.trigger_now(tid)
            self._refresh_tasks()
            self._set_status("Queued task for immediate execution")

    def _delete_task(self, tree: ttk.Treeview) -> None:
        tid = self._sel(tree)
        if tid and messagebox.askyesno("Delete Task", "Delete this scheduled task?"):
            db.delete_task(tid)
            self._refresh_all()
            self._set_status("Deleted scheduled task")

    def _show_commit_menu(self, event) -> None:
        row_id = self.commit_tree.identify_row(event.y)
        if row_id:
            self.commit_tree.selection_set(row_id)
            self.commit_menu.tk_popup(event.x_root, event.y_root)

    def _copy_selected_commit_hash(self) -> None:
        cid = self._sel(self.commit_tree)
        if not cid:
            return
        cm = db.get_commit(cid)
        if cm:
            self.clipboard_clear()
            self.clipboard_append(cm["commit_hash"])
            self._set_status(f"Copied commit hash {cm['commit_hash']}")

    def _open_diff_viewer(self) -> None:
        cid = self._sel(self.commit_tree)
        if not cid:
            return
        cm = db.get_commit(cid)
        if cm:
            DiffViewerDialog(self, cm, on_revert=self._perform_revert)

    def _revert_selected_commit(self) -> None:
        cid = self._sel(self.commit_tree)
        if not cid:
            return
        cm = db.get_commit(cid)
        if cm:
            self._perform_revert(cm)

    def _perform_revert(self, cm: dict) -> None:
        if cm.get("status") == "reverted":
            messagebox.showinfo("Already Reverted", f"Commit {cm['commit_hash']} was already reverted by {cm['reverted_by']}.")
            return
        if not messagebox.askyesno(
            "Confirm One-Click Revert",
            f"Create a revert commit for:\n\n{cm['commit_hash']} — {cm['commit_message']}\n\nRepository: {cm['project_name']}\n\n(If conflicts occur, git revert is aborted cleanly.)",
        ):
            return

        cfg = db.load_config()
        self._set_status(f"Reverting {cm['commit_hash']}...")

        def _work():
            lock = self.scheduler.get_project_lock(cm["project_id"])
            try:
                with lock:
                    rhash, rmsg, rstatus = agent.revert_commit(
                        repo_path=cm["repo_path"],
                        branch=cm.get("branch", ""),
                        commit_hash=cm["commit_hash"],
                        auto_push=bool(cm.get("auto_push", 1)),
                        sign_off=bool(cm.get("default_sign_off", cfg.get("default_sign_off", True))),
                        sign_off_by=cfg.get("default_sign_off_by", ""),
                        gpg_sign=bool(cm.get("default_gpg_sign", cfg.get("default_gpg_sign", False))),
                    )
                db.update_commit_fields(cm["id"], status="reverted", reverted_by=rhash)
                db.record_commit(
                    project_id=cm["project_id"],
                    task_id=cm.get("task_id"),
                    task_name=f"Revert {cm['commit_hash']}",
                    commit_hash=rhash,
                    commit_message=rmsg,
                    mode="revert",
                    signed_off=bool(cm.get("default_sign_off", cfg.get("default_sign_off", True))),
                    gpg_signed=bool(cm.get("default_gpg_sign", cfg.get("default_gpg_sign", False))),
                    status="push_pending" if rstatus == "push_pending" else "revert_commit",
                    reverts_hash=cm["commit_hash"],
                    last_error="" if rstatus != "push_pending" else "Reverted locally; waiting for internet to push",
                )
                db.add_log("OK", f"[{cm['project_name']}] Reverted {cm['commit_hash']} -> {rhash} ({rstatus})")
                self.after(
                    0,
                    lambda h=rhash, s=rstatus: (
                        self._refresh_tasks(),
                        self._refresh_commits(),
                        self._refresh_logs(),
                        self._set_status(f"Created revert commit {h} ({s})"),
                        messagebox.showinfo("Reverted", f"Created revert commit {h} ({s})."),
                    ) if self.winfo_exists() else None,
                )
            except Exception as exc:
                err_msg = str(exc)
                db.add_log("ERROR", f"[{cm['project_name']}] Revert failed for {cm['commit_hash']}: {err_msg}")
                self.after(
                    0,
                    lambda m=err_msg: (
                        self._refresh_logs(),
                        self._set_status("Revert failed"),
                        messagebox.showerror("Revert Failed", m),
                    ) if self.winfo_exists() else None,
                )

        threading.Thread(target=_work, daemon=True).start()

    def _edit_project(self) -> None:
        pid = self._sel(self.proj_tree)
        if pid:
            ProjectDialog(self, db.get_project(pid), on_save=self._refresh_all)

    def _open_repo_folder(self) -> None:
        pid = self._sel(self.proj_tree)
        if pid and os.name == "nt":
            os.startfile(db.get_project(pid)["repo_path"])

    def _delete_project(self) -> None:
        pid = self._sel(self.proj_tree)
        if pid and messagebox.askyesno("Remove Repository", "Remove this repository and its tasks from AutoDev Local?"):
            db.delete_project(pid)
            self._refresh_all()
            self._set_status("Removed repository")

    def _test_settings_key(self, provider: str, val: str) -> None:
        cfg = db.load_config()
        if provider == "ollama":
            cfg["ollama_url"] = val.strip()
        self.test_lbl.config(text=f"Testing {provider}...")

        def _work():
            ok, msg = agent.test_provider_key(provider, agent.PROVIDERS[provider]["default_model"], val, cfg)
            self.after(0, lambda o=ok, m=msg: self.test_lbl.config(text=("✓ " if o else "✗ ") + m) if self.winfo_exists() else None)

        threading.Thread(target=_work, daemon=True).start()

    def _save_settings(self) -> None:
        try:
            cfg = db.load_config()
            cfg.update({
                "theme": self.s_theme.get(),
                "gemini_api_key": self.cfg_vars["gemini_api_key"].get().strip(),
                "groq_api_key": self.cfg_vars["groq_api_key"].get().strip(),
                "openrouter_api_key": self.cfg_vars["openrouter_api_key"].get().strip(),
                "ollama_url": self.cfg_vars["ollama_url"].get().strip(),
                "poll_seconds": max(5, int(self.cfg_vars["poll_seconds"].get())),
                "max_parallel": max(1, int(self.cfg_vars["max_parallel"].get())),
                "patch_line_threshold": max(50, int(self.cfg_vars["patch_line_threshold"].get())),
                "default_sign_off": self.s_signoff.get(),
                "default_sign_off_by": self.s_signoff_by.get().strip(),
                "default_gpg_sign": self.s_gpg.get(),
                "minimize_to_tray": self.s_tray.get(),
                "start_with_windows": self.s_startup.get(),
            })
        except ValueError:
            messagebox.showwarning("Invalid Value", "Interval, parallel count, and line threshold must be numbers.")
            return
        db.save_config(cfg)
        self._apply_theme_live(cfg["theme"], save=False)
        try:
            agent.set_git_identity(
                self.s_git_name.get(),
                self.s_git_email.get(),
                signing_key=self.s_git_key.get() or None,
                gpg_format=self.s_git_fmt.get() if self.s_git_key.get().strip() else None,
            )
        except Exception as exc:
            messagebox.showwarning("Git Config", str(exc))
        ok, msg = win_system.set_startup(self.s_startup.get(), Path(__file__))
        if not ok:
            messagebox.showwarning("Startup Toggle", msg)
        db.add_log("INFO", "Settings saved")
        self._refresh_logs()
        self._set_status("Settings saved locally")
        messagebox.showinfo("Saved", "Settings updated locally. Restart if you changed Max Parallel.")

    def _clear_logs(self) -> None:
        db.clear_logs()
        self._refresh_logs()
        self._set_status("Cleared activity logs")

    def _copy_logs(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.log_text.get("1.0", "end"))
        self._set_status("Copied logs to clipboard")

    def _restore_window(self) -> None:
        self.deiconify()
        self.lift()
        self.focus_force()

    def _on_close_button(self) -> None:
        if db.load_config().get("minimize_to_tray") and win_system.TRAY_AVAILABLE:
            self.withdraw()
            self.tray.notify("Running in Background", "AutoDev Local is monitoring your schedule in the system tray.")
        else:
            self._quit_app()

    def _quit_app(self) -> None:
        self.scheduler.stop()
        self.tray.stop()
        self.destroy()


if __name__ == "__main__":
    ui_theme.enable_windows_dpi_awareness()
    db.init_db()
    AutoDevApp(start_minimized="--minimized" in sys.argv).mainloop()
