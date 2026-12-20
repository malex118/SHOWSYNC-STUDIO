#!/usr/bin/env python3
"""PJ SHOWSYNC STUDIO v2.0 - Hybrid Music + Timecode Show Controller (Windows, Python 3.10+)."""
import bisect
import csv
import math
import os
import queue
import threading
import time
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import ttk, filedialog, messagebox, simpledialog

from showcore import (APP_NAME, VERSION, FILE_EXT, SUPPORTED_FPS, TRACKS, KINDS, TARGETS, Event, Project,
                      Sequencer, MusicPlayer, AppSettings, frames_to_tc, seconds_to_tc, tc_to_frames,
                      resolume_connect_clip, list_output_devices, settings_path)
from timeline_view import TimelineView
from ui_dialogs import CueDialog, TempoMapDialog, BeatResultDialog, show_report, show_help, show_about
from ui_theme import C, FONT, FONT_B, FONT_S, MONO, MONO_XL, TRACK_COLORS, apply_theme, tip

try:
    import mido
except Exception:
    mido = None
try:
    import sounddevice as sd
except Exception:
    sd = None
try:
    import beatdetect
except Exception:
    beatdetect = None
try:
    from avolites_ltc import LTCOutput, export_ltc_wav, self_test as ltc_self_test
except Exception:
    LTCOutput = export_ltc_wav = ltc_self_test = None

DEFAULT_DEVICE = "(Default Windows)"


