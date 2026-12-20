"""Kanvas timeline: ruler hybrid (bar/beat + timecode), waveform, lane, marker, drag & snap."""
import math
import tkinter as tk
from tkinter import ttk

from showcore import TRACKS, frames_to_tc
from ui_theme import C, TRACK_COLORS

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None

LEFT = 150
RULER_H = 46
MARK_H = 26
LANE_H = {"AUDIO": 92}
DEFAULT_LANE_H = 60
STEPS = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200]


class TimelineView:
    def __init__(self, parent, app):
        self.app = app
        self.pps = 12.0
        self.view_t0 = 0.0
        self.hits, self.mhits = [], []
        self.lanes = []
        self.drag = None
        self.scrub = False
        self._ph = []
        self._hv = None
        self.lane_btns = []
        self.frame = ttk.Frame(parent)
        self.canvas = tk.Canvas(self.frame, bg=C["bg"], highlightthickness=0, height=420)
        self.hsb = ttk.Scrollbar(self.frame, orient="horizontal", command=self._xview)
        self.canvas.pack(fill="both", expand=True)
        self.hsb.pack(fill="x")
        c = self.canvas
        c.bind("<Configure>", lambda e: self.draw())
        c.bind("<ButtonPress-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<ButtonRelease-1>", self.on_release)
        c.bind("<Double-Button-1>", self.on_double)
        c.bind("<Button-3>", self.on_context)
        c.bind("<Motion>", self.on_motion)
        c.bind("<Leave>", self.on_leave)
        c.bind("<MouseWheel>", self.on_wheel)
        c.bind("<Button-4>", lambda e: self.on_wheel(e, 120))
        c.bind("<Button-5>", lambda e: self.on_wheel(e, -120))

    # ---------------------------------------------------------------- geometry
    def x_of(self, t):
        return LEFT + (t - self.view_t0) * self.pps

    def t_of(self, x):
        return self.view_t0 + (x - LEFT) / self.pps

    def width(self):
        return max(self.canvas.winfo_width(), 400)

    def height(self):
        return max(self.canvas.winfo_height(), 260)

    def visible_seconds(self):
        return (self.width() - LEFT) / self.pps

    def total_seconds(self):
        return max(self.app.project.duration + 20, self.view_t0 + self.visible_seconds())

    def layout(self):
        y = RULER_H + MARK_H
        self.lanes = []
        for name in TRACKS:
            h = LANE_H.get(name, DEFAULT_LANE_H)
            self.lanes.append((name, y, y + h))
            y += h
        return y

    def lane_at(self, y):
        for name, y0, y1 in self.lanes:
            if y0 <= y < y1:
                return name
        return None

    # ---------------------------------------------------------------- zoom / scroll
    def set_zoom(self, factor, anchor_x=None):
        ax = LEFT + 60 if anchor_x is None else anchor_x
        t = self.t_of(ax)
        self.pps = max(1.0, min(400.0, self.pps * factor))
        self.view_t0 = max(0.0, t - (ax - LEFT) / self.pps)
        self.draw()

    def fit(self):
        self.pps = max(1.0, (self.width() - LEFT - 30) / max(10.0, self.app.project.duration))
        self.view_t0 = 0.0
        self.draw()

    def ensure_visible(self, t):
        if t < self.view_t0 or t > self.view_t0 + self.visible_seconds() - 1:
            self.view_t0 = max(0.0, t - self.visible_seconds() * 0.1)
            self.draw()

    def _xview(self, *args):
        total = self.total_seconds()
        vis = self.visible_seconds()
        if args[0] == "moveto":
            self.view_t0 = max(0.0, float(args[1]) * total)
        elif args[0] == "scroll":
            n = int(args[1])
            self.view_t0 = max(0.0, self.view_t0 + n * (vis * (0.9 if args[2] == "pages" else 0.1)))
        self.draw()

    def on_wheel(self, e, delta=None):
        d = delta if delta is not None else e.delta
        if e.state & 0x0004:                           # Ctrl = zoom
            self.set_zoom(1.15 if d > 0 else 1 / 1.15, e.x)
        else:
            self.view_t0 = max(0.0, self.view_t0 - (d / 120.0) * self.visible_seconds() * 0.08)
            self.draw()

    # ---------------------------------------------------------------- snapping
    def snap(self, t):
        app = self.app
        t = max(0.0, t)
        mode = app.snap_var.get()
        tm = app.project.tmap()
        fps = app.project.fps
        if mode == "Frame":
            return round(t * fps) / float(fps)
        if mode in ("Beat", "Bar"):
            b = tm.sec_to_beat(t) - 1
            unit = app.project.beats_per_bar() if mode == "Bar" else 1
            b = round(b / unit) * unit
            return tm.beat_to_sec(1 + max(0, b))
        return t

    # ---------------------------------------------------------------- drawing
    def draw(self):
        app = self.app
        c = self.canvas
        c.delete("all")
        self.hits, self.mhits, self._ph, self.lane_btns = [], [], [], []
        w, h = self.width(), self.height()
        bottom = self.layout()
        tm = app.project.tmap()
        fps = app.project.fps
        bpb = app.project.beats_per_bar()
        vis = self.visible_seconds()
        t0, t1 = self.view_t0, self.view_t0 + vis

        # lane background
        for i, (name, y0, y1) in enumerate(self.lanes):
            c.create_rectangle(LEFT, y0, w, y1, fill=C["lane_a"] if i % 2 == 0 else C["lane_b"], outline="")
            c.create_line(LEFT, y1, w, y1, fill=C["line"])
        c.create_rectangle(LEFT, bottom, w, h, fill=C["bg"], outline="")

        # grid (bar & beat)
        b0 = max(0, int((tm.sec_to_beat(t0) - 1) // bpb))
        bar_px = bpb * 60.0 / tm.bpm_at_beat(1 + b0 * bpb) * self.pps
        nth = max(1, int(math.ceil(40.0 / max(bar_px, 1))))
        k = b0
        ticks = []
        while k < b0 + 4000:
            bt = tm.beat_to_sec(1 + k * bpb)
            if bt > t1:
                break
            x = self.x_of(bt)
            if x >= LEFT:
                ticks.append((k, x))
                if k % nth == 0:
                    c.create_line(x, RULER_H, x, bottom, fill="#2a2417")
                if bar_px >= 150:                           # garis beat
                    for j in range(1, bpb):
                        bx = self.x_of(tm.beat_to_sec(1 + k * bpb + j))
                        c.create_line(bx, RULER_H + MARK_H, bx, bottom, fill="#1a160d")
            k += 1

        # waveform
        wl = next((l for l in self.lanes if l[0] == "AUDIO"), None)
        env = app.music.env
        if wl and env is not None and np is not None and len(env):
            _, y0, y1 = wl
            mid, amp = (y0 + y1) / 2.0, (y1 - y0) / 2.0 - 8
            cols = int(w - LEFT)
            if cols > 2:
                idx = ((t0 + np.arange(cols + 1) / self.pps) * 100.0).astype(np.int64)
                idx = np.clip(idx, 0, len(env) - 1)
                mx = np.maximum.reduceat(env, idx[:-1])
                mx[-1] = env[idx[-2]:max(idx[-1], idx[-2]) + 1].max()   # reduceat kolom terakhir = sampai ujung array
                valid = (t0 + np.arange(cols) / self.pps) <= len(env) / 100.0
                top, bot = [], []
                for i in range(cols):
                    if not valid[i]:
                        break
                    a = float(mx[i]) * amp
                    top += [LEFT + i, mid - a]
                    bot = [LEFT + i, mid + a] + bot
                if len(top) >= 4:
                    c.create_polygon(top + bot, fill="#8f7424", outline="")
            c.create_line(LEFT, mid, w, mid, fill="#5a4a17")
        if wl and tm.points:
            _, ay0, ay1 = wl
            beat_px = 60.0 / tm.bpm_at_beat(1) * self.pps
            if beat_px >= 5:
                j = max(0, int(tm.sec_to_beat(t0)) - 2)
                while j < max(0, int(tm.sec_to_beat(t1)) + 2) and j < 20000:
                    bx = self.x_of(tm.beat_to_sec(1 + j))
                    if LEFT <= bx <= w:
                        down = j % bpb == 0
                        c.create_line(bx, ay1 - (24 if down else 10), bx, ay1, fill=C["gold_l"] if down else "#6e5a22",
                                      width=2 if down else 1)
                    j += 1

        # event blok
        for name, y0, y1 in self.lanes:
            row_end = [-1e9, -1e9]
            evs = sorted((e for e in app.project.events if e.track == name),
                         key=lambda e: (app.project.event_seconds(e, tm), e.id))
            for e in evs:
                t = app.project.event_seconds(e, tm)
                x = self.x_of(t)
                bw = max(56, min(170, 7 * len(e.label) + 22))
                if x + bw < LEFT or x > w:
                    # tetap hitung baris agar tidak melompat saat scroll
                    pass
                r = 0 if row_end[0] <= x else 1
                row_end[r] = max(row_end[r], x + bw + 3)
                rh = (y1 - y0 - 8) / 2.0 if name != "AUDIO" else 24
                ry = y0 + 4 + r * rh if name != "AUDIO" else y0 + 6 + r * 28
                if x + bw < LEFT or x > w:
                    continue
                col = TRACK_COLORS.get(name, C["violet"])
                sel = e.id == app.selected_id
                fill = col if e.enabled else C["panel3"]
                c.create_rectangle(x, ry, x + bw, ry + rh - 3, fill=fill,
                                   outline="#ffffff" if sel else ("" if e.enabled else C["dim"]),
                                   width=2 if sel else 1, dash=(3, 2) if e.kind.startswith("Reference") else ())
                c.create_text(x + 6, ry + (rh - 3) / 2, text=e.label, anchor="w",
                              fill="#ffffff" if e.enabled else C["muted"], font=("Segoe UI", 8, "bold"))
                self.hits.append((x, ry, x + bw, ry + rh - 3, e.id))

        # ruler
        c.create_rectangle(LEFT, 0, w, RULER_H, fill=C["ruler"], outline="")
        c.create_line(LEFT, RULER_H, w, RULER_H, fill=C["line"])
        mode = app.ruler_var.get()
        if mode in ("Hybrid", "Bars / Beats"):
            for k, x in ticks:
                if k % nth == 0:
                    c.create_line(x, 2, x, 22 if mode == "Hybrid" else RULER_H, fill=C["muted"])
                    c.create_text(x + 3, 10, text=str(k + 1), anchor="w", fill=C["muted"], font=("Segoe UI", 8))
        if mode in ("Hybrid", "Timecode"):
            step = next((s for s in STEPS if s * self.pps >= 82), STEPS[-1])
            t = math.floor(t0 / step) * step
            ytop = 24 if mode == "Hybrid" else 4
            while t <= t1 + step:
                x = self.x_of(t)
                if x >= LEFT:
                    c.create_line(x, ytop, x, RULER_H, fill=C["accent_d"])
                    c.create_text(x + 3, ytop + 10, text=frames_to_tc(int(round(t * fps)), fps), anchor="w",
                                  fill=C["accent"], font=("Consolas", 8))
                t += step

        # marker lane
        my = RULER_H
        c.create_rectangle(LEFT, my, w, my + MARK_H, fill=C["ruler"], outline="")
        for i, m in enumerate(app.project.markers):
            x = self.x_of(tm.beat_to_sec(m["beat"]))
            if x < LEFT - 4 or x > w:
                continue
            c.create_polygon(x, my + 4, x + 10, my + 4, x + 10, my + 14, x, my + MARK_H - 3, fill=C["gold_l"], outline="")
            c.create_line(x, my + MARK_H, x, bottom, fill="#6b4f1b", dash=(3, 4))
            c.create_text(x + 14, my + 11, text=m["name"], anchor="w", fill=C["gold_l"], font=("Segoe UI", 8, "bold"))
            self.mhits.append((x - 4, my, x + 14 + 7 * len(m["name"]), my + MARK_H, i))

        # akhir show
        xe = self.x_of(app.project.duration)
        if LEFT <= xe <= w:
            c.create_line(xe, RULER_H, xe, bottom, fill=C["red"], width=2)
            c.create_text(xe - 4, bottom + 10, text="END", anchor="e", fill=C["red"], font=("Segoe UI", 8, "bold"))

        # lane di-mute
        muted = app.project.muted_tracks
        for name, y0, y1 in self.lanes:
            if name in muted:
                c.create_rectangle(LEFT, y0, w, y1, fill=C["bg"], stipple="gray50", outline="")
                c.create_text(LEFT + 10, y1 - 9, text="MUTED  -  cue tidak dikirim", anchor="w", fill=C["amber"],
                              font=("Segoe UI", 9, "bold"))

        # panduan awal bila belum ada cue
        if not app.project.events:
            steps = app.setup_steps()
            cw, chh = 400, 58 + 26 * len(steps)
            top = RULER_H + MARK_H
            cx = LEFT + max(10, (w - LEFT - cw) / 2)
            cy = top + max(8, (bottom - top - chh) / 2)
            c.create_rectangle(cx, cy, cx + cw, cy + chh, fill=C["panel"], outline=C["line"])
            c.create_text(cx + 18, cy + 24, text="Mulai menyusun show", anchor="w", fill=C["text"], font=("Segoe UI", 12, "bold"))
            for i, (done, txt) in enumerate(steps):
                y = cy + 54 + i * 26
                c.create_text(cx + 20, y, text="✓" if done else "○", anchor="w", fill=C["ok"] if done else C["dim"],
                              font=("Segoe UI", 11, "bold"))
                c.create_text(cx + 46, y, text=f"{i + 1}. {txt}", anchor="w", fill=C["muted"] if done else C["text"],
                              font=("Segoe UI", 10))

        # kolom nama lane
        c.create_rectangle(0, 0, LEFT, h, fill=C["panel"], outline="")
        c.create_text(12, 14, text="RULER", anchor="w", fill=C["dim"], font=("Segoe UI", 8, "bold"))
        c.create_text(12, RULER_H + MARK_H / 2, text="MARKERS", anchor="w", fill=C["gold_l"], font=("Segoe UI", 8, "bold"))
        for name, y0, y1 in self.lanes:
            col = TRACK_COLORS.get(name, C["violet"])
            c.create_rectangle(0, y0, 5, y1, fill=col, outline="")
            c.create_line(0, y1, LEFT, y1, fill=C["line"])
            is_m = name in muted
            c.create_text(14, (y0 + y1) / 2, text=name, anchor="w", fill=C["dim"] if is_m else C["text"], font=("Segoe UI", 9, "bold"))
            bx0, by0 = LEFT - 30, (y0 + y1) / 2 - 10
            c.create_rectangle(bx0, by0, bx0 + 22, by0 + 20, fill=C["gold_l"] if is_m else C["panel3"], outline="")
            c.create_text(bx0 + 11, by0 + 10, text="M", fill="#1a1204" if is_m else C["muted"], font=("Segoe UI", 9, "bold"))
            self.lane_btns.append((bx0, by0, bx0 + 22, by0 + 20, name))
        c.create_line(LEFT, 0, LEFT, h, fill=C["line"])

        self._hv = c.create_line(-5, 0, -5, 0, fill="#8f7424", dash=(2, 3))
        # playhead
        self._ph = [c.create_line(0, 0, 0, 0, fill=C["red"], width=2),
                    c.create_polygon(0, 0, 0, 0, 0, 0, fill=C["red"], outline="")]
        self.update_playhead()
        total = self.total_seconds()
        self.hsb.set(self.view_t0 / total, min(1.0, (self.view_t0 + vis) / total))

    def update_playhead(self):
        if not self._ph:
            return
        x = self.x_of(self.app.seq.playhead())
        vis = LEFT <= x <= self.width()
        bottom = self.lanes[-1][2] if self.lanes else self.height()
        if vis:
            self.canvas.coords(self._ph[0], x, 4, x, bottom)
            self.canvas.coords(self._ph[1], x - 6, 2, x + 6, 2, x, 12)
        else:
            self.canvas.coords(self._ph[0], -10, 0, -10, 0)
            self.canvas.coords(self._ph[1], -10, 0, -10, 0, -10, 0)

    # ---------------------------------------------------------------- hit test
    def hit_event(self, x, y):
        for x0, y0, x1, y1, i in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i
        return None

    def hit_marker(self, x, y):
        for x0, y0, x1, y1, i in self.mhits:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i
        return None

    # ---------------------------------------------------------------- mouse
    def on_press(self, e):
        app = self.app
        self.canvas.focus_set()
        self.drag, self.scrub = None, False
        if e.x < LEFT:
            for x0, y0, x1, y1, name in self.lane_btns:
                if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                    app.toggle_mute(name)
            return
        if e.y < RULER_H:
            self.scrub = True
            app.seek(self.t_of(e.x))
            return
        if e.y < RULER_H + MARK_H:
            mi = self.hit_marker(e.x, e.y)
            if mi is not None:
                if app.can_edit():
                    self.drag = {"kind": "marker", "i": mi, "snap": app.project.snapshot(), "moved": False}
            else:
                self.scrub = True
                app.seek(self.t_of(e.x))
            return
        ei = self.hit_event(e.x, e.y)
        app.select_event(ei)
        if ei is not None and app.can_edit(quiet=True):
            ev = app.get_event(ei)
            t = app.project.event_seconds(ev)
            self.drag = {"kind": "event", "id": ei, "off": self.t_of(e.x) - t, "snap": app.project.snapshot(),
                         "moved": False}

    def on_drag(self, e):
        app = self.app
        if self.scrub:
            app.seek(max(0.0, self.t_of(max(e.x, LEFT))))
            return
        d = self.drag
        if not d:
            return
        # auto-scroll di tepi
        if e.x > self.width() - 20:
            self.view_t0 += 0.5
        elif e.x < LEFT + 20 and self.view_t0 > 0:
            self.view_t0 = max(0.0, self.view_t0 - 0.5)
        tm = app.project.tmap()
        fps = app.project.fps
        if d["kind"] == "event":
            ev = app.get_event(d["id"])
            if ev is None:
                return
            t = self.snap(self.t_of(e.x) - d["off"])
            if ev.mode == "timecode":
                tc = frames_to_tc(int(round(t * fps)), fps)
                if tc != ev.tc:
                    ev.tc, d["moved"] = tc, True
            else:
                b = round(max(1.0, tm.sec_to_beat(t)), 4)
                if abs(b - ev.beat) > 1e-9:
                    ev.beat, d["moved"] = b, True
        else:
            m = app.project.markers[d["i"]]
            t = self.snap(self.t_of(e.x))
            b = round(max(1.0, tm.sec_to_beat(t)), 4)
            if abs(b - m["beat"]) > 1e-9:
                m["beat"], d["moved"] = b, True
        if d["moved"]:
            self.draw()

    def on_release(self, e):
        d, self.drag, self.scrub = self.drag, None, False
        if d and d["moved"]:
            self.app.commit_drag(d["snap"])

    def on_double(self, e):
        app = self.app
        if e.x < LEFT or e.y < RULER_H + MARK_H:
            if e.x >= LEFT and RULER_H <= e.y < RULER_H + MARK_H:
                app.add_marker(self.snap(self.t_of(e.x)))
            return
        ei = self.hit_event(e.x, e.y)
        if ei is not None:
            app.edit_event(ei)
        else:
            lane = self.lane_at(e.y)
            if lane:
                app.add_event_at(lane, self.snap(self.t_of(e.x)))

    def on_motion(self, e):
        if e.x < LEFT or not self.lanes or self._hv is None:
            self.on_leave()
            return
        self.canvas.coords(self._hv, e.x, RULER_H, e.x, self.lanes[-1][2])
        self.app.set_hover(self.t_of(e.x))

    def on_leave(self, _e=None):
        if self._hv is not None:
            self.canvas.coords(self._hv, -5, 0, -5, 0)
        self.app.set_hover(None)

    def on_context(self, e):
        if e.x < LEFT:
            return
        ei = self.hit_event(e.x, e.y)
        mi = self.hit_marker(e.x, e.y) if RULER_H <= e.y < RULER_H + MARK_H else None
        if ei is not None:
            self.app.select_event(ei)
        self.app.show_context(e, ei, mi, self.lane_at(e.y), self.snap(self.t_of(e.x)))
