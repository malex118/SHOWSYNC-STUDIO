"""Tema hitam & gold untuk PJ SHOWSYNC STUDIO."""
import tkinter as tk
from tkinter import ttk

C = {   # Hitam & Gold
    "bg": "#070707", "panel": "#0f0e0c", "panel2": "#16140f", "panel3": "#1f1c14",
    "line": "#3a3220", "text": "#f3ead6", "muted": "#a89c80", "dim": "#6b6350",
    "accent": "#d4af37", "accent_d": "#8f7424", "gold_l": "#f0d77a",
    "ok": "#3ecf8e",            # status OK/siap/playing tetap hijau agar tidak tertukar dengan gold
    "amber": "#ff9a3c",         # peringatan (oranye, beda dari gold)
    "red": "#f0545f", "red_d": "#a83a43", "blue": "#6aa7d8", "violet": "#b59be0",
    "select": "#3a2f12", "ruler": "#0b0a08", "lane_a": "#0e0d0a", "lane_b": "#0a0908",
}

TRACK_COLORS = {
    "AUDIO": "#7a6a3a", "LIGHTING TC": "#9a741c", "RESOLUME CLIP": "#2f8a6a",
    "RESOLUME EFFECT": "#a8485a", "MIDI CONTROL": "#6d5aa8",
}

FONT = ("Segoe UI", 10)
FONT_B = ("Segoe UI", 10, "bold")
FONT_S = ("Segoe UI", 8)
MONO = ("Consolas", 10)
MONO_XL = ("Consolas", 38, "bold")


