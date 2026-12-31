import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import agent
import db
import ui_theme
import win_system

SCRIPT_ENTRY = Path(__file__).with_name("app.py")


class SetupWizard(tk.Toplevel):
    def __init__(self, parent, on_complete):
        super().__init__(parent)
        self.title("AutoDev Local — Initial Setup")
        self.geometry("660x540")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.palette = ui_theme.style_toplevel(self)
        self.on_complete = on_complete
        self.cfg = db.load_config()
        self.step = 0

        hdr = ttk.Frame(self, padding=(22, 16, 22, 10))
        hdr.pack(fill="x")
        self.title_lbl = ttk.Label(hdr, text="", style="Title.TLabel")
        self.title_lbl.pack(anchor="w")
        self.sub_lbl = ttk.Label(hdr, text="", style="Muted.TLabel")
        self.sub_lbl.pack(anchor="w", pady=(2, 10))
        self.progress = ttk.Progressbar(hdr, maximum=4, value=1)
        self.progress.pack(fill="x")

        ttk.Separator(self).pack(fill="x")
        self.body = ttk.Frame(self, padding=(24, 16))
        self.body.pack(fill="both", expand=True)

        ttk.Separator(self).pack(fill="x")
        foot = ttk.Frame(self, padding=(22, 12))
        foot.pack(fill="x")
        self.back_btn = ttk.Button(foot, text="Back", command=self._back)
        self.back_btn.pack(side="left")
        self.next_btn = ttk.Button(foot, text="Next", style="Accent.TButton", command=self._next)
        self.next_btn.pack(side="right")

        self.pages = [
            self._build_git_page(),
            self._build_repo_page(),
            self._build_llm_page(),
            self._build_prefs_page(),
        ]
        self._show_step(0)
        ui_theme.center_window(self, parent)

    def _build_git_page(self) -> ttk.Frame:
        f = ttk.Frame(self.body)
        env = agent.inspect_git_env()

        status_color = self.palette["success"] if env["installed"] else self.palette["danger"]
        status_text = (
            f"Detected: {env['version']}"
            if env["installed"]
            else "Git not found in PATH — install Git for Windows first."
        )
        tk.Label(f, text=f" ● {status_text} ", bg=status_color, fg="white", padx=10, pady=6, anchor="w", font=("Segoe UI", 9, "bold")).pack(
            fill="x", pady=(0, 14)
        )

        self.git_name = tk.StringVar(value=env["user_name"])
        self.git_email = tk.StringVar(value=env["user_email"])
        self.git_signing_key = tk.StringVar(value=env["signing_key"])
        self.git_gpg_fmt = tk.StringVar(value=env["gpg_format"] or "openpgp")

        ttk.Label(f, text="Commit Author Name (git user.name)").pack(anchor="w")
        ttk.Entry(f, textvariable=self.git_name).pack(fill="x", pady=(2, 10))

        ttk.Label(f, text="Commit Author Email (git user.email)").pack(anchor="w")
        ttk.Entry(f, textvariable=self.git_email).pack(fill="x", pady=(2, 12))

        sig_box = ttk.LabelFrame(f, text="Optional Cryptographic Commit Signing (GPG / SSH)", padding=10)
        sig_box.pack(fill="x", pady=(4, 4))
        row = ttk.Frame(sig_box, style="Surface.TFrame")
        row.pack(fill="x")
        ttk.Label(row, text="Format:", width=9, style="Surface.TLabel").pack(side="left")
        ttk.Combobox(
            row, textvariable=self.git_gpg_fmt, values=["openpgp", "ssh"], state="readonly", width=10
        ).pack(side="left", padx=(0, 12))
        ttk.Label(row, text="Signing Key:", style="Surface.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(row, textvariable=self.git_signing_key).pack(side="left", fill="x", expand=True)

        ttk.Label(
            f,
            text="Standard DCO sign-off ('Signed-off-by: Name <email>' via git commit -s) works right away using user.name & user.email above.",
            style="Muted.TLabel",
            wraplength=580,
            justify="left",
        ).pack(anchor="w", pady=(10, 0))
        return f

    def _build_repo_page(self) -> ttk.Frame:
        f = ttk.Frame(self.body)
        self.repo_name = tk.StringVar()
        self.repo_path = tk.StringVar()
        self.repo_branch = tk.StringVar(value=self.cfg.get("default_branch", "autodev/scheduled"))
        self.files_preview = tk.StringVar(value="No folder linked yet.")

        actions = ttk.Frame(f)
        actions.pack(fill="x", pady=(0, 12))
        ttk.Button(actions, text="Open Existing Folder...", style="Accent.TButton", command=self._pick_repo_folder).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="Init New Repo...", command=self._init_new_repo).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="Clone URL...", command=self._clone_repo_dialog).pack(side="left")

        ttk.Label(f, text="Local Repository Path").pack(anchor="w")
        ttk.Entry(f, textvariable=self.repo_path).pack(fill="x", pady=(2, 10))

        row = ttk.Frame(f)
        row.pack(fill="x", pady=(0, 8))
        left = ttk.Frame(row)
        left.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Label(left, text="Project Display Name").pack(anchor="w")
        ttk.Entry(left, textvariable=self.repo_name).pack(fill="x", pady=2)

        right = ttk.Frame(row)
        right.pack(side="left", fill="x", expand=True)
        ttk.Label(right, text="Target Automation Branch").pack(anchor="w")
        ttk.Entry(right, textvariable=self.repo_branch).pack(fill="x", pady=2)

        ttk.Label(f, text="Detected Project Files:", font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(10, 2))
        ttk.Label(f, textvariable=self.files_preview, style="Muted.TLabel", wraplength=580, justify="left").pack(anchor="w")
        ttk.Label(
            f,
            text="(Optional — skip this step if you want to link multiple repositories later from the Repositories view.)",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(14, 0))
        return f

    def _build_llm_page(self) -> ttk.Frame:
        f = ttk.Frame(self.body)
        self.prov_var = tk.StringVar(value=self.cfg.get("default_provider", "gemini"))
        self.model_var = tk.StringVar(
            value=self.cfg.get("default_model", agent.PROVIDERS["gemini"]["default_model"])
        )
        kfield = agent.PROVIDERS[self.prov_var.get()]["key_cfg"]
        self.key_var = tk.StringVar(value=self.cfg.get(kfield, "") if kfield else "")
        self.test_status = tk.StringVar(value="")

        ttk.Label(f, text="Default Free LLM Provider").pack(anchor="w")
        cb = ttk.Combobox(f, textvariable=self.prov_var, values=list(agent.PROVIDERS.keys()), state="readonly")
        cb.pack(fill="x", pady=(2, 10))
        cb.bind("<<ComboboxSelected>>", self._on_prov_switch)

        ttk.Label(f, text="Model ID").pack(anchor="w")
        ttk.Entry(f, textvariable=self.model_var).pack(fill="x", pady=(2, 10))

        ttk.Label(f, text="API Key (stored locally in %APPDATA%\\AutoDevLocal\\config.json; blank for Ollama)").pack(anchor="w")
        ttk.Entry(f, textvariable=self.key_var, show="*").pack(fill="x", pady=(2, 12))

        trow = ttk.Frame(f)
        trow.pack(fill="x")
        ttk.Button(trow, text="Test Connection", command=self._test_api).pack(side="left")
        ttk.Label(trow, textvariable=self.test_status, style="Muted.TLabel", wraplength=440).pack(side="left", padx=10)

        ttk.Label(
            f,
            text="Note: You can still schedule '1. In-Repo File Commit' and '2. Replace Repo File (External)' tasks 100% offline with zero API keys.",
            style="Muted.TLabel",
            wraplength=580,
        ).pack(anchor="w", pady=(16, 0))
        return f

    def _build_prefs_page(self) -> ttk.Frame:
        f = ttk.Frame(self.body)
        self.poll_var = tk.StringVar(value=str(self.cfg.get("poll_seconds", 15)))
        self.par_var = tk.StringVar(value=str(self.cfg.get("max_parallel", 4)))
        self.patch_var = tk.StringVar(value=str(self.cfg.get("patch_line_threshold", 250)))
        self.autopush_var = tk.BooleanVar(value=bool(self.cfg.get("default_auto_push", True)))
        self.signoff_var = tk.BooleanVar(value=bool(self.cfg.get("default_sign_off", True)))
        self.gpgsign_var = tk.BooleanVar(value=bool(self.cfg.get("default_gpg_sign", False)))
        self.tray_var = tk.BooleanVar(value=bool(self.cfg.get("minimize_to_tray", True)))
        self.startup_var = tk.BooleanVar(value=win_system.is_startup_enabled())

        grid = ttk.Frame(f)
        grid.pack(fill="x", pady=(0, 10))
        for r, (lbl, var) in enumerate([
            ("Network / schedule check interval (sec):", self.poll_var),
            ("Max parallel projects:", self.par_var),
            ("Use SEARCH/REPLACE above N lines:", self.patch_var),
        ]):
            ttk.Label(grid, text=lbl).grid(row=r, column=0, sticky="w", pady=4, padx=(0, 12))
            ttk.Entry(grid, textvariable=var, width=10).grid(row=r, column=1, sticky="w", pady=4)

        ttk.Checkbutton(f, text="Auto-push commits to origin by default", variable=self.autopush_var, style="Bg.TCheckbutton").pack(anchor="w", pady=2)
        ttk.Checkbutton(f, text="Sign-off commits by default (git commit -s / Signed-off-by trailer)", variable=self.signoff_var, style="Bg.TCheckbutton").pack(anchor="w", pady=2)
        ttk.Checkbutton(f, text="Cryptographically sign commits by default (git commit -S)", variable=self.gpgsign_var, style="Bg.TCheckbutton").pack(anchor="w", pady=2)
        ttk.Checkbutton(f, text="Minimize to Windows system tray on close", variable=self.tray_var, style="Bg.TCheckbutton").pack(anchor="w", pady=2)
        ttk.Checkbutton(f, text="Start AutoDev Local with Windows (minimized)", variable=self.startup_var, style="Bg.TCheckbutton").pack(anchor="w", pady=2)
        if not win_system.TRAY_AVAILABLE:
            tk.Label(
                f,
                text="Install 'pystray' and 'pillow' (pip install pystray pillow) to enable tray minimization.",
                bg=self.palette["bg"],
                fg=self.palette["log_tags"]["WARN"],
            ).pack(anchor="w", pady=(8, 0))
        return f

    def _show_step(self, idx: int) -> None:
        titles = [
            ("1. Git Setup & Identity", "Verify Git, author identity, and optional signing key"),
            ("2. Link a Repository", "Open, initialize, or clone your first project folder"),
            ("3. Connect a Free LLM API", "Add an API key or choose local Ollama"),
            ("4. Preferences & Windows Integration", "Configure scheduling, patching, signing, and system tray"),
        ]
        self.step = idx
        self.title_lbl.config(text=titles[idx][0])
        self.sub_lbl.config(text=titles[idx][1])
        self.progress["value"] = idx + 1
        for i, p in enumerate(self.pages):
            p.pack_forget() if i != idx else p.pack(fill="both", expand=True)
        self.back_btn.config(state="disabled" if idx == 0 else "normal")
        self.next_btn.config(text="Finish" if idx == 3 else "Next")

    def _preview_folder(self, folder: Path) -> None:
        self.repo_path.set(str(folder))
        if not self.repo_name.get().strip():
            self.repo_name.set(folder.name)
        items = sorted(p.name for p in folder.iterdir() if not p.name.startswith("."))[:14]
        self.files_preview.set(", ".join(items) if items else "(empty folder)")

    def _pick_repo_folder(self) -> None:
        chosen = filedialog.askdirectory(title="Select Local Git Repository", parent=self)
        if chosen:
            p = Path(chosen)
            if not (p / ".git").exists():
                if messagebox.askyesno("Not a Git Repo", "Initialize a Git repository in this folder?", parent=self):
                    agent.init_repo(p)
            self._preview_folder(p)

    def _init_new_repo(self) -> None:
        chosen = filedialog.askdirectory(title="Choose Folder to Initialize", parent=self)
        if chosen:
            p = Path(chosen)
            agent.init_repo(p)
            self._preview_folder(p)

    def _clone_repo_dialog(self) -> None:
        url = simpledialog.askstring("Clone Repository", "Enter Git remote URL:", parent=self)
        if not url:
            return
        parent_dir = filedialog.askdirectory(title="Choose Destination Parent Folder", parent=self)
        if not parent_dir:
            return
        self.files_preview.set("Cloning repository...")

        def _work():
            try:
                dest = agent.clone_repo(url.strip(), Path(parent_dir))
                self.after(0, lambda d=dest: self._preview_folder(d) if self.winfo_exists() else None)
            except Exception as exc:
                err_msg = str(exc)
                self.after(
                    0,
                    lambda m=err_msg: (
                        self.files_preview.set("Clone failed."),
                        messagebox.showerror("Clone Error", m, parent=self),
                    ) if self.winfo_exists() else None,
                )

        threading.Thread(target=_work, daemon=True).start()

    def _on_prov_switch(self, _evt=None) -> None:
        p = self.prov_var.get()
        self.model_var.set(agent.PROVIDERS[p]["default_model"])
        kfield = agent.PROVIDERS[p]["key_cfg"]
        self.key_var.set(self.cfg.get(kfield, "") if kfield else "")
        self.test_status.set("")

    def _test_api(self) -> None:
        self.test_status.set("Testing...")
        p, m, k = self.prov_var.get(), self.model_var.get(), self.key_var.get()

        def _work():
            ok, msg = agent.test_provider_key(p, m, k, self.cfg)
            self.after(0, lambda o=ok, s=msg: self.test_status.set(("✓ " if o else "✗ ") + s) if self.winfo_exists() else None)

        threading.Thread(target=_work, daemon=True).start()

    def _back(self) -> None:
        if self.step > 0:
            self._show_step(self.step - 1)

    def _next(self) -> None:
        if self.step == 0:
            try:
                agent.set_git_identity(
                    self.git_name.get(),
                    self.git_email.get(),
                    signing_key=self.git_signing_key.get() or None,
                    gpg_format=self.git_gpg_fmt.get() if self.git_signing_key.get().strip() else None,
                )
            except Exception as exc:
                messagebox.showwarning("Git Config", f"Could not save git config: {exc}", parent=self)
        elif self.step == 2:
            p = self.prov_var.get()
            kfield = agent.PROVIDERS[p]["key_cfg"]
            if kfield:
                self.cfg[kfield] = self.key_var.get().strip()
            self.cfg["default_provider"] = p
            self.cfg["default_model"] = self.model_var.get().strip()
        elif self.step == 3:
            self._finish()
            return
        self._show_step(self.step + 1)

    def _finish(self) -> None:
        try:
            self.cfg.update({
                "setup_complete": True,
                "default_branch": self.repo_branch.get().strip() or "autodev/scheduled",
                "default_auto_push": self.autopush_var.get(),
                "default_sign_off": self.signoff_var.get(),
                "default_gpg_sign": self.gpgsign_var.get(),
                "poll_seconds": max(5, int(self.poll_var.get())),
                "max_parallel": max(1, int(self.par_var.get())),
                "patch_line_threshold": max(50, int(self.patch_var.get())),
                "minimize_to_tray": self.tray_var.get(),
                "start_with_windows": self.startup_var.get(),
            })
        except ValueError:
            messagebox.showwarning("Invalid Number", "Interval, parallel count, and line threshold must be integers.", parent=self)
            return

        db.save_config(self.cfg)
        win_system.set_startup(self.startup_var.get(), SCRIPT_ENTRY)

        rpath = self.repo_path.get().strip()
        if rpath and Path(rpath).exists():
            db.upsert_project({
                "name": self.repo_name.get().strip() or Path(rpath).name,
                "repo_path": rpath,
                "branch": self.repo_branch.get().strip() or "autodev/scheduled",
                "provider": self.cfg["default_provider"],
                "model": self.cfg["default_model"],
                "auto_push": self.cfg["default_auto_push"],
                "verify_cmd": "",
                "default_sign_off": self.cfg["default_sign_off"],
                "default_gpg_sign": self.cfg["default_gpg_sign"],
            })
        db.add_log("INFO", "Initial setup completed")
        if self.on_complete:
            self.on_complete()
        self.destroy()
