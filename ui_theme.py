import ctypes
import os
import tkinter as tk
from tkinter import ttk

PALETTES = {
    "dark": {
        "bg": "#0d1117",
        "surface": "#161b22",
        "surface_alt": "#1c2128",
        "elevated": "#21262d",
        "border": "#30363d",
        "text": "#e6edf3",
        "text_muted": "#8b949e",
        "accent": "#2f81f7",
        "accent_hover": "#388bfd",
        "accent_fg": "#ffffff",
        "accent_soft": "#1f2d45",
        "danger": "#da3633",
        "danger_hover": "#f85149",
        "success": "#238636",
        "warn": "#9e6a03",
        "topbar_bg": "#0b0f14",
        "sidebar_bg": "#11161d",
        "sidebar_hover": "#1b222c",
        "sidebar_active_bg": "#1c2a3f",
        "sidebar_active_fg": "#79c0ff",
        "input_bg": "#0d1117",
        "input_fg": "#e6edf3",
        "select_bg": "#264f78",
        "select_fg": "#ffffff",
        "row_alt": "#131820",
        "diff_add_bg": "#12261e",
        "diff_add_fg": "#56d364",
        "diff_del_bg": "#2d1417",
        "diff_del_fg": "#ff7b72",
        "diff_hunk_bg": "#152538",
        "diff_hunk_fg": "#79c0ff",
        "diff_file_fg": "#d2a8ff",
        "diff_meta_fg": "#58a6ff",
        "diff_empty_bg": "#161b22",
        "diff_empty_fg": "#484f58",
        "match_bg": "#5c4813",
        "match_fg": "#f0f6fc",
        "match_active_bg": "#d29922",
        "match_active_fg": "#0d1117",
        "status_tags": {
            "pending_network": ("#2b2310", "#e3b341"),
            "push_pending": ("#102630", "#56d4dd"),
            "running": ("#12233b", "#79c0ff"),
            "queued": ("#21262d", "#adbac7"),
            "failed": ("#301518", "#ff7b72"),
            "done": ("#12261e", "#56d364"),
            "committed": ("#12261e", "#56d364"),
            "reverted": ("#1c2128", "#8b949e"),
            "revert_commit": ("#231b35", "#d2a8ff"),
        },
        "log_tags": {
            "OK": "#56d364",
            "INFO": "#8b949e",
            "WARN": "#e3b341",
            "ERROR": "#ff7b72",
        },
    },
    "light": {
        "bg": "#f6f8fa",
        "surface": "#ffffff",
        "surface_alt": "#f3f4f6",
        "elevated": "#ffffff",
        "border": "#d0d7de",
        "text": "#1f2328",
        "text_muted": "#656d76",
        "accent": "#0969da",
        "accent_hover": "#0550ae",
        "accent_fg": "#ffffff",
        "accent_soft": "#ddf4ff",
        "danger": "#cf222e",
        "danger_hover": "#a40e26",
        "success": "#1a7f37",
        "warn": "#9a6700",
        "topbar_bg": "#161b22",
        "sidebar_bg": "#ffffff",
        "sidebar_hover": "#f3f4f6",
        "sidebar_active_bg": "#ddf4ff",
        "sidebar_active_fg": "#0969da",
        "input_bg": "#ffffff",
        "input_fg": "#1f2328",
        "select_bg": "#0969da",
        "select_fg": "#ffffff",
        "row_alt": "#f8fafc",
        "diff_add_bg": "#e6ffec",
        "diff_add_fg": "#116329",
        "diff_del_bg": "#ffebe9",
        "diff_del_fg": "#82071e",
        "diff_hunk_bg": "#ddf4ff",
        "diff_hunk_fg": "#0550ae",
        "diff_file_fg": "#6f42c1",
        "diff_meta_fg": "#0969da",
        "diff_empty_bg": "#f3f4f6",
        "diff_empty_fg": "#9ca3af",
        "match_bg": "#fff3cd",
        "match_fg": "#1f2328",
        "match_active_bg": "#ffb703",
        "match_active_fg": "#000000",
        "status_tags": {
            "pending_network": ("#fff8c5", "#6f4e00"),
            "push_pending": ("#ddf4ff", "#0550ae"),
            "running": ("#cfe2ff", "#084298"),
            "queued": ("#eaeef2", "#424a53"),
            "failed": ("#ffebe9", "#a40e26"),
            "done": ("#dafbe1", "#116329"),
            "committed": ("#dafbe1", "#116329"),
            "reverted": ("#f1f5f9", "#64748b"),
            "revert_commit": ("#fbefff", "#6639ba"),
        },
        "log_tags": {
            "OK": "#116329",
            "INFO": "#57606a",
            "WARN": "#9a6700",
            "ERROR": "#cf222e",
        },
    },
}

_CURRENT_THEME = "dark"


