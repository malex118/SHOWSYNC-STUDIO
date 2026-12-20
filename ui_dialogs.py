"""Dialog-dialog PJ SHOWSYNC STUDIO."""
import tkinter as tk
from dataclasses import replace
from tkinter import ttk, messagebox

from showcore import (TRACKS, KINDS, TARGETS, tc_to_frames, seconds_to_tc, VERSION, APP_NAME)
from ui_theme import C, FONT_B, MONO


def _modal(parent, title, w, h):
    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=C["panel"])
    win.transient(parent)
    win.resizable(False, False)
    x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
    y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 3)
    win.geometry(f"{w}x{h}+{x}+{y}")
    win.grab_set()
    return win


class CueDialog:
    """Editor cue dengan field kontekstual (hanya parameter yang relevan tampil)."""

    def __init__(self, parent, project, event, is_new, on_save, on_test):
        self.project, self.ev, self.on_save, self.on_test = project, event, on_save, on_test
        self.win = _modal(parent, "Cue Baru" if is_new else "Edit Cue", 520, 640)
        w = self.win
        self.v = {
            "label": tk.StringVar(value=event.label), "track": tk.StringVar(value=event.track),
            "kind": tk.StringVar(value=event.kind), "target": tk.StringVar(value=event.target),
            "mode": tk.StringVar(value=event.mode), "beat": tk.StringVar(value=f"{event.beat:g}"),
            "tc": tk.StringVar(value=event.tc), "channel": tk.StringVar(value=str(event.channel)),
            "note": tk.StringVar(value=str(event.note)), "velocity": tk.StringVar(value=str(event.velocity)),
            "gate_ms": tk.StringVar(value=str(event.gate_ms)), "cc": tk.StringVar(value=str(event.cc)),
            "value": tk.StringVar(value=str(event.value)), "layer": tk.StringVar(value=str(event.layer)),
            "clip": tk.StringVar(value=str(event.clip)), "enabled": tk.BooleanVar(value=event.enabled),
        }
        body = ttk.Frame(w, style="Panel.TFrame", padding=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        self.rows = {}
        r = 0

        def row(key, text, widget_factory):
            nonlocal r
            lab = ttk.Label(body, text=text, style="PanelMuted.TLabel")
            wd = widget_factory()
            lab.grid(row=r, column=0, sticky="w", pady=5, padx=(0, 14))
            wd.grid(row=r, column=1, sticky="ew", pady=5)
            self.rows[key] = (lab, wd)
            r += 1

        row("label", "Nama cue", lambda: ttk.Entry(body, textvariable=self.v["label"]))
        row("track", "Track", lambda: ttk.Combobox(body, textvariable=self.v["track"], values=TRACKS, state="readonly"))
        row("kind", "Tipe", lambda: ttk.Combobox(body, textvariable=self.v["kind"], values=KINDS, state="readonly"))
        row("target", "Target", lambda: ttk.Combobox(body, textvariable=self.v["target"], values=TARGETS, state="readonly"))
        ttk.Separator(body).grid(row=r, column=0, columnspan=2, sticky="ew", pady=8)
        r += 1
        row("mode", "Mode posisi", lambda: ttk.Combobox(body, textvariable=self.v["mode"], values=["beat", "timecode"], state="readonly"))
        row("beat", "Posisi beat (1 = awal)", lambda: ttk.Entry(body, textvariable=self.v["beat"]))
        row("tc", "Timecode HH:MM:SS:FF", lambda: ttk.Entry(body, textvariable=self.v["tc"]))
        self.preview = ttk.Label(body, text="", style="Panel.TLabel", foreground=C["accent"], font=MONO)
        self.preview.grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Separator(body).grid(row=r, column=0, columnspan=2, sticky="ew", pady=8)
        r += 1
        spin = lambda key, lo, hi: (lambda: ttk.Spinbox(body, textvariable=self.v[key], from_=lo, to=hi, width=8))
        row("channel", "MIDI channel (1-16)", spin("channel", 1, 16))
        row("note", "Note / Program (0-127)", spin("note", 0, 127))
        row("velocity", "Velocity (0-127)", spin("velocity", 0, 127))
        row("gate_ms", "Gate (ms)", spin("gate_ms", 1, 60000))
        row("cc", "CC number (0-127)", spin("cc", 0, 127))
        row("value", "CC value (0-127)", spin("value", 0, 127))
        row("layer", "Resolume layer", spin("layer", 1, 999))
        row("clip", "Resolume clip", spin("clip", 1, 999))
        row("enabled", "Aktif", lambda: ttk.Checkbutton(body, variable=self.v["enabled"], text="Kirim cue ini saat show berjalan"))
        row("notes", "Catatan", lambda: ttk.Entry(body))
        self.rows["notes"][1].insert(0, event.notes)

        bar = ttk.Frame(w, style="Panel2.TFrame", padding=(16, 10))
        bar.pack(fill="x", side="bottom")
        ttk.Button(bar, text="Batal", command=self.win.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text="Simpan", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(bar, text="Test kirim", command=self.test).pack(side="left")

        for k in ("kind", "mode", "beat", "tc"):
            self.v[k].trace_add("write", lambda *a: self.refresh())
        self.refresh()
        w.bind("<Return>", lambda e: self.save())
        w.bind("<Escape>", lambda e: self.win.destroy())

    def refresh(self):
        kind, mode = self.v["kind"].get(), self.v["mode"].get()
        show = {"label", "track", "kind", "target", "mode", "enabled", "notes"}
        show.add("beat" if mode == "beat" else "tc")
        show |= {"MIDI Note": {"channel", "note", "velocity", "gate_ms"},
                 "MIDI CC": {"channel", "cc", "value"},
                 "Program Change": {"channel", "note"},
                 "Resolume REST Clip": {"layer", "clip"}}.get(kind, set())
        for k, (lab, wd) in self.rows.items():
            (lab.grid if k in show else lab.grid_remove)()
            (wd.grid if k in show else wd.grid_remove)()
        self.rows["note"][0].config(text="Program (0-127)" if kind == "Program Change" else "Note (0-127)")
        try:
            t = self._time()
            self.preview.config(text=f"= {seconds_to_tc(t, self.project.fps)}   ({t:.3f} s)")
        except Exception:
            self.preview.config(text="posisi tidak valid", foreground=C["red"])
            return
        self.preview.config(foreground=C["accent"])

    def _time(self):
        tmp = replace(self.ev, mode=self.v["mode"].get(), tc=self.v["tc"].get(), beat=float(self.v["beat"].get()))
        if tmp.mode == "timecode":
            tc_to_frames(tmp.tc, self.project.fps)
        if tmp.beat < 1:
            raise ValueError("Beat minimal 1")
        return self.project.event_seconds(tmp)

    def collect(self):
        v = self.v
        ci = lambda k, lo, hi: max(lo, min(hi, int(float(v[k].get()))))
        self._time()   # validasi posisi
        return replace(
            self.ev, label=v["label"].get().strip() or "Untitled", track=v["track"].get(), kind=v["kind"].get(),
            target=v["target"].get(), mode=v["mode"].get(), beat=float(v["beat"].get()), tc=v["tc"].get(),
            channel=ci("channel", 1, 16), note=ci("note", 0, 127), velocity=ci("velocity", 0, 127),
            gate_ms=ci("gate_ms", 1, 60000), cc=ci("cc", 0, 127), value=ci("value", 0, 127),
            layer=ci("layer", 1, 999), clip=ci("clip", 1, 999), enabled=bool(v["enabled"].get()),
            notes=self.rows["notes"][1].get())

    def save(self):
        try:
            ev = self.collect()
        except Exception as ex:
            messagebox.showerror("Nilai tidak valid", str(ex), parent=self.win)
            return
        self.win.destroy()
        self.on_save(ev)

    def test(self):
        try:
            self.on_test(self.collect())
        except Exception as ex:
            messagebox.showerror("Nilai tidak valid", str(ex), parent=self.win)


class TempoMapDialog:
    def __init__(self, parent, points, on_save):
        self.pts = [dict(p) for p in points] or [{"beat": 1, "bpm": 128.0}]
        self.on_save = on_save
        self.win = _modal(parent, "Tempo Map", 440, 440)
        body = ttk.Frame(self.win, style="Panel.TFrame", padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Perubahan tempo (beat mulai dari 1)", style="Head.TLabel").pack(anchor="w")
        self.tree = ttk.Treeview(body, columns=("beat", "bpm"), show="headings", height=8, selectmode="browse")
        self.tree.heading("beat", text="BEAT")
        self.tree.heading("bpm", text="BPM")
        self.tree.column("beat", width=120, anchor="center")
        self.tree.column("bpm", width=120, anchor="center")
        self.tree.pack(fill="x", pady=10)
        form = ttk.Frame(body, style="Panel.TFrame")
        form.pack(fill="x")
        self.beat, self.bpm = tk.StringVar(), tk.StringVar()
        ttk.Label(form, text="Beat", style="PanelMuted.TLabel").pack(side="left")
        ttk.Entry(form, textvariable=self.beat, width=8).pack(side="left", padx=6)
        ttk.Label(form, text="BPM", style="PanelMuted.TLabel").pack(side="left")
        ttk.Entry(form, textvariable=self.bpm, width=8).pack(side="left", padx=6)
        ttk.Button(form, text="Tambah / Ubah", command=self.upsert).pack(side="left", padx=6)
        ttk.Button(form, text="Hapus", command=self.remove).pack(side="left")
        self.tree.bind("<<TreeviewSelect>>", self.pick)
        bar = ttk.Frame(self.win, style="Panel2.TFrame", padding=(14, 10))
        bar.pack(fill="x", side="bottom")
        ttk.Button(bar, text="Batal", command=self.win.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text="Terapkan", style="Accent.TButton", command=self.apply).pack(side="right")
        self.fill()

    def fill(self):
        self.pts.sort(key=lambda p: p["beat"])
        for i in self.tree.get_children():
            self.tree.delete(i)
        for i, p in enumerate(self.pts):
            self.tree.insert("", "end", iid=str(i), values=(f"{p['beat']:g}", f"{p['bpm']:g}"))

    def pick(self, _e=None):
        s = self.tree.selection()
        if s:
            p = self.pts[int(s[0])]
            self.beat.set(f"{p['beat']:g}")
            self.bpm.set(f"{p['bpm']:g}")

    def upsert(self):
        try:
            b, t = float(self.beat.get()), float(self.bpm.get())
            if b < 1 or not (20 <= t <= 400):
                raise ValueError
        except ValueError:
            messagebox.showerror("Tempo Map", "Beat >= 1 dan BPM 20-400.", parent=self.win)
            return
        for p in self.pts:
            if abs(p["beat"] - b) < 1e-9:
                p["bpm"] = t
                break
        else:
            self.pts.append({"beat": b, "bpm": t})
        self.fill()

    def remove(self):
        s = self.tree.selection()
        if s and self.pts[int(s[0])]["beat"] != 1:
            del self.pts[int(s[0])]
            self.fill()

    def apply(self):
        if not any(p["beat"] == 1 for p in self.pts):
            self.pts.insert(0, {"beat": 1, "bpm": self.pts[0]["bpm"]})
        self.win.destroy()
        self.on_save(self.pts)


def show_report(parent, title, items, footer=""):
    """items: [(level, message)] level = OK | INFO | WARN | ERROR."""
    win = _modal(parent, title, 680, 460)
    body = ttk.Frame(win, style="Panel.TFrame", padding=14)
    body.pack(fill="both", expand=True)
    tree = ttk.Treeview(body, columns=("lvl", "msg"), show="headings", selectmode="none")
    tree.heading("lvl", text="STATUS")
    tree.heading("msg", text="PEMERIKSAAN")
    tree.column("lvl", width=80, anchor="center", stretch=False)
    tree.column("msg", width=560, anchor="w")
    for tag, col in (("OK", C["accent"]), ("INFO", C["blue"]), ("WARN", C["amber"]), ("ERROR", C["red"])):
        tree.tag_configure(tag, foreground=col)
    for lvl, msg in items:
        tree.insert("", "end", values=(lvl, msg), tags=(lvl,))
    tree.pack(fill="both", expand=True)
    errs = sum(1 for l, _ in items if l == "ERROR")
    warns = sum(1 for l, _ in items if l == "WARN")
    summary = "SIAP" if not errs and not warns else f"{errs} error, {warns} peringatan"
    ttk.Label(body, text=f"Hasil: {summary}   {footer}", style="Head.TLabel").pack(anchor="w", pady=(10, 0))
    bar = ttk.Frame(win, style="Panel2.TFrame", padding=(14, 10))
    bar.pack(fill="x", side="bottom")
    ttk.Button(bar, text="Tutup", command=win.destroy).pack(side="right")


def show_help(parent):
    win = _modal(parent, "Pintasan Keyboard", 520, 470)
    body = ttk.Frame(win, style="Panel.TFrame", padding=16)
    body.pack(fill="both", expand=True)
    rows = [("Spasi", "Play / Pause"), ("Esc", "Stop"), ("Home", "Kembali ke 00:00:00:00"),
            ("Ctrl+N / O / S", "Baru / Buka / Simpan"), ("Ctrl+Shift+S", "Simpan sebagai"),
            ("Ctrl+Z / Ctrl+Y", "Undo / Redo"), ("Ctrl+D", "Duplikat cue terpilih"),
            ("Delete", "Hapus cue terpilih"), ("E", "Aktif / nonaktif cue terpilih"),
            ("A", "Tambah cue di posisi playhead"), ("M", "Tambah marker di playhead"),
            ("[  /  ]", "Marker sebelumnya / berikutnya"), ("← / →", "Geser cue 1 frame (Shift = 1 beat)"),
            ("Ctrl + roda mouse", "Zoom timeline"), ("Roda mouse", "Geser timeline"),
            ("Klik ruler", "Pindah playhead (bisa di-drag, juga saat play)"),
            ("Klik kanan", "Menu konteks cue / marker"), ("F5", "Preflight Check"),
            ("Ctrl+Shift+P", "PANIC: All Notes Off")]
    for i, (k, d) in enumerate(rows):
        ttk.Label(body, text=k, style="Head.TLabel", foreground=C["accent"]).grid(row=i, column=0, sticky="w", pady=2, padx=(0, 20))
        ttk.Label(body, text=d, style="Panel.TLabel").grid(row=i, column=1, sticky="w", pady=2)
    bar = ttk.Frame(win, style="Panel2.TFrame", padding=(14, 10))
    bar.pack(fill="x", side="bottom")
    ttk.Button(bar, text="Tutup", command=win.destroy).pack(side="right")


def show_about(parent):
    messagebox.showinfo(
        "Tentang", f"{APP_NAME} v{VERSION}\nHybrid Music + Timecode Show Controller\n\n"
                   "MIDI / Resolume REST / LTC SMPTE untuk Avolites Titan.\n"
                   "Uji LTC dengan decoder eksternal dan lakukan rehearsal penuh sebelum show live.", parent=parent)


class BeatResultDialog:
    """Hasil Auto Beat Map: BPM, offset, section. Pengguna boleh mengoreksi sebelum diterapkan."""

    def __init__(self, parent, r, project, on_apply):
        self.r, self.project, self.on_apply = r, project, on_apply
        self.win = _modal(parent, "Auto Beat Map", 600, 640)
        conf = r["confidence"]
        lvl, col = (("Tinggi", C["accent"]) if conf >= 0.75 else ("Sedang", C["amber"]) if conf >= 0.6
                    else ("Rendah", C["red"]))
        body = ttk.Frame(self.win, style="Panel.TFrame", padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Hasil analisis musik", style="Head.TLabel").pack(anchor="w")
        ttk.Label(body, text=f"Keyakinan: {lvl} ({conf:.2f})", style="Panel.TLabel", foreground=col,
                  font=FONT_B).pack(anchor="w", pady=(4, 2))
        ttk.Label(body, style="PanelMuted.TLabel", wraplength=560, text=(
            f"{r['bars']} bar terdeteksi pada {r['duration']:.0f} detik. Tempo diasumsikan konstan. "
            "Setelah diterapkan, tick beat tampil di lane AUDIO; putar musiknya untuk memeriksa. "
            "Jika terasa setengah/dua kali lebih cepat, pakai tombol ×2 / ÷2.")).pack(anchor="w", pady=(0, 10))
        f = ttk.Frame(body, style="Panel.TFrame")
        f.pack(fill="x")
        self.bpm = tk.StringVar(value=f"{r['bpm']:g}")
        self.off = tk.StringVar(value=f"{r['offset']:.3f}")
        ttk.Label(f, text="BPM", style="PanelMuted.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(f, textvariable=self.bpm, width=10).grid(row=0, column=1, padx=8)
        ttk.Button(f, text="×2", style="Tool.TButton", width=4, command=lambda: self.scale(2)).grid(row=0, column=2)
        ttk.Button(f, text="÷2", style="Tool.TButton", width=4, command=lambda: self.scale(0.5)).grid(row=0, column=3, padx=4)
        ttk.Label(f, text="Beat 1 (detik)", style="PanelMuted.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(f, textvariable=self.off, width=10).grid(row=1, column=1, padx=8)
        ttk.Label(f, text="Bar 1 dimulai pada offset ini.", style="PanelMuted.TLabel").grid(row=1, column=2, columnspan=2, sticky="w")
        ttk.Label(body, text="Usulan section (dapat diganti nama sesudahnya)", style="Head.TLabel").pack(anchor="w", pady=(12, 4))
        self.tree = ttk.Treeview(body, columns=("bar", "tc", "name"), show="headings", height=7, selectmode="browse")
        for c_, t_, w_ in (("bar", "BAR", 60), ("tc", "WAKTU", 110), ("name", "SECTION", 200)):
            self.tree.heading(c_, text=t_)
            self.tree.column(c_, width=w_, anchor="center")
        for i, sc in enumerate(r["sections"]):
            self.tree.insert("", "end", iid=str(i), values=(sc["bar"], seconds_to_tc(sc["time"], project.fps), sc["name"]))
        self.tree.pack(fill="x")
        self.o_grid = tk.BooleanVar(value=True)
        self.o_mark = tk.BooleanVar(value=True)
        self.o_repl = tk.BooleanVar(value=bool(project.markers))
        self.o_cues = tk.BooleanVar(value=False)
        for var, txt in ((self.o_grid, "Terapkan BPM + posisi beat 1 (grid beat/bar & snap)"),
                         (self.o_mark, "Tambah marker section di timeline"),
                         (self.o_repl, "Ganti marker lama"),
                         (self.o_cues, "Buat cue referensi kosong di tiap section (lane Lighting & Resolume)")):
            ttk.Checkbutton(body, text=txt, variable=var).pack(anchor="w", pady=2)
        ttk.Label(body, style="PanelMuted.TLabel", wraplength=560, foreground=C["amber"], text=(
            "Catatan: cue bermode beat akan mengikuti grid baru; cue bermode timecode tidak berubah.")).pack(anchor="w", pady=(8, 0))
        bar = ttk.Frame(self.win, style="Panel2.TFrame", padding=(16, 10))
        bar.pack(fill="x", side="bottom")
        ttk.Button(bar, text="Batal", command=self.win.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text="Terapkan", style="Accent.TButton", command=self.apply).pack(side="right")

    def scale(self, f):
        try:
            b = float(self.bpm.get()) * f
            if 20 <= b <= 400:
                self.bpm.set(f"{b:g}")
        except ValueError:
            pass

    def apply(self):
        try:
            bpm, off = float(self.bpm.get()), float(self.off.get())
            if not (20 <= bpm <= 400 and off >= 0):
                raise ValueError
        except ValueError:
            messagebox.showerror("Auto Beat Map", "BPM 20-400 dan offset >= 0.", parent=self.win)
            return
        self.win.destroy()
        self.on_apply({"bpm": bpm, "offset": off, "grid": self.o_grid.get(), "markers": self.o_mark.get(),
                       "replace": self.o_repl.get(), "cues": self.o_cues.get(), "sections": self.r["sections"]})