def apply_theme(root):
    root.configure(bg=C["bg"])
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    root.option_add("*TCombobox*Listbox.background", C["panel3"])
    root.option_add("*TCombobox*Listbox.foreground", C["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", C["accent_d"])
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*Menu.background", C["panel2"])
    root.option_add("*Menu.foreground", C["text"])
    root.option_add("*Menu.activeBackground", C["accent_d"])
    root.option_add("*Menu.activeForeground", "#ffffff")
    root.option_add("*Menu.relief", "flat")

    st.configure(".", background=C["bg"], foreground=C["text"], font=FONT, bordercolor=C["line"],
                 lightcolor=C["line"], darkcolor=C["line"], troughcolor=C["panel"], focuscolor=C["panel"])
    st.configure("TFrame", background=C["bg"])
    st.configure("Panel.TFrame", background=C["panel"])
    st.configure("Panel2.TFrame", background=C["panel2"])
    st.configure("TLabel", background=C["bg"], foreground=C["text"])
    st.configure("Panel.TLabel", background=C["panel"])
    st.configure("Muted.TLabel", background=C["bg"], foreground=C["muted"])
    st.configure("PanelMuted.TLabel", background=C["panel"], foreground=C["muted"])
    st.configure("Head.TLabel", background=C["panel"], foreground=C["text"], font=("Segoe UI", 11, "bold"))
    st.configure("H1.TLabel", background=C["bg"], foreground=C["text"], font=("Segoe UI", 13, "bold"))

    st.configure("TLabelframe", background=C["panel"], bordercolor=C["line"], relief="solid")
    st.configure("TLabelframe.Label", background=C["panel"], foreground=C["accent"], font=("Segoe UI", 10, "bold"))

    st.configure("TButton", background=C["panel3"], foreground=C["text"], padding=(12, 6), relief="flat",
                 borderwidth=0)
    st.map("TButton", background=[("active", C["select"]), ("disabled", C["panel2"])],
           foreground=[("disabled", C["dim"])])
    for name, bg, hov, fg in [("Accent", C["accent"], C["gold_l"], "#0a0a0a"), ("Danger", C["red_d"], C["red"], "#ffffff"),
                              ("Warn", "#a85a1a", C["amber"], "#ffffff")]:
        st.configure(f"{name}.TButton", background=bg, foreground=fg, font=FONT_B)
        st.map(f"{name}.TButton", background=[("active", hov), ("disabled", C["panel2"])],
               foreground=[("disabled", C["dim"])])
    st.configure("Transport.TButton", font=("Segoe UI", 11, "bold"), padding=(18, 10))
    st.configure("Tool.TButton", padding=(8, 4), font=FONT_S)

    st.configure("TEntry", fieldbackground=C["panel3"], foreground=C["text"], insertcolor=C["text"],
                 bordercolor=C["line"], padding=4)
    st.configure("TSpinbox", fieldbackground=C["panel3"], foreground=C["text"], arrowcolor=C["text"],
                 insertcolor=C["text"], bordercolor=C["line"], padding=3)
    st.configure("TCombobox", fieldbackground=C["panel3"], background=C["panel3"], foreground=C["text"],
                 arrowcolor=C["text"], bordercolor=C["line"], padding=4)
    st.map("TCombobox", fieldbackground=[("readonly", C["panel3"])], foreground=[("readonly", C["text"])])
    st.configure("TCheckbutton", background=C["panel"], foreground=C["text"])
    st.map("TCheckbutton", background=[("active", C["panel"])])
    st.configure("Bg.TCheckbutton", background=C["bg"])
    st.configure("TScale", background=C["panel"], troughcolor=C["panel3"])
    st.configure("Horizontal.TScrollbar", background=C["panel3"], troughcolor=C["panel"], arrowcolor=C["muted"])
    st.configure("Vertical.TScrollbar", background=C["panel3"], troughcolor=C["panel"], arrowcolor=C["muted"])

    st.configure("TNotebook", background=C["bg"], borderwidth=0, tabmargins=(0, 4, 0, 0))
    st.configure("TNotebook.Tab", background=C["panel"], foreground=C["muted"], padding=(18, 8),
                 font=("Segoe UI", 9, "bold"), borderwidth=0)
    st.map("TNotebook.Tab", background=[("selected", C["panel3"])], foreground=[("selected", C["accent"])])

    st.configure("Treeview", background=C["panel"], fieldbackground=C["panel"], foreground=C["text"],
                 rowheight=28, borderwidth=0)
    st.map("Treeview", background=[("selected", C["select"])], foreground=[("selected", "#ffffff")])
    st.configure("Treeview.Heading", background=C["panel3"], foreground=C["muted"], relief="flat",
                 font=("Segoe UI", 9, "bold"), padding=6)
    st.map("Treeview.Heading", background=[("active", C["select"])])
    for base in ("TEntry", "TSpinbox"):
        st.configure(f"Invalid.{base}", fieldbackground="#3a1d22", foreground=C["text"], bordercolor=C["red"],
                     insertcolor=C["text"], arrowcolor=C["text"])
    st.configure("Horizontal.TProgressbar", background=C["accent"], troughcolor=C["panel3"], thickness=8)
    return st


def led(canvas, x, y, color, r=5):
    return canvas.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="")


class Tooltip:
    """Tooltip ringan; `text` boleh string atau fungsi yang mengembalikan string."""

    def __init__(self, widget, text, delay=450):
        self.w, self.text, self.delay, self.tw, self._id = widget, text, delay, None, None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _enter(self, _e=None):
        self._hide()
        self._id = self.w.after(self.delay, self._show)

    def _show(self):
        t = self.text() if callable(self.text) else self.text
        if not t:
            return
        self.tw = tk.Toplevel(self.w)
        self.tw.wm_overrideredirect(True)
        self.tw.geometry(f"+{self.w.winfo_rootx() + 12}+{self.w.winfo_rooty() + self.w.winfo_height() + 6}")
        tk.Label(self.tw, text=t, justify="left", bg=C["panel3"], fg=C["text"], font=FONT_S, padx=9, pady=5,
                 relief="solid", bd=1).pack()

    def _hide(self, _e=None):
        if self._id:
            try:
                self.w.after_cancel(self._id)
            except Exception:
                pass
            self._id = None
        if self.tw:
            try:
                self.tw.destroy()
            except Exception:
                pass
            self.tw = None


def tip(widget, text):
    Tooltip(widget, text)
    return widget