def enable_windows_dpi_awareness() -> None:
    """Make Tkinter fonts crisp on Windows high-DPI displays (125% / 150% scaling)."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_theme_name() -> str:
    return _CURRENT_THEME


def get_palette(name: str | None = None) -> dict:
    key = (name or _CURRENT_THEME).lower()
    return PALETTES["light"] if key == "light" else PALETTES["dark"]


def apply_theme(root: tk.Misc, theme_name: str = "dark") -> dict:
    global _CURRENT_THEME
    _CURRENT_THEME = "light" if str(theme_name).lower() == "light" else "dark"
    p = PALETTES[_CURRENT_THEME]

    style = ttk.Style(root)
    style.theme_use("clam")

    root.configure(bg=p["bg"])
    root.option_add("*Font", "{Segoe UI} 9")
    root.option_add("*Menu.background", p["surface"])
    root.option_add("*Menu.foreground", p["text"])
    root.option_add("*Menu.activeBackground", p["accent"])
    root.option_add("*Menu.activeForeground", p["accent_fg"])
    root.option_add("*TCombobox*Listbox.background", p["surface"])
    root.option_add("*TCombobox*Listbox.foreground", p["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["accent_fg"])

    style.configure(".", background=p["bg"], foreground=p["text"], bordercolor=p["border"], focuscolor=p["accent"])
    style.configure("TFrame", background=p["bg"])
    style.configure("Surface.TFrame", background=p["surface"])
    style.configure("Card.TFrame", background=p["surface"], relief="solid", borderwidth=1)
    style.configure("TLabel", background=p["bg"], foreground=p["text"])
    style.configure("Muted.TLabel", background=p["bg"], foreground=p["text_muted"])
    style.configure("Surface.TLabel", background=p["surface"], foreground=p["text"])
    style.configure("SurfaceMuted.TLabel", background=p["surface"], foreground=p["text_muted"])
    style.configure("Title.TLabel", background=p["bg"], foreground=p["text"], font=("Segoe UI", 13, "bold"))

    style.configure(
        "TLabelframe",
        background=p["surface"],
        bordercolor=p["border"],
        lightcolor=p["border"],
        darkcolor=p["border"],
        relief="solid",
        borderwidth=1,
    )
    style.configure("TLabelframe.Label", background=p["surface"], foreground=p["text"], font=("Segoe UI", 9, "bold"))

    # Buttons
    style.configure(
        "TButton",
        background=p["elevated"],
        foreground=p["text"],
        bordercolor=p["border"],
        lightcolor=p["border"],
        darkcolor=p["border"],
        padding=(10, 5),
        relief="solid",
        borderwidth=1,
    )
    style.map(
        "TButton",
        background=[("disabled", p["surface_alt"]), ("pressed", p["border"]), ("active", p["sidebar_hover"])],
        foreground=[("disabled", p["text_muted"])],
    )

    style.configure(
        "Accent.TButton",
        background=p["accent"],
        foreground=p["accent_fg"],
        bordercolor=p["accent"],
        lightcolor=p["accent"],
        darkcolor=p["accent"],
        padding=(12, 5),
        font=("Segoe UI", 9, "bold"),
        relief="flat",
        borderwidth=0,
    )
    style.map(
        "Accent.TButton",
        background=[("disabled", p["border"]), ("pressed", p["accent_hover"]), ("active", p["accent_hover"])],
        foreground=[("disabled", p["text_muted"])],
    )

    style.configure(
        "Danger.TButton",
        background=p["elevated"],
        foreground=p["danger_hover"] if _CURRENT_THEME == "dark" else p["danger"],
        bordercolor=p["border"],
        padding=(10, 5),
        relief="solid",
        borderwidth=1,
    )
    style.map(
        "Danger.TButton",
        background=[("active", p["danger"]), ("pressed", p["danger_hover"])],
        foreground=[("active", "#ffffff"), ("pressed", "#ffffff")],
    )

    # Inputs
    for cls in ("TEntry", "TSpinbox", "TCombobox"):
        style.configure(
            cls,
            fieldbackground=p["input_bg"],
            background=p["elevated"],
            foreground=p["input_fg"],
            insertcolor=p["text"],
            bordercolor=p["border"],
            arrowcolor=p["text_muted"],
            padding=4,
        )
        style.map(
            cls,
            fieldbackground=[("readonly", p["input_bg"]), ("disabled", p["surface_alt"])],
            foreground=[("disabled", p["text_muted"])],
            bordercolor=[("focus", p["accent"])],
        )

    style.configure("TCheckbutton", background=p["surface"], foreground=p["text"])
    style.map("TCheckbutton", background=[("active", p["surface"])], foreground=[("disabled", p["text_muted"])])
    style.configure("Bg.TCheckbutton", background=p["bg"], foreground=p["text"])
    style.map("Bg.TCheckbutton", background=[("active", p["bg"])])
    style.configure("TRadiobutton", background=p["surface"], foreground=p["text"])
    style.map("TRadiobutton", background=[("active", p["surface"])])
    style.configure("Bg.TRadiobutton", background=p["bg"], foreground=p["text"])
    style.map("Bg.TRadiobutton", background=[("active", p["bg"])])

    # Treeview
    style.configure(
        "Treeview",
        background=p["surface"],
        fieldbackground=p["surface"],
        foreground=p["text"],
        bordercolor=p["border"],
        rowheight=28,
        font=("Segoe UI", 9),
    )
    style.configure(
        "Treeview.Heading",
        background=p["surface_alt"],
        foreground=p["text_muted"],
        bordercolor=p["border"],
        relief="flat",
        padding=(8, 6),
        font=("Segoe UI", 9, "bold"),
    )
    style.map(
        "Treeview.Heading",
        background=[("active", p["elevated"])],
        foreground=[("active", p["text"])],
    )
    style.map(
        "Treeview",
        background=[("selected", p["select_bg"])],
        foreground=[("selected", p["select_fg"])],
    )

    # Notebook, PanedWindow, Progressbar, Scrollbar
    style.configure("TNotebook", background=p["bg"], bordercolor=p["border"], tabmargins=(2, 4, 2, 0))
    style.configure("TNotebook.Tab", background=p["surface_alt"], foreground=p["text_muted"], padding=(12, 6), bordercolor=p["border"])
    style.map("TNotebook.Tab", background=[("selected", p["surface"])], foreground=[("selected", p["text"])])
    style.configure("TPanedwindow", background=p["bg"])
    style.configure("Sash", sashthickness=6, gripcount=0)
    style.configure("TSeparator", background=p["border"])
    style.configure("Horizontal.TProgressbar", background=p["accent"], troughcolor=p["surface_alt"], bordercolor=p["border"])
    style.configure(
        "TScrollbar",
        background=p["elevated"],
        troughcolor=p["surface"],
        bordercolor=p["surface"],
        arrowcolor=p["text_muted"],
        relief="flat",
    )
    style.map("TScrollbar", background=[("active", p["border"])])
    return p


def style_toplevel(win: tk.Toplevel) -> dict:
    p = get_palette()
    win.configure(bg=p["bg"])
    return p


def style_text_widget(txt: tk.Text, mono: bool = False, size: int = 9) -> dict:
    p = get_palette()
    font = ("Consolas", size) if mono else ("Segoe UI", size)
    txt.configure(
        bg=p["input_bg"],
        fg=p["input_fg"],
        insertbackground=p["text"],
        selectbackground=p["select_bg"],
        selectforeground=p["select_fg"],
        relief="solid",
        bd=1,
        highlightthickness=1,
        highlightbackground=p["border"],
        highlightcolor=p["accent"],
        font=font,
    )
    return p


def style_listbox(lb: tk.Listbox) -> dict:
    p = get_palette()
    lb.configure(
        bg=p["input_bg"],
        fg=p["input_fg"],
        selectbackground=p["select_bg"],
        selectforeground=p["select_fg"],
        relief="solid",
        bd=1,
        highlightthickness=1,
        highlightbackground=p["border"],
        highlightcolor=p["accent"],
    )
    return p


def configure_status_tags(tree: ttk.Treeview) -> None:
    p = get_palette()
    for tag, (bg, fg) in p["status_tags"].items():
        tree.tag_configure(tag, background=bg, foreground=fg)


def configure_diff_tags(txt: tk.Text, size: int = 10) -> None:
    p = get_palette()
    txt.tag_configure("add", background=p["diff_add_bg"], foreground=p["diff_add_fg"])
    txt.tag_configure("del", background=p["diff_del_bg"], foreground=p["diff_del_fg"])
    txt.tag_configure("hunk", background=p["diff_hunk_bg"], foreground=p["diff_hunk_fg"], font=("Consolas", size, "bold"))
    txt.tag_configure("file", foreground=p["diff_file_fg"], font=("Consolas", size, "bold"))
    txt.tag_configure("meta", foreground=p["diff_meta_fg"], font=("Consolas", size, "bold"))
    txt.tag_configure("empty", background=p["diff_empty_bg"], foreground=p["diff_empty_fg"])
    txt.tag_configure("match", background=p["match_bg"], foreground=p["match_fg"])
    txt.tag_configure("match_active", background=p["match_active_bg"], foreground=p["match_active_fg"])


def center_window(win: tk.Toplevel, parent: tk.Misc | None = None) -> None:
    win.update_idletasks()
    w = win.winfo_width() or win.winfo_reqwidth()
    h = win.winfo_height() or win.winfo_reqheight()
    if parent is not None and parent.winfo_exists():
        px = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
    else:
        px = (win.winfo_screenwidth() - w) // 2
        py = (win.winfo_screenheight() - h) // 2
    win.geometry(f"+{max(20, px)}+{max(20, py)}")


def attach_tree_sorting(tree: ttk.Treeview) -> None:
    """Enable clickable column header sorting (ascending/descending toggle) on any Treeview."""
    sort_state: dict[str, bool] = {}

    def _sort(col: str) -> None:
        reverse = sort_state.get(col, False)
        rows = [(tree.set(iid, col).lower(), iid) for iid in tree.get_children("")]
        rows.sort(key=lambda item: item[0], reverse=reverse)
        for idx, (_val, iid) in enumerate(rows):
            tree.move(iid, "", idx)
        sort_state[col] = not reverse

    for col in tree["columns"]:
        tree.heading(col, command=lambda c=col: _sort(c))