class App:
    # ================================================================== init
    def __init__(self, root):
        self.root = root
        self.settings = AppSettings()
        root.title(APP_NAME)
        root.geometry(self.settings["geometry"])
        root.minsize(1120, 720)
        apply_theme(root)

        self.project = Project()
        self.path = None
        self.dirty = False
        self.undo_stack, self.redo_stack = [], []
        self.selected_id = None
        self._loading = True
        self._tree_busy = False
        self.ui_q = queue.Queue()
        self.seq = Sequencer(self.project, self)
        self.music = MusicPlayer()
        self.audio_loading = False
        self.ltc = None
        self.ltc_test = None
        self.ltc_error = False
        self.analyzing = False
        self.live = False
        self._stop_armed = 0.0
        self._preflight_done = False
        self._ready_tip = ""
        self.ent = {}
        self.midi_out = None
        self.midi_lock = threading.Lock()
        self.active_notes = set()
        self.devices = list_output_devices()
        self._tick_n = 0
        self._last_state = "stopped"

        self.snap_var = tk.StringVar(value="Beat")
        self.ruler_var = tk.StringVar(value="Hybrid")
        self.follow_var = tk.BooleanVar(value=True)

        self._build_menu()
        self._build_header()
        self._build_transport()
        self._build_nextstrip()
        self._build_tabs()
        self._build_footer()
        self._bind_keys()
        self._load_vars_from_project()
        self._loading = False
        self.refresh_tree()
        self.timeline.fit()
        self.log(f"{APP_NAME} v{VERSION} siap.")
        self._auto_connect_midi()
        root.after(300, self._offer_recovery)
        root.after(33, self._tick)
        root.after(60000, self._autosave)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ================================================================== UI: menu
    def _build_menu(self):
        r = self.root
        mb = tk.Menu(r)
        f = tk.Menu(mb, tearoff=0)
        f.add_command(label="Baru", accelerator="Ctrl+N", command=self.new_project)
        f.add_command(label="Buka...", accelerator="Ctrl+O", command=self.open_project)
        self.recent_menu = tk.Menu(f, tearoff=0)
        f.add_cascade(label="Buka Terakhir", menu=self.recent_menu)
        f.add_command(label="Simpan", accelerator="Ctrl+S", command=self.save_project)
        f.add_command(label="Simpan Sebagai...", accelerator="Ctrl+Shift+S", command=lambda: self.save_project(True))
        f.add_separator()
        f.add_command(label="Impor Audio / Video...", command=self.import_audio)
        f.add_command(label="Ekspor Cue List (CSV)...", command=self.export_csv)
        f.add_command(label="Ekspor LTC ke WAV...", command=self.export_ltc)
        f.add_separator()
        f.add_command(label="Keluar", command=self.on_close)
        mb.add_cascade(label="File", menu=f)
        e = tk.Menu(mb, tearoff=0)
        e.add_command(label="Undo", accelerator="Ctrl+Z", command=self.undo)
        e.add_command(label="Redo", accelerator="Ctrl+Y", command=self.redo)
        e.add_separator()
        e.add_command(label="Tambah Cue di Playhead", accelerator="A", command=self.add_event_playhead)
        e.add_command(label="Duplikat Cue", accelerator="Ctrl+D", command=self.duplicate_selected)
        e.add_command(label="Hapus Cue", accelerator="Del", command=self.delete_selected)
        e.add_command(label="Aktif / Nonaktif Cue", accelerator="E", command=self.toggle_selected)
        e.add_separator()
        e.add_command(label="Tambah Marker", accelerator="M", command=lambda: self.add_marker())
        e.add_command(label="Tempo Map...", command=self.edit_tempo_map)
        e.add_separator()
        e.add_command(label="Auto Beat Map (analisis musik)...", command=self.auto_beat_map)
        e.add_command(label="Set Beat 1 di Playhead", command=self.set_beat1_here)
        e.add_command(label="Tempo ×2 (cue tetap di waktu sama)", command=lambda: self.tempo_scale(2))
        e.add_command(label="Tempo ÷2 (cue tetap di waktu sama)", command=lambda: self.tempo_scale(0.5))
        mb.add_cascade(label="Edit", menu=e)
        t = tk.Menu(mb, tearoff=0)
        t.add_command(label="Play / Pause", accelerator="Space", command=self.toggle_play)
        t.add_command(label="Stop", accelerator="Esc", command=self.stop_request)
        t.add_command(label="LIVE LOCK (kunci edit)", accelerator="Ctrl+L", command=self.toggle_live)
        t.add_command(label="Ke Awal", accelerator="Home", command=self.zero)
        t.add_command(label="Marker Sebelumnya", accelerator="[", command=lambda: self.jump_marker(-1))
        t.add_command(label="Marker Berikutnya", accelerator="]", command=lambda: self.jump_marker(1))
        mb.add_cascade(label="Transport", menu=t)
        tl = tk.Menu(mb, tearoff=0)
        tl.add_command(label="Preflight Check", accelerator="F5", command=self.run_preflight)
        tl.add_command(label="PANIC - All Notes Off", accelerator="Ctrl+Shift+P", command=self.panic)
        tl.add_separator()
        tl.add_command(label="Self-Test Encoder LTC", command=self.run_ltc_selftest)
        tl.add_command(label="Test Output LTC (on/off)", command=self.toggle_ltc_test)
        mb.add_cascade(label="Tools", menu=tl)
        h = tk.Menu(mb, tearoff=0)
        h.add_command(label="Pintasan Keyboard", command=lambda: show_help(self.root))
        h.add_command(label="Tentang", command=lambda: show_about(self.root))
        mb.add_cascade(label="Bantuan", menu=h)
        r.config(menu=mb)
        self._rebuild_recent()

    def _rebuild_recent(self):
        self.recent_menu.delete(0, "end")
        recents = [p for p in self.settings["recent"] if os.path.exists(p)]
        for p in recents:
            self.recent_menu.add_command(label=p, command=lambda p=p: self.open_project(p))
        if not recents:
            self.recent_menu.add_command(label="(kosong)", state="disabled")

    # ================================================================== UI: header & transport
    def _build_header(self):
        h = tk.Frame(self.root, bg=C["panel"], height=52)
        h.pack(fill="x")
        h.pack_propagate(False)
        tk.Label(h, text="PJ SHOWSYNC", font=("Segoe UI", 16, "bold"), fg=C["accent"], bg=C["panel"]).pack(side="left", padx=(18, 4))
        tk.Label(h, text="STUDIO", font=("Segoe UI", 16), fg=C["text"], bg=C["panel"]).pack(side="left")
        tk.Label(h, text=f"v{VERSION}", font=FONT_S, fg=C["dim"], bg=C["panel"]).pack(side="left", padx=8, pady=(8, 0))
        self.title_label = tk.Label(h, text="", font=("Segoe UI", 11, "bold"), fg=C["text"], bg=C["panel"])
        self.title_label.pack(side="left", padx=30)
        self.live_badge = tk.Label(h, text="● LIVE LOCK", font=("Segoe UI", 9, "bold"), fg="#ffffff", bg=C["red_d"], padx=10, pady=4)

        def pill(text, cmd, hint):
            lb = tk.Label(h, text=text, font=("Segoe UI", 9, "bold"), fg=C["dim"], bg=C["panel3"], padx=11, pady=5, cursor="hand2")
            lb.bind("<Button-1>", lambda e: cmd())
            tip(lb, hint)
            lb.pack(side="right", padx=4)
            return lb
        self.led_ready = pill("● CEK", self.run_preflight, lambda: self._ready_tip or "Klik untuk Preflight Check (F5)")
        self.led_midi = pill("● MIDI", lambda: self._goto_settings(), "Status MIDI. Klik untuk membuka Settings.")
        self.led_ltc = pill("● LTC", lambda: self._goto_settings(), "Status LTC / SMPTE. Klik untuk membuka Settings.")
        self.led_audio = pill("● AUDIO", lambda: self._goto_settings(), "Status audio. Klik untuk membuka Settings.")
        tk.Frame(self.root, bg=C["line"], height=1).pack(fill="x")

    def _build_transport(self):
        t = tk.Frame(self.root, bg=C["panel2"], pady=10)
        t.pack(fill="x")
        left = tk.Frame(t, bg=C["panel2"])
        left.pack(side="left", padx=14)
        self.btn_play = ttk.Button(left, text="▶  PLAY", style="Accent.TButton", command=self.toggle_play)
        self.btn_play.configure(width=11)
        self.btn_play.grid(row=0, column=0, padx=3)
        tip(self.btn_play, "Play / Pause  (Spasi)")
        tip(ttk.Button(left, text="■  STOP", style="Danger.TButton", width=9, command=self.stop_request), "Stop  (Esc). Di LIVE LOCK: tekan dua kali.").grid(row=0, column=1, padx=3)
        tip(ttk.Button(left, text="⏮  ZERO", width=9, command=self.zero), "Kembali ke 00:00:00:00  (Home)").grid(row=0, column=2, padx=3)
        tip(ttk.Button(left, text="◀ MARK", style="Tool.TButton", command=lambda: self.jump_marker(-1)), "Marker sebelumnya  ( [ )").grid(row=1, column=0, pady=(6, 0))
        tip(ttk.Button(left, text="MARK ▶", style="Tool.TButton", command=lambda: self.jump_marker(1)), "Marker berikutnya  ( ] )").grid(row=1, column=1, pady=(6, 0))
        tip(ttk.Button(left, text="PANIC", style="Warn.TButton", command=self.panic), "All Notes Off ke 16 channel  (Ctrl+Shift+P)").grid(row=1, column=2, pady=(6, 0))

        mid = tk.Frame(t, bg=C["panel2"])
        mid.pack(side="left", padx=26)
        self.tc_label = tk.Label(mid, text="00:00:00:00", font=MONO_XL, fg=C["accent"], bg=C["panel2"])
        self.tc_label.pack(anchor="w")
        sub = tk.Frame(mid, bg=C["panel2"])
        sub.pack(anchor="w")
        self.beat_label = tk.Label(sub, text="BAR 1 · BEAT 1", font=("Consolas", 11), fg=C["muted"], bg=C["panel2"])
        self.beat_label.pack(side="left")
        self.state_label = tk.Label(sub, text="STOPPED", font=("Segoe UI", 10, "bold"), fg=C["muted"], bg=C["panel2"])
        self.state_label.pack(side="left", padx=18)

        right = tk.Frame(t, bg=C["panel2"])
        right.pack(side="right", padx=18)
        r0 = tk.Frame(right, bg=C["panel2"])
        r0.pack(anchor="e")
        tk.Label(r0, text="BPM", font=FONT_S, fg=C["muted"], bg=C["panel2"]).pack(side="left", padx=(0, 4))
        self.tempo_var = tk.StringVar(value="128")
        sp = ttk.Spinbox(r0, from_=20, to=300, increment=1, width=6, textvariable=self.tempo_var, command=self.change_tempo)
        sp.pack(side="left")
        sp.bind("<Return>", lambda e: self.change_tempo())
        sp.bind("<FocusOut>", lambda e: self.change_tempo())
        self.ltc_label = tk.Label(right, text="LTC  ——", font=("Consolas", 11, "bold"), fg=C["dim"], bg=C["panel2"])
        self.ltc_label.pack(anchor="e", pady=(8, 2))
        mr = tk.Frame(right, bg=C["panel2"])
        mr.pack(anchor="e")
        tk.Label(mr, text="MUSIC", font=FONT_S, fg=C["muted"], bg=C["panel2"]).pack(side="left", padx=(0, 6))
        self.meter = ttk.Progressbar(mr, length=160, maximum=100, style="Horizontal.TProgressbar")
        self.meter.pack(side="left")

    def _build_nextstrip(self):
        bg = C["ruler"]
        f = tk.Frame(self.root, bg=bg)
        f.pack(fill="x")
        tk.Label(f, text="NEXT", font=("Segoe UI", 9, "bold"), fg=C["dim"], bg=bg).pack(side="left", padx=(18, 10), pady=9)
        self.next_name = tk.Label(f, text="—", font=("Segoe UI", 14, "bold"), fg=C["text"], bg=bg, anchor="w", width=26)
        self.next_name.pack(side="left")
        self.next_in = tk.Label(f, text="", font=("Consolas", 14, "bold"), fg=C["accent"], bg=bg, width=12)
        self.next_in.pack(side="left")
        self.next_bar = ttk.Progressbar(f, length=240, maximum=100, style="Horizontal.TProgressbar")
        self.next_bar.pack(side="left", padx=10)
        self.live_btn = ttk.Button(f, text="LIVE LOCK", style="Tool.TButton", command=self.toggle_live)
        tip(self.live_btn, "Kunci semua edit saat show berjalan. STOP butuh dua kali tekan.  (Ctrl+L)")
        self.live_btn.pack(side="right", padx=14)
        self.sect_label = tk.Label(f, text="", font=("Segoe UI", 10, "bold"), fg=C["amber"], bg=bg)
        self.sect_label.pack(side="right", padx=14)
        tk.Frame(self.root, bg=C["line"], height=1).pack(fill="x")

    # ================================================================== UI: tabs
    def _build_tabs(self):
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=10, pady=(8, 4))
        self.tab_tl = ttk.Frame(self.nb)
        self.tab_cues = ttk.Frame(self.nb)
        self.tab_set = ttk.Frame(self.nb)
        self.tab_log = ttk.Frame(self.nb)
        for tab, txt in ((self.tab_tl, "  SHOW TIMELINE  "), (self.tab_cues, "  CUE LIST  "),
                         (self.tab_set, "  SETTINGS  "), (self.tab_log, "  EVENT LOG  ")):
            self.nb.add(tab, text=txt)
        self._build_timeline_tab()
        self._build_cue_tab()
        self._build_settings_tab()
        self._build_log_tab()

    def _build_timeline_tab(self):
        tb = ttk.Frame(self.tab_tl)
        tb.pack(fill="x", pady=(8, 6))
        ttk.Label(tb, text="Ruler", style="Muted.TLabel").pack(side="left", padx=(4, 4))
        ttk.Combobox(tb, textvariable=self.ruler_var, values=["Hybrid", "Bars / Beats", "Timecode"], state="readonly",
                     width=13).pack(side="left")
        ttk.Label(tb, text="Snap", style="Muted.TLabel").pack(side="left", padx=(16, 4))
        ttk.Combobox(tb, textvariable=self.snap_var, values=["Beat", "Bar", "Frame", "Off"], state="readonly",
                     width=7).pack(side="left")
        ttk.Label(tb, text="Zoom", style="Muted.TLabel").pack(side="left", padx=(16, 4))
        ttk.Button(tb, text="−", style="Tool.TButton", width=3, command=lambda: self.timeline.set_zoom(1 / 1.25)).pack(side="left")
        ttk.Button(tb, text="+", style="Tool.TButton", width=3, command=lambda: self.timeline.set_zoom(1.25)).pack(side="left", padx=2)
        ttk.Button(tb, text="FIT", style="Tool.TButton", command=lambda: self.timeline.fit()).pack(side="left", padx=2)
        ttk.Checkbutton(tb, text="Ikuti playhead", variable=self.follow_var, style="Bg.TCheckbutton").pack(side="left", padx=16)
        self.hover_lbl = ttk.Label(tb, text="", style="Muted.TLabel", font=MONO, width=30)
        self.hover_lbl.pack(side="left", padx=8)
        tip(ttk.Button(tb, text="+ CUE", style="Accent.TButton", command=self.add_event_playhead), "Tambah cue di playhead  (A)").pack(side="right", padx=4)
        tip(ttk.Button(tb, text="+ MARKER", style="Tool.TButton", command=lambda: self.add_marker()), "Tambah marker di playhead  (M)").pack(side="right", padx=4)
        tip(ttk.Button(tb, text="TEMPO MAP", style="Tool.TButton", command=self.edit_tempo_map), "Perubahan tempo di tengah lagu").pack(side="right", padx=4)
        tip(ttk.Button(tb, text="⚡ AUTO BEAT", style="Warn.TButton", command=self.auto_beat_map), "Analisis musik: BPM, beat 1 dan section otomatis").pack(side="right", padx=4)
        self.ruler_var.trace_add("write", lambda *a: self.timeline.draw())

        body = ttk.Frame(self.tab_tl)
        body.pack(fill="both", expand=True)
        self.timeline = TimelineView(body, self)
        self.timeline.frame.pack(side="left", fill="both", expand=True)

        side = ttk.Frame(body, style="Panel.TFrame", padding=12)
        side.pack(side="right", fill="y", padx=(8, 0))
        side.configure(width=250)
        ttk.Label(side, text="CUE TERPILIH", style="Head.TLabel").pack(anchor="w")
        self.insp = tk.Label(side, text="Pilih cue pada timeline.", justify="left", anchor="nw", wraplength=225,
                             bg=C["panel"], fg=C["muted"], font=("Segoe UI", 9))
        self.insp.pack(fill="x", pady=(8, 8))
        row = ttk.Frame(side, style="Panel.TFrame")
        row.pack(fill="x")
        for txt, fn in (("Edit", self.edit_selected), ("Test", self.test_selected), ("Dup", self.duplicate_selected),
                        ("Hapus", self.delete_selected)):
            ttk.Button(row, text=txt, style="Tool.TButton", width=6, command=fn).pack(side="left", padx=2, pady=2)
        ttk.Separator(side).pack(fill="x", pady=14)
        ttk.Label(side, text="UP NEXT", style="Head.TLabel").pack(anchor="w")
        self.upnext = tk.Label(side, text="—", justify="left", anchor="nw", bg=C["panel"], fg=C["text"],
                               font=("Consolas", 9), wraplength=225)
        self.upnext.pack(fill="x", pady=8)

        hint = ("Klik ruler = pindah playhead • Drag cue = geser (snap) • Dobel-klik lane = cue baru • "
                "Klik kanan = menu • Ctrl+roda = zoom")
        ttk.Label(self.tab_tl, text=hint, style="Muted.TLabel", font=FONT_S).pack(anchor="w", padx=6, pady=(4, 0))

    def _build_cue_tab(self):
        top = ttk.Frame(self.tab_cues)
        top.pack(fill="x", pady=8)
        ttk.Label(top, text="Filter", style="Muted.TLabel").pack(side="left", padx=(4, 6))
        self.filter_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.filter_var, width=24).pack(side="left")
        self.filter_track = tk.StringVar(value="Semua track")
        ttk.Combobox(top, textvariable=self.filter_track, values=["Semua track"] + TRACKS, state="readonly", width=18).pack(side="left", padx=8)
        self.filter_var.trace_add("write", lambda *a: self.refresh_tree())
        self.filter_track.trace_add("write", lambda *a: self.refresh_tree())
        for txt, fn, st in (("Tambah", self.add_event_playhead, "Accent.TButton"), ("Edit", self.edit_selected, "TButton"),
                            ("Duplikat", self.duplicate_selected, "TButton"), ("Aktif/Nonaktif", self.toggle_selected, "TButton"),
                            ("Test Kirim", self.test_selected, "TButton"), ("Hapus", self.delete_selected, "Danger.TButton")):
            ttk.Button(top, text=txt, style=st, command=fn).pack(side="right", padx=3)
        cols = ("on", "time", "pos", "track", "label", "kind", "ch", "d1", "d2", "target")
        self.tree = ttk.Treeview(self.tab_cues, columns=cols, show="headings", selectmode="browse")
        heads = {"on": ("ON", 46), "time": ("TIMECODE", 110), "pos": ("BAR.BEAT", 80), "track": ("TRACK", 140),
                 "label": ("NAMA CUE", 230), "kind": ("TIPE", 150), "ch": ("CH", 46), "d1": ("NOTE/CC", 80),
                 "d2": ("VALUE", 70), "target": ("TARGET", 130)}
        for c in cols:
            self.tree.heading(c, text=heads[c][0])
            self.tree.column(c, width=heads[c][1], anchor="w" if c in ("label", "track", "kind", "target") else "center")
        for name, col in TRACK_COLORS.items():
            self.tree.tag_configure(name, foreground=col)
        self.tree.tag_configure("off", foreground=C["dim"])
        self.tree.tag_configure("fired", foreground=C["dim"])
        self.tree.tag_configure("next", background="#2e2610")
        sb = ttk.Scrollbar(self.tab_cues, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._tree_select)
        self.tree.bind("<Double-1>", lambda e: self.edit_selected())
        self.tree.bind("<Button-3>", self._tree_context)

    def _build_settings_tab(self):
        wrap = ttk.Frame(self.tab_set)
        wrap.pack(fill="both", expand=True, padx=6, pady=8)
        wrap.columnconfigure(0, weight=1, uniform="c")
        wrap.columnconfigure(1, weight=1, uniform="c")
        self.sv = {k: tk.StringVar() for k in (
            "name", "meter", "fps", "duration", "audio", "music_device", "audio_offset", "beat_offset", "midi_port", "res_host",
            "res_port", "ltc_device", "ltc_channel", "ltc_sr", "ltc_offset", "ltc_preroll", "ltc_hold", "ltc_pause")}
        self.sv_music_vol = tk.DoubleVar(value=1.0)
        self.sv_ltc_level = tk.DoubleVar(value=0.65)
        self.sv_ltc_on = tk.BooleanVar(value=True)

        def frame(col, row, title):
            f = ttk.LabelFrame(wrap, text=f" {title} ", padding=12)
            f.grid(column=col, row=row, sticky="nsew", padx=6, pady=6)
            f.columnconfigure(1, weight=1)
            return f

        def line(f, r, text, widget):
            ttk.Label(f, text=text, style="PanelMuted.TLabel").grid(row=r, column=0, sticky="w", pady=4, padx=(0, 12))
            widget.grid(row=r, column=1, sticky="ew", pady=4)
            return widget

        dev_vals = [DEFAULT_DEVICE] + [l for _, l in self.devices]

        # ---- Project
        f = frame(0, 0, "PROJECT")
        line(f, 0, "Nama show", ttk.Entry(f, textvariable=self.sv["name"]))
        line(f, 1, "Meter", ttk.Combobox(f, textvariable=self.sv["meter"], values=["4/4", "3/4", "6/8", "5/4", "7/8"], state="readonly"))
        line(f, 2, "Frame rate (NDF)", ttk.Combobox(f, textvariable=self.sv["fps"], values=[str(x) for x in SUPPORTED_FPS], state="readonly"))
        self.ent["duration"] = (line(f, 3, "Durasi show (detik)", ttk.Spinbox(f, textvariable=self.sv["duration"], from_=5, to=86400, increment=5)), "TSpinbox")

        # ---- Audio
        f = frame(0, 1, "MUSIK / AUDIO")
        ar = ttk.Frame(f, style="Panel.TFrame")
        ar.columnconfigure(0, weight=1)
        ttk.Entry(ar, textvariable=self.sv["audio"], state="readonly").grid(row=0, column=0, sticky="ew")
        ttk.Button(ar, text="Impor...", style="Tool.TButton", command=self.import_audio).grid(row=0, column=1, padx=(6, 0))
        line(f, 0, "File audio", ar)
        self.cb_music = line(f, 1, "Output musik", ttk.Combobox(f, textvariable=self.sv["music_device"], values=dev_vals, state="readonly"))
        line(f, 2, "Volume", ttk.Scale(f, from_=0, to=1.0, variable=self.sv_music_vol, command=lambda v: self._sync_settings()))
        self.ent["audio_offset"] = (line(f, 3, "Kompensasi latensi (ms)", ttk.Spinbox(f, textvariable=self.sv["audio_offset"], from_=-500, to=500, increment=5)), "TSpinbox")
        bo = ttk.Frame(f, style="Panel.TFrame")
        self.ent["beat_offset"] = (ttk.Entry(bo, textvariable=self.sv["beat_offset"], width=9), "TEntry")
        self.ent["beat_offset"][0].pack(side="left")
        ttk.Button(bo, text="⚡ Auto Beat Map", style="Warn.TButton", command=self.auto_beat_map).pack(side="left", padx=8)
        line(f, 4, "Beat 1 / awal bar 1 (detik)", bo)

        # ---- MIDI / Resolume
        f = frame(0, 2, "MIDI & RESOLUME")
        mr = ttk.Frame(f, style="Panel.TFrame")
        mr.columnconfigure(0, weight=1)
        self.cb_midi = ttk.Combobox(mr, textvariable=self.sv["midi_port"], values=self._midi_ports())
        self.cb_midi.grid(row=0, column=0, sticky="ew")
        ttk.Button(mr, text="Connect", style="Accent.TButton", command=self.connect_midi).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(mr, text="Putus", style="Tool.TButton", command=self.disconnect_midi).grid(row=0, column=2, padx=(4, 0))
        ttk.Button(mr, text="⟳", style="Tool.TButton", width=3, command=self._refresh_midi_ports).grid(row=0, column=3, padx=(4, 0))
        line(f, 0, "Port MIDI (loopMIDI)", mr)
        line(f, 1, "Resolume host", ttk.Entry(f, textvariable=self.sv["res_host"]))
        rr = ttk.Frame(f, style="Panel.TFrame")
        self.ent["res_port"] = (ttk.Entry(rr, textvariable=self.sv["res_port"], width=8), "TEntry")
        self.ent["res_port"][0].pack(side="left")
        ttk.Button(rr, text="Test koneksi", style="Tool.TButton", command=self.test_resolume).pack(side="left", padx=8)
        line(f, 2, "Resolume port (Webserver)", rr)

        # ---- LTC
        f = frame(1, 0, "AVOLITES · LTC / SMPTE OUTPUT")
        ttk.Checkbutton(f, text="Kirim LTC otomatis bersama PLAY", variable=self.sv_ltc_on).grid(row=0, column=0, columnspan=2, sticky="w", pady=4)
        self.cb_ltc = line(f, 1, "Output audio LTC", ttk.Combobox(f, textvariable=self.sv["ltc_device"], values=dev_vals, state="readonly"))
        line(f, 2, "Channel", ttk.Combobox(f, textvariable=self.sv["ltc_channel"], values=["Left", "Right", "Both"], state="readonly"))
        line(f, 3, "Sample rate", ttk.Combobox(f, textvariable=self.sv["ltc_sr"], values=["48000", "44100", "96000"], state="readonly"))
        lv = ttk.Frame(f, style="Panel.TFrame")
        lv.columnconfigure(0, weight=1)
        ttk.Scale(lv, from_=0.05, to=1.0, variable=self.sv_ltc_level, command=lambda v: self._sync_settings()).grid(row=0, column=0, sticky="ew")
        self.lvl_lbl = ttk.Label(lv, text="0.65", style="Panel.TLabel", width=5)
        self.lvl_lbl.grid(row=0, column=1, padx=(8, 0))
        line(f, 4, "Level output", lv)
        self.ent["ltc_offset"] = (line(f, 5, "LTC saat show 00:00:00:00", ttk.Entry(f, textvariable=self.sv["ltc_offset"])), "TEntry")
        self.ent["ltc_preroll"] = (line(f, 6, "Pre-roll LTC (detik)", ttk.Spinbox(f, textvariable=self.sv["ltc_preroll"], from_=0, to=30, increment=1)), "TSpinbox")
        line(f, 7, "Saat PAUSE", ttk.Combobox(f, textvariable=self.sv["ltc_pause"], values=["freeze", "silence"], state="readonly"))
        self.ent["ltc_hold"] = (line(f, 8, "Hold di luar range (frame)", ttk.Spinbox(f, textvariable=self.sv["ltc_hold"], from_=0, to=300, increment=5)), "TSpinbox")
        br = ttk.Frame(f, style="Panel.TFrame")
        br.grid(row=9, column=0, columnspan=2, sticky="w", pady=(10, 2))
        self.btn_ltc_test = ttk.Button(br, text="TEST LTC", style="Accent.TButton", command=self.toggle_ltc_test)
        self.btn_ltc_test.pack(side="left", padx=(0, 6))
        ttk.Button(br, text="Self-Test Encoder", command=self.run_ltc_selftest).pack(side="left", padx=6)
        ttk.Button(br, text="Ekspor WAV", command=self.export_ltc).pack(side="left", padx=6)
        ttk.Button(br, text="⟳ Device", style="Tool.TButton", command=self._refresh_devices).pack(side="left", padx=6)

        f = frame(1, 1, "CHECKLIST TIGER TOUCH (TITAN)")
        f.grid(rowspan=2)
        txt = ("1. Program & simpan Timeline di Titan.\n"
               "2. Timeline View: Link = Linked.\n"
               "3. Sumber timecode = SMPTE, frame rate sama dengan PJ.\n"
               "4. Activate In Range = Activate at 100%.\n"
               "5. Kill Out Of Range = On (opsional).\n"
               "6. Start/End Timeline sesuai 'LTC saat show 0' + durasi.\n"
               "   Contoh: offset 01:00:00:00 → Timeline mulai 01:00:00:00.\n"
               "   Offset ≠ 0 dibutuhkan agar pre-roll LTC bisa dipakai\n"
               "   (Titan sempat lock sebelum Timeline aktif).\n"
               "7. Hubungkan output audio ke SMPTE IN lewat interface\n"
               "   (level line/ isolasi). Jangan dari headphone out.\n"
               "8. Verifikasi dengan decoder LTC (Self-Test / Ekspor WAV),\n"
               "   lalu rehearsal penuh sebelum show live.")
        tk.Label(f, text=txt, justify="left", anchor="nw", bg=C["panel"], fg=C["text"], font=("Segoe UI", 9)).grid(sticky="nw")
        tk.Label(f, text="Pause: 'freeze' mengulang frame terakhir (Titan berhenti tetapi tetap melihat sinyal).",
                 justify="left", wraplength=420, bg=C["panel"], fg=C["amber"], font=("Segoe UI", 8)).grid(sticky="w", pady=(10, 0))

        for k, v in self.sv.items():
            v.trace_add("write", lambda *a: self._sync_settings())
        self.sv_ltc_on.trace_add("write", lambda *a: self._sync_settings())

    def _build_log_tab(self):
        top = ttk.Frame(self.tab_log)
        top.pack(fill="x", pady=8)
        ttk.Button(top, text="Bersihkan", command=lambda: self._log_clear()).pack(side="right", padx=4)
        ttk.Button(top, text="Simpan log...", command=self.save_log).pack(side="right", padx=4)
        self.logbox = tk.Text(self.tab_log, bg=C["panel"], fg=C["text"], insertbackground=C["text"], font=("Consolas", 9),
                              relief="flat", wrap="none", state="disabled", padx=8, pady=8)
        sb = ttk.Scrollbar(self.tab_log, orient="vertical", command=self.logbox.yview)
        self.logbox.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.logbox.pack(fill="both", expand=True)
        for tag, col in (("INFO", C["text"]), ("WARN", C["amber"]), ("ERROR", C["red"]), ("CUE", C["accent"]), ("TIME", C["dim"])):
            self.logbox.tag_configure(tag, foreground=col)

    def _build_footer(self):
        f = tk.Frame(self.root, bg=C["panel"], height=26)
        f.pack(fill="x", side="bottom")
        f.pack_propagate(False)
        self.foot = tk.Label(f, text="Siap", anchor="w", bg=C["panel"], fg=C["muted"], font=FONT_S)
        self.foot.pack(side="left", padx=12)
        self.foot_r = tk.Label(f, text="", anchor="e", bg=C["panel"], fg=C["dim"], font=FONT_S)
        self.foot_r.pack(side="right", padx=12)

    # ================================================================== keyboard
    def _bind_keys(self):
        r = self.root

        def guard(fn, in_entry=False):
            def h(e):
                w = r.focus_get()
                if not in_entry and isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox, ttk.Spinbox, tk.Text)):
                    return None
                fn()
                return "break"
            return h

        for seq_, fn, ie in (
                ("<space>", self.toggle_play, False), ("<Escape>", self.stop_request, False), ("<Home>", self.zero, False),
                ("<Delete>", self.delete_selected, False), ("<Key-e>", self.toggle_selected, False),
                ("<Key-a>", self.add_event_playhead, False), ("<Key-m>", lambda: self.add_marker(), False),
                ("<bracketleft>", lambda: self.jump_marker(-1), False), ("<bracketright>", lambda: self.jump_marker(1), False),
                ("<Left>", lambda: self.nudge(-1, False), False), ("<Right>", lambda: self.nudge(1, False), False),
                ("<Shift-Left>", lambda: self.nudge(-1, True), False), ("<Shift-Right>", lambda: self.nudge(1, True), False),
                ("<Control-n>", self.new_project, True), ("<Control-o>", self.open_project, True),
                ("<Control-s>", self.save_project, True), ("<Control-S>", lambda: self.save_project(True), True),
                ("<Control-z>", self.undo, True), ("<Control-y>", self.redo, True),
                ("<Control-d>", self.duplicate_selected, False), ("<F5>", self.run_preflight, True),
                ("<Control-P>", self.panic, True), ("<Control-l>", self.toggle_live, True)):
            r.bind_all(seq_, guard(fn, ie))

    # ================================================================== logging / status
    def log(self, msg, lvl="INFO"):
        ts = time.strftime("%H:%M:%S")
        self.logbox.configure(state="normal")
        self.logbox.insert("end", f"{ts}  ", "TIME")
        self.logbox.insert("end", f"{msg}\n", lvl)
        if int(self.logbox.index("end-1c").split(".")[0]) > 3000:
            self.logbox.delete("1.0", "500.0")
        self.logbox.see("end")
        self.logbox.configure(state="disabled")
        self.foot.config(text=msg, fg=C["red"] if lvl == "ERROR" else C["amber"] if lvl == "WARN" else C["muted"])

    def qlog(self, msg, lvl="INFO"):
        """Aman dipanggil dari thread lain."""
        self.ui_q.put(("log", lvl, msg))

    def _log_clear(self):
        self.logbox.configure(state="normal")
        self.logbox.delete("1.0", "end")
        self.logbox.configure(state="disabled")

    def save_log(self):
        p = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Teks", "*.txt")])
        if p:
            Path(p).write_text(self.logbox.get("1.0", "end"), encoding="utf-8")

    def _title(self):
        self.root.title(f"{'● ' if self.dirty else ''}{self.project.name} — {APP_NAME}")
        self.title_label.config(text=self.project.name + ("  •" if self.dirty else ""))

    def _set_led(self, w, color):
        w.config(fg=color)

    # ================================================================== settings <-> project
    def _load_vars_from_project(self):
        p, s = self.project, self.settings
        self._loading = True
        sv = self.sv
        sv["name"].set(p.name)
        sv["meter"].set(p.meter)
        sv["fps"].set(str(p.fps))
        sv["duration"].set(f"{p.duration:g}")
        sv["audio"].set(p.audio)
        sv["audio_offset"].set(f"{p.audio_offset_ms:g}")
        sv["beat_offset"].set(f"{p.beat_offset:g}")
        sv["midi_port"].set(p.midi_port)
        sv["res_host"].set(p.resolume_host)
        sv["res_port"].set(str(p.resolume_port))
        sv["ltc_offset"].set(p.ltc_offset)
        sv["ltc_preroll"].set(f"{p.ltc_preroll:g}")
        sv["ltc_hold"].set(str(p.ltc_hold_frames))
        sv["ltc_pause"].set(p.ltc_pause_mode)
        self.sv_ltc_on.set(p.ltc_enabled)
        sv["music_device"].set(s["music_device"] or DEFAULT_DEVICE)
        sv["ltc_device"].set(s["ltc_device"] or DEFAULT_DEVICE)
        sv["ltc_channel"].set(s["ltc_channel"])
        sv["ltc_sr"].set(str(s["ltc_sr"]))
        self.sv_ltc_level.set(float(s["ltc_level"]))
        self.sv_music_vol.set(float(s["music_volume"]))
        self.lvl_lbl.config(text=f"{float(s['ltc_level']):.2f}")
        self.tempo_var.set(f"{self.project.tempo_map[0]['bpm']:g}")
        self._loading = False
        self._title()

    def _sync_settings(self):
        if self._loading:
            return
        p, s, sv = self.project, self.settings, self.sv
        changed = False

        def num(key, conv, lo=None, hi=None):
            try:
                v = conv(sv[key].get())
            except (ValueError, tk.TclError):
                return None
            if (lo is not None and v < lo) or (hi is not None and v > hi):
                return None
            return v

        for key, conv, lo, hi in (("duration", float, 5, 86400), ("audio_offset", float, -500, 500), ("beat_offset", float, 0, 3600),
                                  ("res_port", int, 1, 65535), ("ltc_preroll", float, 0, 30), ("ltc_hold", int, 0, 600)):
            self._mark(key, num(key, conv, lo, hi) is not None)
        try:
            tc_to_frames(sv["ltc_offset"].get(), p.fps)
            self._mark("ltc_offset", True)
        except ValueError:
            self._mark("ltc_offset", False)
        playing = self.seq.state != "stopped"
        pairs = [("name", sv["name"].get().strip() or "Untitled Show"), ("meter", sv["meter"].get() or "4/4"),
                 ("audio_offset_ms", num("audio_offset", float, -500, 500)),
                 ("beat_offset", num("beat_offset", float, 0, 3600)),
                 ("midi_port", sv["midi_port"].get()), ("resolume_host", sv["res_host"].get().strip() or "127.0.0.1"),
                 ("resolume_port", num("res_port", int, 1, 65535)), ("ltc_preroll", num("ltc_preroll", float, 0, 30)),
                 ("ltc_hold_frames", num("ltc_hold", int, 0, 600)), ("ltc_pause_mode", sv["ltc_pause"].get() or "freeze"),
                 ("ltc_enabled", bool(self.sv_ltc_on.get()))]
        if not playing:
            pairs.append(("duration", num("duration", float, 5, 86400)))
            f = num("fps", int)
            pairs.append(("fps", f if f in SUPPORTED_FPS else None))
        off = sv["ltc_offset"].get()
        try:
            tc_to_frames(off, p.fps)
            pairs.append(("ltc_offset", off))
        except ValueError:
            pass
        for attr, val in pairs:
            if val is not None and getattr(p, attr) != val:
                setattr(p, attr, val)
                changed = True
        dev = lambda v: "" if v in ("", DEFAULT_DEVICE) else v
        s["music_device"], s["ltc_device"] = dev(sv["music_device"].get()), dev(sv["ltc_device"].get())
        s["ltc_channel"] = sv["ltc_channel"].get() or "Left"
        try:
            s["ltc_sr"] = int(sv["ltc_sr"].get())
        except ValueError:
            pass
        s["ltc_level"] = round(float(self.sv_ltc_level.get()), 2)
        s["music_volume"] = round(float(self.sv_music_vol.get()), 2)
        self.lvl_lbl.config(text=f"{s['ltc_level']:.2f}")
        self.music.volume = s["music_volume"]
        for o in (self.ltc, self.ltc_test):
            if o:
                o.level = s["ltc_level"]
                o.channel = s["ltc_channel"]
        if changed:
            self.dirty = True
            self._title()
            self.timeline.draw()
            self.seq.rebuild_queue()

    def _mark(self, key, ok):
        it = self.ent.get(key)
        if it:
            it[0].configure(style=it[1] if ok else f"Invalid.{it[1]}")

    # ================================================================== dirty / undo
    def can_edit(self, quiet=False):
        if self.live:
            if not quiet:
                self.log("LIVE LOCK aktif: edit dikunci. Matikan lewat tombol LIVE LOCK (Ctrl+L).", "WARN")
            return False
        if self.seq.state in ("playing", "preroll"):
            if not quiet:
                self.log("Edit dikunci saat PLAY. Tekan PAUSE atau STOP dulu.", "WARN")
            return False
        return True

    def push_undo(self, snap=None):
        self.undo_stack.append(snap or self.project.snapshot())
        self.undo_stack = self.undo_stack[-100:]
        self.redo_stack.clear()

    def changed(self):
        self.dirty = True
        self._title()
        self.refresh_tree()
        self.timeline.draw()
        self._inspector()
        self.seq.rebuild_queue()

    def commit_drag(self, snap):
        self.push_undo(snap)
        self.changed()

    def undo(self):
        if not self.can_edit() or not self.undo_stack:
            return
        self.redo_stack.append(self.project.snapshot())
        self.project.restore(self.undo_stack.pop())
        self._after_restore()

    def redo(self):
        if not self.can_edit() or not self.redo_stack:
            return
        self.undo_stack.append(self.project.snapshot())
        self.project.restore(self.redo_stack.pop())
        self._after_restore()

    def _after_restore(self):
        self._load_vars_from_project()
        if self.selected_id and not self.get_event(self.selected_id):
            self.selected_id = None
        self.changed()

    # ================================================================== cue operations
    def get_event(self, i):
        return next((e for e in self.project.events if e.id == i), None)

    def select_event(self, i):
        self.selected_id = i
        self._tree_busy = True
        try:
            if i is not None and self.tree.exists(str(i)):
                self.tree.selection_set(str(i))
                self.tree.see(str(i))
            else:
                self.tree.selection_remove(self.tree.selection())
        finally:
            self._tree_busy = False
        self._inspector()
        self.timeline.draw()

    def _tree_select(self, _e=None):
        if self._tree_busy:
            return
        s = self.tree.selection()
        if not s:
            return
        self.selected_id = int(s[0])
        self._inspector()
        self.timeline.draw()

    def _inspector(self):
        e = self.get_event(self.selected_id)
        if not e:
            self.insp.config(text="Pilih cue pada timeline.", fg=C["muted"])
            return
        p = self.project
        t = p.event_seconds(e)
        d = {"MIDI Note": f"Note {e.note}  Vel {e.velocity}  Gate {e.gate_ms} ms",
             "MIDI CC": f"CC {e.cc} = {e.value}", "Program Change": f"Program {e.note}",
             "Resolume REST Clip": f"Layer {e.layer} · Clip {e.clip}"}.get(e.kind, "Hanya referensi (tanpa output)")
        ch = f"\nChannel {e.channel}" if e.kind.startswith("MIDI") or e.kind == "Program Change" else ""
        self.insp.config(fg=C["text"], text=f"{e.label}\n\n{seconds_to_tc(t, p.fps)}  ({t:.2f}s)\n{e.track}\n{e.kind} → {e.target}\n{d}{ch}"
                                            f"\n{'AKTIF' if e.enabled else 'NONAKTIF'}" + (f"\n\n{e.notes}" if e.notes else ""))

    def _default_kind(self, track):
        return {"LIGHTING TC": ("Reference (no output)", "Local MIDI"), "AUDIO": ("Reference (no output)", "Local MIDI"),
                "RESOLUME CLIP": ("MIDI Note", "Resolume MIDI"), "RESOLUME EFFECT": ("MIDI CC", "Resolume MIDI")}.get(
            track, ("MIDI Note", "Local MIDI"))

    def add_event_at(self, track, t):
        if not self.can_edit():
            return
        p = self.project
        kind, target = self._default_kind(track)
        ev = Event(id=p.next_id, track=track, label=f"Cue {p.next_id}", kind=kind, target=target,
                   beat=round(max(1.0, p.tmap().sec_to_beat(t)), 4))
        CueDialog(self.root, p, ev, True, self._save_new, self.test_event)

    def add_event_playhead(self):
        t = self.timeline.snap(self.seq.playhead())
        e = self.get_event(self.selected_id)
        self.add_event_at(e.track if e else "MIDI CONTROL", t)

    def _save_new(self, ev):
        self.push_undo()
        ev.id = self.project.new_id()
        self.project.events.append(ev)
        self.selected_id = ev.id
        self.changed()

    def edit_event(self, i):
        e = self.get_event(i)
        if e and self.can_edit():
            CueDialog(self.root, self.project, e, False, self._save_edit, self.test_event)

    def edit_selected(self):
        if self.selected_id is None:
            self.log("Pilih cue dulu.", "WARN")
            return
        self.edit_event(self.selected_id)

    def _save_edit(self, ev):
        self.push_undo()
        self.project.events = [ev if x.id == ev.id else x for x in self.project.events]
        self.changed()

    def duplicate_selected(self):
        e = self.get_event(self.selected_id)
        if not e or not self.can_edit():
            return
        self.push_undo()
        n = replace(e, id=self.project.new_id(), label=e.label + " copy")
        if e.mode == "timecode":
            n.tc = frames_to_tc(tc_to_frames(e.tc, self.project.fps) + self.project.fps, self.project.fps)
        else:
            n.beat = e.beat + self.project.beats_per_bar()
        self.project.events.append(n)
        self.selected_id = n.id
        self.changed()

    def delete_selected(self):
        e = self.get_event(self.selected_id)
        if not e or not self.can_edit():
            return
        self.push_undo()
        self.project.events.remove(e)
        self.selected_id = None
        self.changed()

    def toggle_selected(self):
        e = self.get_event(self.selected_id)
        if not e or not self.can_edit():
            return
        self.push_undo()
        e.enabled = not e.enabled
        self.changed()

    def nudge(self, direction, big):
        e = self.get_event(self.selected_id)
        if not e or not self.can_edit(quiet=True):
            return
        self.push_undo()
        p = self.project
        if e.mode == "timecode":
            fr = tc_to_frames(e.tc, p.fps) + direction * (p.fps if big else 1)
            e.tc = frames_to_tc(max(0, fr), p.fps)
        else:
            tm = p.tmap()
            if big:
                e.beat = max(1.0, e.beat + direction)
            else:
                t = p.event_seconds(e, tm) + direction / float(p.fps)
                e.beat = round(max(1.0, tm.sec_to_beat(t)), 4)
        self.changed()

    def test_selected(self):
        e = self.get_event(self.selected_id)
        if e:
            self.test_event(e)

    def test_event(self, e):
        self.send_event(e, test=True)

    # ================================================================== markers / tempo
    def _marker_times(self):
        tm = self.project.tmap()
        return sorted(tm.beat_to_sec(m["beat"]) for m in self.project.markers)

    def add_marker(self, t=None):
        if not self.can_edit():
            return
        name = simpledialog.askstring("Marker", "Nama marker (INTRO / BUILD / DROP / END):", parent=self.root)
        if not name:
            return
        t = self.timeline.snap(self.seq.playhead() if t is None else t)
        self.push_undo()
        self.project.markers.append({"name": name.upper().strip(), "beat": round(max(1.0, self.project.tmap().sec_to_beat(t)), 4)})
        self.changed()

    def rename_marker(self, i):
        m = self.project.markers[i]
        name = simpledialog.askstring("Marker", "Nama baru:", initialvalue=m["name"], parent=self.root)
        if name and self.can_edit():
            self.push_undo()
            m["name"] = name.upper().strip()
            self.changed()

    def delete_marker(self, i):
        if self.can_edit():
            self.push_undo()
            del self.project.markers[i]
            self.changed()

    def jump_marker(self, d):
        times = self._marker_times()
        ph = self.seq.playhead()
        if d > 0:
            nxt = [t for t in times if t > ph + 0.02]
            target = nxt[0] if nxt else None
        else:
            prv = [t for t in times if t < ph - 0.3]
            target = prv[-1] if prv else 0.0
        if target is not None:
            self.seek(target)

    def edit_tempo_map(self):
        if self.can_edit():
            TempoMapDialog(self.root, self.project.tempo_map, self._save_tempo_map)

    def _save_tempo_map(self, pts):
        self.push_undo()
        self.project.tempo_map = pts
        self.project.tempo = pts[0]["bpm"]
        self.tempo_var.set(f"{pts[0]['bpm']:g}")
        self.changed()

    def change_tempo(self):
        if self._loading:
            return
        try:
            bpm = float(self.tempo_var.get())
            if not 20 <= bpm <= 400:
                raise ValueError
        except ValueError:
            self.tempo_var.set(f"{self.project.tempo_map[0]['bpm']:g}")
            return
        if abs(bpm - self.project.tempo_map[0]["bpm"]) < 1e-9 or not self.can_edit():
            if self.seq.state != "stopped":
                self.tempo_var.set(f"{self.project.tempo_map[0]['bpm']:g}")
            return
        self.push_undo()
        self.project.tempo_map[0]["bpm"] = bpm
        self.project.tempo = bpm
        self.changed()

    # ================================================================== operator UX
    def toggle_live(self):
        self.live = not self.live
        self.live_btn.config(text="LIVE LOCK  ON" if self.live else "LIVE LOCK", style="Danger.TButton" if self.live else "Tool.TButton")
        if self.live:
            self.live_badge.pack(side="right", padx=(0, 10))
        else:
            self.live_badge.pack_forget()
        self.log("LIVE LOCK " + ("AKTIF: edit dikunci, STOP butuh dua kali tekan." if self.live else "dimatikan."), "WARN" if self.live else "INFO")

    def stop_request(self):
        if self.live and self.seq.state in ("playing", "preroll", "paused"):
            now = time.time()
            if now - self._stop_armed > 2.0:
                self._stop_armed = now
                self.state_label.config(text="TEKAN STOP LAGI", fg=C["red"])
                self.log("LIVE LOCK: tekan STOP sekali lagi dalam 2 detik untuk menghentikan show.", "WARN")
                return
        self._stop_armed = 0.0
        self.stop()

    def toggle_mute(self, track):
        m = self.project.muted_tracks
        if track in m:
            m.remove(track)
        else:
            m.append(track)
        self.dirty = True
        self._title()
        self.seq.rebuild_queue()
        self.timeline.draw()
        self.log(f"Lane {track} {'di-MUTE (cue tidak dikirim)' if track in m else 'aktif kembali'}.", "WARN" if track in m else "INFO")

    def set_hover(self, t):
        if t is None:
            self.hover_lbl.config(text="")
            return
        p = self.project
        b = p.tmap().sec_to_beat(t) - 1
        bpb = p.beats_per_bar()
        self.hover_lbl.config(text=f"{seconds_to_tc(t, p.fps)}   BAR {int(b // bpb) + 1}.{int(b % bpb) + 1}")

    def _goto_settings(self):
        self.nb.select(self.tab_set)

    def setup_steps(self):
        p = self.project
        return [(self.music.data is not None, "Impor audio / video  (File > Impor Audio / Video)"),
                (p.beat_mapped, "Petakan beat  (tombol AUTO BEAT)"),
                (bool(p.events), "Tambah cue  (dobel-klik lane / tombol A)"),
                (bool(self.midi_out) or (p.ltc_enabled and not self.ltc_error), "Hubungkan MIDI / LTC  (tab Settings)"),
                (self._preflight_done, "Jalankan Preflight Check  (F5)")]

    def _readiness(self):
        p = self.project
        errs, warns = [], []
        if p.audio and self.music.data is None and not self.audio_loading:
            errs.append("Audio belum termuat")
        if any(e.enabled and e.kind in ("MIDI Note", "MIDI CC", "Program Change") for e in p.events) and not self.midi_out:
            errs.append("Ada cue MIDI tetapi MIDI belum terhubung")
        if self.ltc_error:
            errs.append("LTC bermasalah")
        for lvl, msg in p.validate():
            if lvl == "ERROR":
                errs.append(msg)
            elif lvl == "WARN":
                warns.append(msg)
        return errs, warns

    # ================================================================== auto beat map
    def auto_beat_map(self):
        if beatdetect is None:
            messagebox.showwarning("Auto Beat Map", "Modul numpy belum terpasang.", parent=self.root)
            return
        if self.music.data is None:
            messagebox.showinfo("Auto Beat Map", "Impor file audio atau video dulu (File > Impor Audio / Video), lalu jalankan lagi.", parent=self.root)
            return
        if self.audio_loading or self.analyzing or not self.can_edit():
            return
        self.analyzing = True
        self.log("Menganalisis musik (BPM, beat, section)...")
        data, sr, bpb = self.music.data, self.music.sr, self.project.beats_per_bar()

        def work():
            try:
                self.ui_q.put(("beat_result", beatdetect.analyze(data, sr, bpb)))
            except Exception as ex:
                self.ui_q.put(("beat_err", str(ex)))
        threading.Thread(target=work, daemon=True).start()

    def _apply_beat(self, o):
        p = self.project
        self.push_undo()
        if o["grid"]:
            p.tempo_map = [{"beat": 1, "bpm": float(o["bpm"])}]
            p.tempo = float(o["bpm"])
            p.beat_offset = round(float(o["offset"]), 3)
            p.beat_mapped = True
            self.tempo_var.set(f"{p.tempo:g}")
            self.sv["beat_offset"].set(f"{p.beat_offset:g}")
        tm = p.tmap()
        n_m = n_c = 0
        if o["markers"]:
            if o["replace"]:
                p.markers = []
            for sc in o["sections"]:
                beat = 1 + max(0, round((sc["time"] - tm.offset) * o["bpm"] / 60.0))
                p.markers.append({"name": sc["name"], "beat": float(beat)})
                n_m += 1
                if o["cues"]:
                    for track in ("LIGHTING TC", "RESOLUME CLIP"):
                        p.events.append(Event(id=p.new_id(), track=track, label=sc["name"].title(), beat=float(beat),
                                              kind="Reference (no output)", target="Local MIDI",
                                              notes="Dibuat oleh Auto Beat Map - ganti isi sesuai konten."))
                        n_c += 1
        self.changed()
        self.timeline.draw()
        self.log(f"Beat map diterapkan: {o['bpm']:g} BPM, beat 1 @ {p.beat_offset:.3f}s, {n_m} marker, {n_c} cue referensi.")

    def set_beat1_here(self):
        if not self.can_edit():
            return
        self.push_undo()
        self.project.beat_offset = round(self.seq.playhead(), 3)
        self.project.beat_mapped = True
        self.sv["beat_offset"].set(f"{self.project.beat_offset:g}")
        self.changed()
        self.log(f"Beat 1 diset ke {self.project.beat_offset:.3f}s.")

    def tempo_scale(self, f):
        """Koreksi oktaf tempo (×2 / ÷2) tanpa menggeser waktu cue dan marker yang sudah ada."""
        if not self.can_edit():
            return
        p = self.project
        new = p.tempo_map[0]["bpm"] * f
        if not 20 <= new <= 400:
            self.log("BPM hasil koreksi di luar 20-400.", "WARN")
            return
        self.push_undo()
        for pt in p.tempo_map:
            pt["beat"] = 1 + (pt["beat"] - 1) * f
            pt["bpm"] = pt["bpm"] * f
        for e in p.events:
            if e.mode == "beat":
                e.beat = 1 + (e.beat - 1) * f
        for m in p.markers:
            m["beat"] = 1 + (m["beat"] - 1) * f
        p.tempo = p.tempo_map[0]["bpm"]
        self.tempo_var.set(f"{p.tempo:g}")
        self.changed()
        self.log(f"Tempo dikoreksi ×{f:g} → {p.tempo:g} BPM (waktu cue tidak berubah).")

    # ================================================================== cue list view
    def refresh_tree(self):
        tm = self.project.tmap()
        p = self.project
        flt = self.filter_var.get().strip().lower()
        ft = self.filter_track.get()
        for i in self.tree.get_children():
            self.tree.delete(i)
        bpb = p.beats_per_bar()
        for e in p.sorted_events():
            if flt and flt not in e.label.lower() and flt not in e.kind.lower():
                continue
            if ft != "Semua track" and e.track != ft:
                continue
            t = p.event_seconds(e, tm)
            b = tm.sec_to_beat(t) - 1
            d1 = e.note if e.kind in ("MIDI Note", "Program Change") else e.cc if e.kind == "MIDI CC" else (f"L{e.layer}" if "REST" in e.kind else "—")
            d2 = e.velocity if e.kind == "MIDI Note" else e.value if e.kind == "MIDI CC" else (f"C{e.clip}" if "REST" in e.kind else "—")
            self.tree.insert("", "end", iid=str(e.id), tags=(e.track, "off") if not e.enabled else (e.track,),
                             values=("✓" if e.enabled else "✗", seconds_to_tc(t, p.fps), f"{int(b // bpb) + 1}.{int(b % bpb) + 1}",
                                     e.track, e.label, e.kind, e.channel if e.kind.startswith(("MIDI", "Program")) else "—",
                                     d1, d2, e.target))
        if self.selected_id and self.tree.exists(str(self.selected_id)):
            self._tree_busy = True
            self.tree.selection_set(str(self.selected_id))
            self._tree_busy = False
        self.foot_r.config(text=f"{p.fps} fps NDF  •  {len(p.events)} cue  •  {p.duration:g}s")

    def _mark_cue_states(self):
        """Tandai cue yang sudah lewat / berikutnya pada Cue List (dipanggil 5x/detik saat play)."""
        ph = self.seq.playhead()
        tm = self.project.tmap()
        nxt = None
        for e in self.project.sorted_events():
            iid = str(e.id)
            if not self.tree.exists(iid):
                continue
            t = self.project.event_seconds(e, tm)
            tags = [e.track]
            if not e.enabled:
                tags.append("off")
            elif t < ph - 1e-3:
                tags.append("fired")
            elif nxt is None:
                nxt = e.id
                tags.append("next")
            self.tree.item(iid, tags=tuple(tags))

    def _tree_context(self, ev):
        iid = self.tree.identify_row(ev.y)
        if iid:
            self.tree.selection_set(iid)
            self.show_context(ev, int(iid), None, None, 0.0)

    def show_context(self, ev, eid, mid, lane, t):
        m = tk.Menu(self.root, tearoff=0)
        if eid is not None:
            m.add_command(label="Edit...", command=lambda: self.edit_event(eid))
            m.add_command(label="Test kirim", command=lambda: self.test_event(self.get_event(eid)))
            m.add_command(label="Aktif / nonaktif", command=self.toggle_selected)
            m.add_command(label="Duplikat", command=self.duplicate_selected)
            m.add_separator()
            m.add_command(label="Hapus", command=self.delete_selected)
        elif mid is not None:
            m.add_command(label="Ke marker", command=lambda: self.seek(self.project.tmap().beat_to_sec(self.project.markers[mid]["beat"])))
            m.add_command(label="Ganti nama...", command=lambda: self.rename_marker(mid))
            m.add_command(label="Hapus marker", command=lambda: self.delete_marker(mid))
        else:
            if lane:
                m.add_command(label=f"Cue baru di sini ({lane})", command=lambda: self.add_event_at(lane, t))
            m.add_command(label="Marker di sini", command=lambda: self.add_marker(t))
            m.add_command(label="Pindahkan playhead ke sini", command=lambda: self.seek(t))
        try:
            m.tk_popup(ev.x_root, ev.y_root)
        finally:
            m.grab_release()

    # ================================================================== MIDI / output
    def _midi_ports(self):
        try:
            return mido.get_output_names() if mido else []
        except Exception:
            return []

    def _refresh_midi_ports(self):
        self.cb_midi.configure(values=self._midi_ports())

    def _auto_connect_midi(self):
        if mido and self.project.midi_port and self.project.midi_port in self._midi_ports():
            self.connect_midi(quiet=True)
        self._update_leds()

    def connect_midi(self, quiet=False):
        if mido is None:
            messagebox.showwarning("MIDI", "Library mido/python-rtmidi belum terpasang.\nJalankan Install_Dependencies.bat.")
            return
        name = self.sv["midi_port"].get().strip()
        try:
            with self.midi_lock:
                if self.midi_out:
                    self.midi_out.close()
                self.midi_out = mido.open_output(name) if name else mido.open_output()
            self.project.midi_port = self.midi_out.name
            self.sv["midi_port"].set(self.midi_out.name)
            self.log(f"MIDI terhubung: {self.midi_out.name}")
        except Exception as ex:
            self.midi_out = None
            if not quiet:
                messagebox.showerror("MIDI", f"Gagal membuka port MIDI:\n{ex}\n\nBuat port dengan loopMIDI lebih dulu.")
            self.log(f"MIDI gagal: {ex}", "ERROR")
        self._update_leds()

    def disconnect_midi(self):
        self._release_notes()
        with self.midi_lock:
            try:
                if self.midi_out:
                    self.midi_out.close()
            except Exception:
                pass
            self.midi_out = None
        self.log("MIDI diputus.")
        self._update_leds()

    def _midi_send(self, msg):
        with self.midi_lock:
            if self.midi_out:
                self.midi_out.send(msg)
                return True
        return False

    def send_event(self, e, test=False):
        """Mengirim satu cue. Aman dari thread sequencer (tanpa Tk)."""
        tag = "TEST" if test else "CUE"
        try:
            ch = max(0, min(15, e.channel - 1))
            if e.kind == "Reference (no output)":
                self.qlog(f"[{tag}] REF   {e.label}", "CUE")
                return
            if e.kind == "Resolume REST Clip":
                threading.Thread(target=self._rest_fire, args=(e,), daemon=True).start()
                return
            if mido is None:
                self.qlog("MIDI library tidak tersedia; cue tidak terkirim.", "ERROR")
                return
            if e.kind == "MIDI Note":
                ok = self._midi_send(mido.Message("note_on", channel=ch, note=e.note, velocity=e.velocity))
                if ok:
                    self.active_notes.add((ch, e.note))
                    threading.Timer(e.gate_ms / 1000.0, self._note_off, args=(ch, e.note)).start()
                d = f"NOTE {e.note} v{e.velocity}"
            elif e.kind == "MIDI CC":
                ok = self._midi_send(mido.Message("control_change", channel=ch, control=e.cc, value=e.value))
                d = f"CC {e.cc}={e.value}"
            else:
                ok = self._midi_send(mido.Message("program_change", channel=ch, program=e.note))
                d = f"PC {e.note}"
            if ok:
                self.qlog(f"[{tag}] {e.label}  ch{e.channel}  {d}", "CUE")
            else:
                self.qlog(f"[{tag}] {e.label}: MIDI belum terhubung, tidak terkirim.", "WARN")
        except Exception as ex:
            self.qlog(f"Gagal mengirim '{e.label}': {ex}", "ERROR")

    def _note_off(self, ch, note):
        try:
            self._midi_send(mido.Message("note_off", channel=ch, note=note, velocity=0))
        except Exception:
            pass
        self.active_notes.discard((ch, note))

    def _rest_fire(self, e):
        p = self.project
        try:
            st = resolume_connect_clip(p.resolume_host, p.resolume_port, e.layer, e.clip)
            self.qlog(f"[REST] {e.label}  layer {e.layer} clip {e.clip}  → HTTP {st}", "CUE")
        except Exception as ex:
            self.qlog(f"[REST] {e.label} GAGAL: {ex}", "ERROR")

    def test_resolume(self):
        p = self.project
        import urllib.request
        try:
            with urllib.request.urlopen(f"http://{p.resolume_host}:{p.resolume_port}/api/v1/product", timeout=1.5) as r:
                self.log(f"Resolume terhubung (HTTP {r.status}).")
                messagebox.showinfo("Resolume", "Webserver Resolume merespons.", parent=self.root)
        except Exception as ex:
            self.log(f"Resolume tidak merespons: {ex}", "ERROR")
            messagebox.showerror("Resolume", f"Tidak ada respons dari {p.resolume_host}:{p.resolume_port}.\n"
                                             "Aktifkan Webserver di Resolume > Preferences > Webserver.\n\n" + str(ex), parent=self.root)

    def _release_notes(self):
        """Lepas hanya note yang sedang aktif (dipakai PAUSE/STOP/tutup)."""
        for ch, n in list(self.active_notes):
            self._note_off(ch, n)

    def panic(self, quiet=False):
        if not mido:
            return
        for ch in range(16):
            for ctl in (123, 120):
                try:
                    self._midi_send(mido.Message("control_change", channel=ch, control=ctl, value=0))
                except Exception:
                    pass
        for ch, n in list(self.active_notes):
            self._note_off(ch, n)
        if not quiet:
            self.log("PANIC: All Notes Off terkirim ke 16 channel.", "WARN")

    # ================================================================== audio devices / LTC
    def _refresh_devices(self):
        self.devices = list_output_devices()
        vals = [DEFAULT_DEVICE] + [l for _, l in self.devices]
        self.cb_music.configure(values=vals)
        self.cb_ltc.configure(values=vals)
        self.log(f"{len(self.devices)} device output audio terdeteksi.")

    def resolve_device(self, label):
        if not label or label == DEFAULT_DEVICE:
            return None
        for idx, lab in self.devices:
            if lab == label:
                return idx
        self.qlog(f"Device '{label}' tidak ditemukan, memakai default.", "WARN")
        return None

    def _make_ltc(self):
        if LTCOutput is None:
            raise RuntimeError("Modul LTC tidak tersedia (instal numpy & sounddevice).")
        fps = self.project.fps
        sr = int(self.settings["ltc_sr"])
        if sr % fps:
            self.qlog(f"Sample rate {sr} tidak habis dibagi {fps} fps; memakai 48000.", "WARN")
            sr = 48000
        dev = self.resolve_device(self.settings["ltc_device"])
        o = LTCOutput(sample_rate=sr, fps=fps, level=float(self.settings["ltc_level"]), device=dev,
                      channel=self.settings["ltc_channel"])
        o.pause_mode = self.project.ltc_pause_mode
        for ch in (2, 1):                       # validasi device sebelum show
            try:
                sd.check_output_settings(device=dev, samplerate=sr, channels=ch)
                break
            except Exception as ex:
                last = ex
        else:
            raise RuntimeError(f"Device LTC tidak bisa dibuka pada {sr} Hz: {last}")
        return o

    def toggle_ltc_test(self):
        if self.seq.state != "stopped":
            self.log("Hentikan show sebelum test LTC.", "WARN")
            return
        if self.ltc_test:
            self.ltc_test.close()
            self.ltc_test = None
            self.btn_ltc_test.config(text="TEST LTC")
            self.log("Test LTC dihentikan.")
            return
        try:
            o = self._make_ltc()
            o.start(self.project.ltc_offset_frames())
            self.ltc_test = o
            self.btn_ltc_test.config(text="STOP TEST")
            self.log(f"Test LTC: mengirim {self.project.fps} fps dari {self.project.ltc_offset}. "
                     "Cek dengan decoder / indikator SMPTE di Titan.", "WARN")
        except Exception as ex:
            messagebox.showerror("Test LTC", str(ex), parent=self.root)
            self.log(f"Test LTC gagal: {ex}", "ERROR")

    def run_ltc_selftest(self):
        if ltc_self_test is None:
            messagebox.showwarning("LTC", "Modul numpy belum terpasang.")
            return
        rows = []
        for fps in SUPPORTED_FPS:
            for sr in (48000, 44100, 96000):
                if sr % fps == 0:
                    ok, msg = ltc_self_test(fps, sr)
                    rows.append(("OK" if ok else "ERROR", f"{fps} fps @ {sr} Hz: {msg}"))
        show_report(self.root, "Self-Test Encoder LTC", rows,
                    "(encoder → decoder internal; tetap validasi sinyal fisik dengan decoder eksternal)")

    def export_ltc(self):
        if export_ltc_wav is None:
            messagebox.showwarning("LTC", "numpy belum terpasang.")
            return
        p = filedialog.asksaveasfilename(defaultextension=".wav", filetypes=[("WAV", "*.wav")],
                                         initialfile=f"LTC_{self.project.fps}fps_{self.project.ltc_offset.replace(':', '')}.wav")
        if not p:
            return
        sr = int(self.settings["ltc_sr"])
        if sr % self.project.fps:
            sr = 48000
        try:
            export_ltc_wav(p, self.project.ltc_offset_frames(), self.project.duration + 2, self.project.fps, sr,
                           float(self.settings["ltc_level"]))
            self.log(f"LTC WAV diekspor: {p}")
        except Exception as ex:
            messagebox.showerror("Ekspor LTC", str(ex))

    # ================================================================== audio file
    def import_audio(self):
        if not self.can_edit():
            return
        p = filedialog.askopenfilename(filetypes=[("Audio & Video", "*.wav *.mp3 *.ogg *.flac *.aiff *.m4a *.aac *.opus *.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.mpg *.mpeg *.ts"),
                   ("Audio", "*.wav *.mp3 *.ogg *.flac *.aiff *.m4a *.aac *.opus"),
                   ("Video (ambil suaranya)", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.mpg *.mpeg *.ts"),
                   ("Semua file", "*.*")])
        if p:
            self.push_undo()
            self.project.audio = p
            self.sv["audio"].set(p)
            self.dirty = True
            self.load_audio(p, ask_duration=True)

    def load_audio(self, path, ask_duration=False):
        if not path or not os.path.exists(path):
            self.music.env, self.music.data = None, None
            self._update_leds()
            return
        self.audio_loading = True
        self.log(f"Memuat audio: {os.path.basename(path)} ...")

        def work():
            try:
                dur = self.music.load(path)
                self.ui_q.put(("audio_ready", path, dur, ask_duration))
            except Exception as ex:
                self.ui_q.put(("audio_err", str(ex)))
        threading.Thread(target=work, daemon=True).start()

    # ================================================================== transport
    def toggle_play(self):
        if self.seq.state in ("playing", "preroll"):
            self.pause()
        else:
            self.play()

    def _effective_preroll(self, pos):
        if not self.ltc:
            return 0.0
        p = self.project
        return max(0.0, min(p.ltc_preroll, p.ltc_offset_frames() / float(p.fps) + pos))

    def play(self):
        if self.audio_loading:
            self.log("Audio masih dimuat, tunggu sebentar.", "WARN")
            return
        if self.ltc_test:
            self.toggle_ltc_test()
        if self.seq.state == "paused":
            self.seq.play(0)
            return
        if self.seq.state != "stopped":
            return
        p = self.project
        if p.audio and self.music.data is None and os.path.exists(p.audio):
            self.log("Audio belum termuat.", "WARN")
        if self.ltc:
            self.ltc.close()
            self.ltc = None
        self.ltc_error = False
        if p.ltc_enabled:
            try:
                self.ltc = self._make_ltc()
            except Exception as ex:
                self.ltc_error = True
                self.log(f"LTC tidak siap: {ex}", "ERROR")
                if not messagebox.askyesno("LTC tidak siap", f"{ex}\n\nLanjutkan PLAY tanpa LTC?", parent=self.root):
                    return
        pos = self.seq.start_pos
        self.seq.play(pos, self._effective_preroll(pos))

    def pause(self):
        self.seq.pause()

    def stop(self):
        self.seq.stop(0.0)
        self._finish_stop()

    def zero(self):
        self.seek(0.0)

    def seek(self, t):
        t = max(0.0, min(float(t), self.project.duration))
        self.seq.seek(t)
        if self.seq.state == "stopped":
            self.seq.rebuild_queue(t)
        self.timeline.update_playhead()
        self._update_clock()

    def _finish_stop(self):
        self.timeline.update_playhead()
        self._update_clock()
        self._mark_cue_states()

    # ----- Sequencer IO callbacks (boleh dipanggil dari thread sequencer; tanpa Tk) -----
    def fire(self, e):
        self.send_event(e)

    def on_play(self, start, pre):
        p = self.project
        self.qlog(f"PLAY dari {seconds_to_tc(start, p.fps)}" + (f"  (pre-roll {pre:.1f}s)" if pre > 0 else ""), "INFO")
        if self.ltc:
            try:
                frame = p.ltc_offset_frames() + int(round((start - pre) * p.fps))
                self.ltc.start(frame)
                self.qlog(f"LTC mulai: {frames_to_tc(frame, p.fps)}  ({p.fps} fps, {self.ltc.sr} Hz, {self.settings['ltc_channel']})")
            except Exception as ex:
                self.ltc_error = True
                self.qlog(f"LTC GAGAL start: {ex}", "ERROR")

    def on_audio_start(self, pos):
        if self.music.data is not None:
            try:
                dev = self.resolve_device(self.settings["music_device"])
                self.music.start(pos + self.project.audio_offset_ms / 1000.0, dev, self.settings["music_volume"])
            except Exception as ex:
                self.qlog(f"Audio gagal start: {ex}", "ERROR")

    def on_pause(self):
        self.music.pause()
        if self.ltc:
            self.ltc.pause(self.project.ltc_pause_mode)
        self._release_notes()
        self.qlog("PAUSE")

    def on_resume(self, pos):
        if self.music.stream:
            self.music.resume()
        elif self.music.data is not None and self.seq.state == "playing":
            self.on_audio_start(pos)
        if self.ltc:
            self.ltc.resume()
        self.qlog("RESUME")

    def on_seek(self, pos):
        p = self.project
        if self.music.stream:
            self.music.seek(pos + p.audio_offset_ms / 1000.0)
        if self.ltc and self.ltc.running:
            self.ltc.seek(p.ltc_offset_frames() + int(round(pos * p.fps)))

    def on_stop(self):
        self.music.stop()
        if self.ltc and self.ltc.running:
            p = self.project
            self.ltc.stop_at(p.ltc_offset_frames() + int((p.duration + 1) * p.fps), p.ltc_hold_frames)
        self._release_notes()
        self.qlog("STOP")

    def on_end(self):
        self.ui_q.put(("ended",))

    # ================================================================== periodic
    def _drain_q(self):
        try:
            while True:
                m = self.ui_q.get_nowait()
                k = m[0]
                if k == "log":
                    self.log(m[2], m[1])
                elif k == "ended":
                    self.log("Show selesai.")
                    self._finish_stop()
                elif k == "audio_ready":
                    self.audio_loading = False
                    _, path, dur, ask = m
                    self.log(f"Audio dimuat: {os.path.basename(path)}  ({dur:.1f}s, {self.music.sr} Hz)")
                    if ask and abs(dur - self.project.duration) > 1:
                        if messagebox.askyesno("Durasi", f"Samakan durasi show dengan audio ({dur:.0f} detik)?", parent=self.root):
                            self.project.duration = math.ceil(dur)
                            self.sv["duration"].set(f"{self.project.duration:g}")
                    self.timeline.draw()
                    self._update_leds()
                elif k == "beat_result":
                    self.analyzing = False
                    r = m[1]
                    self.log(f"Analisis selesai: {r['bpm']:g} BPM, beat 1 @ {r['offset']:.3f}s, {len(r['sections'])} section.")
                    BeatResultDialog(self.root, r, self.project, self._apply_beat)
                elif k == "beat_err":
                    self.analyzing = False
                    self.log(f"Analisis gagal: {m[1]}", "ERROR")
                    messagebox.showerror("Auto Beat Map", m[1], parent=self.root)
                elif k == "audio_err":
                    self.audio_loading = False
                    self.log(f"Audio gagal dimuat: {m[1]}", "ERROR")
                    messagebox.showerror("Audio", m[1], parent=self.root)
                    self._update_leds()
        except queue.Empty:
            pass

    def _update_clock(self):
        p = self.project
        ph = self.seq.playhead()
        fr = int(ph * p.fps + 1e-6)
        self.tc_label.config(text=frames_to_tc(fr, p.fps))
        b = p.tmap().sec_to_beat(ph) - 1
        bpb = p.beats_per_bar()
        self.beat_label.config(text=f"BAR {int(b // bpb) + 1} · BEAT {int(b % bpb) + 1}")

    def _update_leds(self):
        p = self.project
        pl = lambda w, col, txt: w.config(fg=col, text="● " + txt)
        if self.music.data is not None:
            d = int(self.music.duration)
            pl(self.led_audio, C["ok"], f"AUDIO {d // 60}:{d % 60:02d}")
        else:
            pl(self.led_audio, C["red"] if p.audio and not self.audio_loading else C["dim"], "AUDIO …" if self.audio_loading else "AUDIO —")
        pl(self.led_midi, C["ok"] if self.midi_out else C["dim"],
           f"MIDI {self.midi_out.name[:14]}" if self.midi_out else "MIDI —")
        if self.ltc_error:
            col, txt = C["red"], "LTC ERROR"
        elif self.ltc and self.ltc.running and not self.ltc.paused:
            col, txt = C["ok"], f"LTC {p.fps} fps TX"
        elif self.ltc and self.ltc.running:
            col, txt = C["amber"], "LTC PAUSE"
        elif p.ltc_enabled:
            col, txt = C["amber"], f"LTC {p.fps} fps · siap"
        else:
            col, txt = C["dim"], "LTC OFF"
        pl(self.led_ltc, col, txt)
        errs, warns = self._readiness()
        if errs:
            pl(self.led_ready, C["red"], f"{len(errs)} MASALAH")
        elif warns:
            pl(self.led_ready, C["amber"], f"{len(warns)} CEK")
        else:
            pl(self.led_ready, C["ok"], "SIAP")
        lines = [f"✗ {m}" for m in errs] + [f"! {m}" for m in warns]
        self._ready_tip = "\n".join(lines[:6]) + ("\n\nKlik untuk Preflight Check (F5)" if lines else "Semua pemeriksaan cepat lolos.\nKlik untuk Preflight lengkap (F5)")

    def _update_nextstrip(self):
        q, ph, st = self.seq.queue, self.seq.playhead(), self.seq.state
        p = self.project
        tm = p.tmap()
        cur = None
        for m in sorted(p.markers, key=lambda m: m["beat"]):
            if tm.beat_to_sec(m["beat"]) <= ph + 1e-3:
                cur = m["name"]
        self.sect_label.config(text=f"SECTION  {cur}" if cur else "")
        times = [x[0] for x in q]
        i = bisect.bisect_left(times, ph - 1e-4)
        if i >= len(q):
            self.next_name.config(text="— tidak ada cue berikutnya" if q else "— belum ada cue aktif")
            self.next_in.config(text="")
            self.next_bar["value"] = 0
            return
        t, _id, e = q[i]
        rem = max(0.0, t - ph)
        prev = times[i - 1] if i > 0 else 0.0
        self.next_name.config(text=e.label[:28])
        if st == "stopped":
            self.next_in.config(text=seconds_to_tc(t, p.fps), fg=C["muted"])
            self.next_bar["value"] = 0
        else:
            self.next_in.config(text=f"T-{rem:5.1f}s", fg=C["amber"] if rem < 3 else C["accent"])
            self.next_bar["value"] = 100 * (1 - min(1.0, rem / max(0.5, t - prev)))

    def _tick(self):
        try:
            self._tick_inner()
        except Exception as ex:
            self.log(f"tick error: {ex}", "ERROR")
        self.root.after(33, self._tick)

    def _tick_inner(self):
        self._tick_n += 1
        self._drain_q()
        st = self.seq.state
        self._update_clock()
        if st != self._last_state:
            self._on_state_change(st)
        ph = self.seq.playhead()
        if st in ("playing", "preroll") and self.follow_var.get():
            tv = self.timeline
            if ph > tv.view_t0 + tv.visible_seconds() - 1 or ph < tv.view_t0:
                tv.ensure_visible(ph)
        self.timeline.update_playhead()
        # status LTC & meter
        if self.ltc and self.ltc.running:
            self.ltc_label.config(text=f"LTC  {frames_to_tc(self.ltc.current_frame(), self.project.fps)}",
                                  fg=C["ok"] if not self.ltc.paused else C["amber"])
        elif self.ltc_test and self.ltc_test.running:
            self.ltc_label.config(text=f"LTC TEST  {frames_to_tc(self.ltc_test.current_frame(), self.project.fps)}", fg=C["amber"])
        else:
            self.ltc_label.config(text="LTC  ——", fg=C["dim"])
        if self.ltc and self.ltc.finished.is_set():
            self.ltc.close()
            self.ltc = None
        lvl = self.music.level if self.music.playing else 0.0
        self.meter["value"] = max(lvl * 100, self.meter["value"] * 0.85)
        if self._tick_n % 3 == 0:
            self._update_nextstrip()
        if self._tick_n % 6 == 0:
            self._update_leds()
            self._update_upnext()
            if st in ("playing", "preroll"):
                self._mark_cue_states()
            if st == "preroll":
                self.state_label.config(text=f"PRE-ROLL  {self.seq.preroll_left():.1f}s", fg=C["amber"])
            elif self._stop_armed and time.time() - self._stop_armed > 2.0:
                self._stop_armed = 0.0
                self._on_state_change(st)

    def _on_state_change(self, st):
        self._last_state = st
        txt = {"stopped": ("STOPPED", C["muted"]), "playing": ("● PLAYING", C["ok"]),
               "paused": ("❚❚ PAUSED", C["amber"]), "preroll": ("PRE-ROLL", C["amber"])}[st]
        self.state_label.config(text=txt[0], fg=txt[1])
        self.btn_play.config(text="❚❚  PAUSE" if st in ("playing", "preroll") else "▶  PLAY")
        if st == "stopped":
            self.refresh_tree()
        self._update_leds()

    def _update_upnext(self):
        q = self.seq.queue
        if not q:
            self.upnext.config(text="—")
            return
        ph = self.seq.playhead()
        times = [x[0] for x in q]
        i = bisect.bisect_left(times, ph - 1e-4)
        lines = []
        for t, _id, e in q[i:i + 6]:
            lines.append(f"{seconds_to_tc(t, self.project.fps)}  T-{max(0.0, t - ph):5.1f}s\n  {e.label[:26]}")
        self.upnext.config(text="\n".join(lines) if lines else "— (akhir cue)")

    # ================================================================== files
    def _confirm_discard(self):
        if not self.dirty:
            return True
        r = messagebox.askyesnocancel("Perubahan belum disimpan", "Simpan perubahan project?", parent=self.root)
        if r is None:
            return False
        if r:
            return self.save_project()
        return True

    def _load_project(self, proj, path):
        self.stop()
        self.project = proj
        self.seq.project = proj
        self.path = path
        self.dirty = False
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.selected_id = None
        self.music.stop()
        self.music.env, self.music.data = None, None
        self._load_vars_from_project()
        self.seq.start_pos = 0.0
        self.seq.rebuild_queue(0.0)
        self.refresh_tree()
        self.timeline.fit()
        self._inspector()
        if proj.audio:
            self.load_audio(proj.audio)
        self._auto_connect_midi()

    def new_project(self):
        if not self._confirm_discard():
            return
        self._load_project(Project(name="Untitled Show"), None)
        self.log("Project baru.")

    def open_project(self, path=None):
        if not self._confirm_discard():
            return
        path = path or filedialog.askopenfilename(filetypes=[("PJ Show Project", f"*{FILE_EXT}"), ("JSON", "*.json")])
        if not path:
            return
        try:
            proj = Project.load(path)
        except Exception as ex:
            messagebox.showerror("Buka project", f"File tidak dapat dibaca:\n{ex}", parent=self.root)
            return
        self._load_project(proj, path)
        self.settings.add_recent(path)
        self._rebuild_recent()
        self.log(f"Dibuka: {path}")

    def save_project(self, save_as=False):
        if save_as or not self.path:
            p = filedialog.asksaveasfilename(defaultextension=FILE_EXT, filetypes=[("PJ Show Project", f"*{FILE_EXT}")],
                                             initialfile=f"{self.project.name}{FILE_EXT}")
            if not p:
                return False
            self.path = p
        try:
            self.project.tempo = self.project.tempo_map[0]["bpm"]
            self.project.save(self.path)
        except Exception as ex:
            messagebox.showerror("Simpan", str(ex), parent=self.root)
            return False
        self.dirty = False
        self._title()
        self.settings.add_recent(self.path)
        self._rebuild_recent()
        self.log(f"Tersimpan: {self.path}")
        return True

    def export_csv(self):
        p = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not p:
            return
        pr = self.project
        tm = pr.tmap()
        with open(p, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["Timecode", "Detik", "Bar.Beat", "Track", "Cue", "Tipe", "Channel", "Note/Program", "Velocity", "Gate_ms",
                        "CC", "Value", "Layer", "Clip", "Target", "Aktif", "Catatan"])
            for e in pr.sorted_events():
                t = pr.event_seconds(e, tm)
                b = tm.sec_to_beat(t) - 1
                bpb = pr.beats_per_bar()
                w.writerow([seconds_to_tc(t, pr.fps), f"{t:.3f}", f"{int(b // bpb) + 1}.{int(b % bpb) + 1}", e.track, e.label,
                            e.kind, e.channel, e.note, e.velocity, e.gate_ms, e.cc, e.value, e.layer, e.clip, e.target,
                            "Y" if e.enabled else "N", e.notes])
        self.log(f"CSV diekspor: {p}")

    # ----- autosave / recovery
    def _autosave(self):
        try:
            if self.dirty:
                self.project.save(settings_path() / f"autosave{FILE_EXT}")
        except Exception:
            pass
        self.root.after(60000, self._autosave)

    def _offer_recovery(self):
        a = settings_path() / f"autosave{FILE_EXT}"
        if a.exists():
            if messagebox.askyesno("Pemulihan", "Ditemukan autosave dari sesi sebelumnya (mungkin aplikasi tertutup tak normal).\n"
                                                "Pulihkan?", parent=self.root):
                try:
                    self._load_project(Project.load(a), None)
                    self.dirty = True
                    self._title()
                    self.log("Autosave dipulihkan. Simpan project dengan nama baru.", "WARN")
                except Exception as ex:
                    self.log(f"Autosave rusak: {ex}", "ERROR")
            try:
                a.unlink()
            except Exception:
                pass

    # ================================================================== preflight
    def run_preflight(self):
        p = self.project
        self._preflight_done = True
        self.timeline.draw()
        rows = []
        rows.append(("OK" if sd else "ERROR", "sounddevice / PortAudio " + ("tersedia" if sd else "TIDAK tersedia")))
        rows.append(("OK" if mido else "WARN", "mido / python-rtmidi " + ("tersedia" if mido else "tidak tersedia (MIDI nonaktif)")))
        rows.append(("OK" if self.midi_out else "WARN", f"Port MIDI: {self.midi_out.name}" if self.midi_out else "Port MIDI belum terhubung"))
        needs_midi = any(e.kind in ("MIDI Note", "MIDI CC", "Program Change") and e.enabled for e in p.events)
        if needs_midi and not self.midi_out:
            rows.append(("ERROR", "Ada cue MIDI aktif tetapi MIDI belum terhubung."))
        if p.audio:
            rows.append(("OK" if self.music.data is not None else "ERROR",
                         f"Audio: {os.path.basename(p.audio)}" + (f" ({self.music.duration:.1f}s)" if self.music.data is not None else " belum termuat")))
            if self.music.data is not None and self.music.duration > p.duration + 1:
                rows.append(("WARN", f"Audio ({self.music.duration:.0f}s) lebih panjang dari durasi show ({p.duration:g}s)."))
        if p.ltc_enabled:
            try:
                o = self._make_ltc()
                rows.append(("OK", f"Device LTC dapat dibuka ({o.sr} Hz, channel {self.settings['ltc_channel']})."))
            except Exception as ex:
                rows.append(("ERROR", f"LTC: {ex}"))
            if ltc_self_test:
                ok, msg = ltc_self_test(p.fps, 48000 if 48000 % p.fps == 0 else 44100)
                rows.append(("OK" if ok else "ERROR", f"Encoder LTC: {msg}"))
            lvl = float(self.settings["ltc_level"])
            if lvl > 0.9:
                rows.append(("WARN", f"Level LTC {lvl:.2f} tinggi; risiko clipping di SMPTE IN."))
            rows.append(("INFO", f"LTC {p.ltc_offset} → {frames_to_tc(p.ltc_offset_frames() + int(p.duration * p.fps), p.fps)} "
                                 f"@ {p.fps} fps. Samakan Start/End Timeline Titan."))
        else:
            rows.append(("INFO", "LTC dinonaktifkan."))
        rows += p.validate()
        rows.append(("INFO", f"{len(p.events)} cue, {len(p.markers)} marker, durasi {p.duration:g}s."))
        show_report(self.root, "Preflight Check", rows)

    # ================================================================== shutdown
    def on_close(self):
        if not self._confirm_discard():
            return
        try:
            self.seq.shutdown()
            self.stop()
            self._release_notes()
            for o in (self.ltc, self.ltc_test):
                if o:
                    o.close()
            self.music.stop()
            with self.midi_lock:
                if self.midi_out:
                    self.midi_out.close()
            self.settings["geometry"] = self.root.geometry().split("+")[0]
            self.settings.save()
            a = settings_path() / f"autosave{FILE_EXT}"
            if a.exists():
                a.unlink()
        except Exception:
            pass
        self.root.destroy()


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
