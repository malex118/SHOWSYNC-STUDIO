"""Inti PJ SHOWSYNC STUDIO (tanpa GUI, bisa diuji headless)."""
import bisect
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from dataclasses import dataclass, asdict, fields, field
from pathlib import Path

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None
try:
    import sounddevice as sd
except Exception:  # pragma: no cover
    sd = None
try:
    import soundfile as sf
except Exception:  # pragma: no cover
    sf = None

APP_NAME = "PJ SHOWSYNC STUDIO"
VERSION = "2.0"
FILE_EXT = ".pjshow"
SUPPORTED_FPS = (24, 25, 30)

TRACKS = ["AUDIO", "LIGHTING TC", "RESOLUME CLIP", "RESOLUME EFFECT", "MIDI CONTROL"]
KINDS = ["MIDI Note", "MIDI CC", "Program Change", "Resolume REST Clip", "Reference (no output)"]
TARGETS = ["Local MIDI", "Resolume MIDI", "Resolume REST"]


# ---------------------------------------------------------------- video -> audio
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts", ".3gp")
AUDIO_EXTS = (".wav", ".mp3", ".ogg", ".flac", ".aiff", ".aif", ".m4a", ".aac", ".opus")


def is_video_file(path):
    return str(path).lower().endswith(VIDEO_EXTS)


def find_ffmpeg():
    """Cari ffmpeg: PATH sistem dulu, lalu paket imageio-ffmpeg (ikut dibundel di EXE)."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def decode_with_ffmpeg(path, sr=48000):
    """Ekstrak trek audio pertama dari file video/audio apa pun -> (int16 array [n,2], sr)."""
    if np is None:
        raise RuntimeError("numpy belum terpasang.")
    exe = find_ffmpeg()
    if not exe:
        raise RuntimeError("Untuk memuat VIDEO (MP4/MOV/MKV...) dibutuhkan ffmpeg.\n"
                           "Jalankan Install_Dependencies.bat (memasang imageio-ffmpeg) "
                           "atau pasang ffmpeg dan tambahkan ke PATH.")
    cmd = [exe, "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-vn",
           "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "2", "-ar", str(sr), "-"]
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    pr = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    if pr.returncode != 0 or not pr.stdout:
        err = pr.stderr.decode("utf-8", "replace").strip().splitlines()
        msg = err[-1] if err else "tidak ada keluaran"
        if "matches no streams" in pr.stderr.decode("utf-8", "replace"):
            msg = "file ini tidak punya trek audio"
        raise RuntimeError(f"Gagal mengambil audio dari video: {msg}")
    data = np.frombuffer(pr.stdout, dtype="<i2")
    data = data[:len(data) // 2 * 2].reshape(-1, 2)
    return data, sr


# ---------------------------------------------------------------- timecode
def tc_to_frames(tc, fps=30):
    """'HH:MM:SS:FF' -> frame. Melempar ValueError bila format salah."""
    parts = str(tc).replace(";", ":").split(":")
    if len(parts) != 4:
        raise ValueError("Format timecode harus HH:MM:SS:FF")
    h, m, s, f = [int(x) for x in parts]
    if not (0 <= m < 60 and 0 <= s < 60 and 0 <= f < fps and h >= 0):
        raise ValueError(f"Timecode di luar batas untuk {fps} fps: {tc}")
    return ((h * 60 + m) * 60 + s) * fps + f


def frames_to_tc(frames, fps=30):
    frames = max(0, int(frames))
    f = frames % fps
    total = frames // fps
    return f"{total // 3600:02}:{(total // 60) % 60:02}:{total % 60:02}:{f:02}"


def seconds_to_tc(sec, fps=30):
    return frames_to_tc(int(round(sec * fps)) if sec > 0 else 0, fps)


# ---------------------------------------------------------------- tempo map
class TempoMap:
    """Peta tempo piecewise-constant. Beat bernomor mulai 1."""

    def __init__(self, points=None, offset=0.0):
        self.offset = max(0.0, float(offset))          # detik: posisi beat 1 terhadap awal audio
        pts = points or [{"beat": 1, "bpm": 128.0}]
        self.points = sorted(({"beat": float(p["beat"]), "bpm": max(1.0, float(p["bpm"]))} for p in pts),
                             key=lambda p: p["beat"])
        if self.points[0]["beat"] != 1.0:
            self.points.insert(0, {"beat": 1.0, "bpm": self.points[0]["bpm"]})
        self._rebuild()

    def _rebuild(self):
        self._secs = [0.0]
        for a, b in zip(self.points, self.points[1:]):
            self._secs.append(self._secs[-1] + (b["beat"] - a["beat"]) * 60.0 / a["bpm"])

    def to_list(self):
        return [dict(p) for p in self.points]

    def beat_to_sec(self, beat):
        beat = max(1.0, float(beat))
        i = max(0, bisect.bisect_right([p["beat"] for p in self.points], beat) - 1)
        p = self.points[i]
        return self.offset + self._secs[i] + (beat - p["beat"]) * 60.0 / p["bpm"]

    def sec_to_beat(self, sec):
        sec = max(0.0, float(sec) - self.offset)
        i = max(0, bisect.bisect_right(self._secs, sec) - 1)
        p = self.points[i]
        return p["beat"] + (sec - self._secs[i]) * p["bpm"] / 60.0

    def bpm_at_beat(self, beat):
        i = max(0, bisect.bisect_right([p["beat"] for p in self.points], beat) - 1)
        return self.points[i]["bpm"]


# ---------------------------------------------------------------- model
@dataclass
class Event:
    id: int
    track: str
    label: str
    mode: str = "beat"            # beat | timecode
    beat: float = 1.0
    tc: str = "00:00:00:00"
    kind: str = "MIDI Note"
    channel: int = 1
    note: int = 36
    velocity: int = 100
    gate_ms: int = 120
    cc: int = 1
    value: int = 127
    target: str = "Local MIDI"
    layer: int = 1
    clip: int = 1
    enabled: bool = True
    notes: str = ""
    fired: bool = False           # dipertahankan agar file v1.x tetap terbaca


EVENT_FIELDS = {f.name for f in fields(Event)}


@dataclass
class Project:
    name: str = "Untitled Show"
    tempo: float = 128.0
    meter: str = "4/4"
    fps: int = 30
    duration: float = 180.0
    audio: str = ""
    markers: list = field(default_factory=list)
    tempo_map: list = field(default_factory=lambda: [{"beat": 1, "bpm": 128.0}])
    events: list = field(default_factory=list)
    next_id: int = 1
    # LTC / Avolites
    ltc_enabled: bool = True
    ltc_offset: str = "00:00:00:00"     # timecode LTC saat show time = 0
    ltc_preroll: float = 0.0            # detik LTC berjalan sebelum musik/cue dimulai
    ltc_hold_frames: int = 30           # lama LTC "di luar range" setelah STOP
    ltc_pause_mode: str = "freeze"      # freeze | silence
    # Resolume
    resolume_host: str = "127.0.0.1"
    resolume_port: int = 8080
    midi_port: str = ""
    audio_offset_ms: float = 0.0        # +: musik mulai lebih awal untuk kompensasi latensi
    beat_offset: float = 0.0            # detik: posisi beat 1 (awal bar 1) pada musik
    beat_mapped: bool = False           # sudah dipetakan (Auto Beat Map / manual)
    muted_tracks: list = field(default_factory=list)   # lane yang di-mute (cue tidak dikirim)

    # -- turunan
    def beats_per_bar(self):
        try:
            return max(1, int(self.meter.split("/")[0]))
        except Exception:
            return 4

    def tmap(self):
        return TempoMap(self.tempo_map, self.beat_offset)

    def event_seconds(self, e, tmap=None):
        if e.mode == "timecode":
            try:
                return tc_to_frames(e.tc, self.fps) / float(self.fps)
            except ValueError:
                return 0.0
        return (tmap or self.tmap()).beat_to_sec(e.beat)

    def sorted_events(self):
        tm = self.tmap()
        return sorted(self.events, key=lambda e: (self.event_seconds(e, tm), e.id))

    def ltc_offset_frames(self):
        try:
            return tc_to_frames(self.ltc_offset, self.fps)
        except ValueError:
            return 0

    def new_id(self):
        i = self.next_id
        self.next_id += 1
        return i

    # -- serialisasi
    def to_dict(self):
        d = asdict(self)
        d["events"] = [asdict(e) for e in self.events]
        d["format"] = 2
        return d

    @staticmethod
    def from_dict(data):
        # Kompatibel dengan v1.x: {"project": {...}, "events": [...], "next_id": n}
        if "project" in data:
            base = dict(data["project"])
            base["events"] = data.get("events", [])
            base["next_id"] = data.get("next_id", 1)
            data = base
        known = {f.name for f in fields(Project)}
        p = Project(**{k: v for k, v in data.items() if k in known and k != "events"})
        p.events = [Event(**{k: v for k, v in x.items() if k in EVENT_FIELDS}) for x in data.get("events", [])]
        p.next_id = max(int(data.get("next_id", 1)), max((e.id for e in p.events), default=0) + 1)
        p.fps = p.fps if p.fps in SUPPORTED_FPS else 30
        p.duration = float(p.duration)
        if not p.tempo_map:
            p.tempo_map = [{"beat": 1, "bpm": float(p.tempo)}]
        return p

    def save(self, path):
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)

    @staticmethod
    def load(path):
        with open(path, encoding="utf-8") as f:
            return Project.from_dict(json.load(f))

    def snapshot(self):
        return json.dumps({"events": [asdict(e) for e in self.events], "markers": self.markers,
                           "tempo_map": self.tempo_map, "tempo": self.tempo, "duration": self.duration,
                           "beat_offset": self.beat_offset, "next_id": self.next_id}, ensure_ascii=False)

    def restore(self, snap):
        d = json.loads(snap)
        self.events = [Event(**x) for x in d["events"]]
        self.markers, self.tempo_map = d["markers"], d["tempo_map"]
        self.tempo, self.duration, self.next_id = d["tempo"], d["duration"], d["next_id"]
        self.beat_offset = d.get("beat_offset", 0.0)

    def validate(self):
        """Daftar masalah (level, pesan) untuk Preflight Check."""
        issues = []
        tm = self.tmap()
        if self.audio and not os.path.exists(self.audio):
            issues.append(("ERROR", f"File audio tidak ditemukan: {self.audio}"))
        if not self.audio:
            issues.append(("INFO", "Belum ada file audio; show berjalan tanpa musik."))
        late = [e for e in self.events if self.event_seconds(e, tm) > self.duration]
        if late:
            issues.append(("WARN", f"{len(late)} cue berada setelah durasi show ({self.duration:g}s) dan tidak akan terkirim."))
        seen = {}
        for e in self.events:
            if e.kind in ("MIDI Note", "MIDI CC", "Program Change") and e.enabled:
                key = (round(self.event_seconds(e, tm), 3), e.kind, e.channel, e.note if e.kind != "MIDI CC" else e.cc)
                if key in seen:
                    issues.append(("WARN", f"Cue ganda pada {seconds_to_tc(key[0], self.fps)}: '{seen[key]}' dan '{e.label}'."))
                seen[key] = e.label
        if self.muted_tracks:
            issues.append(("WARN", "Lane di-mute: " + ", ".join(self.muted_tracks) + " (cue di lane ini tidak dikirim)."))
        off = [e for e in self.events if not e.enabled]
        if off:
            issues.append(("INFO", f"{len(off)} cue dinonaktifkan."))
        if self.ltc_enabled:
            try:
                tc_to_frames(self.ltc_offset, self.fps)
            except ValueError as ex:
                issues.append(("ERROR", f"LTC offset tidak valid: {ex}"))
            if self.ltc_preroll > 0 and self.ltc_offset_frames() < self.ltc_preroll * self.fps:
                issues.append(("WARN", "Pre-roll LTC lebih besar dari LTC offset; pre-roll akan dipotong. "
                                       "Gunakan offset mis. 01:00:00:00 pada Titan."))
            if self.ltc_offset_frames() + int(self.duration * self.fps) >= 24 * 3600 * self.fps:
                issues.append(("ERROR", "LTC melewati 24 jam."))
        for e in self.events:
            if e.kind == "Resolume REST Clip" and e.target != "Resolume REST":
                issues.append(("WARN", f"Cue '{e.label}': tipe REST tetapi target {e.target}."))
        return issues


# ---------------------------------------------------------------- sequencer
class Sequencer:
    """Penjadwal cue pada thread sendiri (resolusi ~1 ms), terpisah dari loop GUI.

    `io` harus punya: fire(event), on_play(start_pos, preroll), on_audio_start(pos),
    on_pause(), on_resume(pos), on_stop(), on_seek(pos), on_end().
    """

    def __init__(self, project, io, clock=time.perf_counter):
        self.project, self.io, self.now = project, io, clock
        self.state = "stopped"          # stopped | preroll | playing | paused
        self.start_pos = 0.0
        self.base = 0.0
        self.pause_clock = 0.0
        self.queue, self.qi = [], 0
        self.lock = threading.RLock()
        self._thread = None
        self._quit = False

    # --- jadwal
    def rebuild_queue(self, from_pos=None):
        with self.lock:
            tm = self.project.tmap()
            q = [(self.project.event_seconds(e, tm), e.id, e) for e in self.project.events
                 if e.enabled and e.track not in self.project.muted_tracks]
            q.sort(key=lambda x: (x[0], x[1]))
            self.queue = q
            ref = self.start_pos if from_pos is None else from_pos
            if from_pos is None and self.state in ("playing", "preroll", "paused"):
                ref = max(self.clock(), self.start_pos)
            self.qi = bisect.bisect_left([x[0] for x in q], ref - 1e-4)

    # --- waktu
    def clock(self):
        with self.lock:
            if self.state == "paused":
                return self.pause_clock
            if self.state == "stopped":
                return self.start_pos
            return self.now() - self.base

    def playhead(self):
        c = self.clock()
        return max(c, self.start_pos) if self.state == "preroll" else c

    def preroll_left(self):
        if self.state != "preroll":
            return 0.0
        return max(0.0, self.start_pos - self.clock())

    # --- transport
    def play(self, from_pos, preroll=0.0):
        with self.lock:
            if self.state in ("playing", "preroll"):
                return
            if self.state == "paused":
                self.base = self.now() - self.pause_clock
                self.state = "playing" if self.pause_clock >= self.start_pos else "preroll"
                pos = self.pause_clock
                self.io.on_resume(pos)
                return
            self.start_pos = max(0.0, from_pos)
            preroll = max(0.0, preroll)
            self.base = self.now() + preroll - self.start_pos
            self.state = "preroll" if preroll > 0 else "playing"
            self.rebuild_queue(self.start_pos)
            self.io.on_play(self.start_pos, preroll)
            if self.state == "playing":
                self.io.on_audio_start(self.start_pos)
            self._ensure_thread()

    def pause(self):
        with self.lock:
            if self.state in ("playing", "preroll"):
                self.pause_clock = self.clock()
                self.state = "paused"
                self.io.on_pause()

    def stop(self, reset_to=0.0):
        with self.lock:
            was = self.state
            self.state = "stopped"
            self.start_pos = max(0.0, reset_to)
        if was != "stopped":
            self.io.on_stop()

    def seek(self, pos):
        pos = max(0.0, pos)
        with self.lock:
            if self.state == "stopped":
                self.start_pos = pos
                return
            was_preroll = self.state == "preroll"
            if self.state == "paused":
                self.pause_clock = pos
            else:
                self.base = self.now() - pos
                self.state = "playing"
            self.start_pos = min(self.start_pos, pos)
            self.rebuild_queue(pos)
            self.io.on_seek(pos)
            if was_preroll:
                self.io.on_audio_start(pos)

    def shutdown(self):
        self._quit = True
        self.state = "stopped"

    # --- thread
    def _ensure_thread(self):
        if self._thread is None or not self._thread.is_alive():
            self._quit = False
            self._thread = threading.Thread(target=self._loop, name="sequencer", daemon=True)
            self._thread.start()

    def step(self):
        """Satu iterasi penjadwal; dipisahkan agar mudah diuji."""
        to_fire, end, audio_start = [], False, None
        with self.lock:
            if self.state not in ("playing", "preroll"):
                return False
            c = self.now() - self.base
            if self.state == "preroll" and c >= self.start_pos:
                self.state = "playing"
                audio_start = c
            if self.state == "playing":
                while self.qi < len(self.queue) and self.queue[self.qi][0] <= c:
                    to_fire.append(self.queue[self.qi][2])
                    self.qi += 1
                if c >= self.project.duration:
                    end = True
        if audio_start is not None:
            self.io.on_audio_start(audio_start)
        for e in to_fire:
            try:
                self.io.fire(e)
            except Exception:
                pass
        if end:
            self.stop(0.0)
            self.io.on_end()
        return True

    def _loop(self):
        while not self._quit:
            if self.state in ("stopped", "paused"):
                time.sleep(0.005)
                if self.state == "stopped":
                    return
                continue
            self.step()
            time.sleep(0.001)


# ---------------------------------------------------------------- musik
class MusicPlayer:
    """Pemutar musik in-memory (sounddevice) dengan seek akurat sampel dan envelope waveform."""

    def __init__(self):
        self.data = None            # int16 (n, 2)
        self.sr = 44100
        self.path = ""
        self.env = None             # envelope 100 titik/detik
        self.duration = 0.0
        self.stream = None
        self.pos = 0
        self.playing = False
        self.volume = 1.0
        self.level = 0.0
        self.device = None
        self.lock = threading.Lock()
        self.stream_sr = None
        self._play_data = None

    def load(self, path):
        if np is None:
            raise RuntimeError("numpy belum terpasang.")
        self.stop()
        if is_video_file(path):
            data, sr = decode_with_ffmpeg(path)
        elif sf is not None:
            try:
                data, sr = sf.read(path, dtype="int16", always_2d=True)
            except Exception:
                # format yang tidak dikenal libsndfile (m4a/aac/opus dll) -> coba ffmpeg
                if find_ffmpeg() is None:
                    raise
                data, sr = decode_with_ffmpeg(path)
        else:
            if not path.lower().endswith(".wav"):
                raise RuntimeError("Instal 'soundfile' untuk MP3/OGG/FLAC (Install_Dependencies.bat).")
            with wave.open(path, "rb") as w:
                if w.getsampwidth() != 2:
                    raise RuntimeError("WAV fallback hanya mendukung 16-bit.")
                sr, ch = w.getframerate(), w.getnchannels()
                data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, ch)
        if data.shape[1] == 1:
            data = np.repeat(data, 2, axis=1)
        elif data.shape[1] > 2:
            data = data[:, :2]
        self.data, self.sr, self.path = np.ascontiguousarray(data), int(sr), path
        self.duration = len(data) / float(sr)
        hop = max(1, self.sr // 100)
        n = len(data) // hop
        mono = np.abs(data[:n * hop].astype(np.int32)).max(axis=1).reshape(n, hop).max(axis=1) if n else np.zeros(1)
        self.env = (mono / 32768.0).astype(np.float32)
        self._play_data, self.stream_sr = self.data, self.sr
        return self.duration

    def _callback(self, outdata, frames, time_info, status):
        outdata[:] = 0
        if not self.playing or self._play_data is None:
            self.level = 0.0
            return
        with self.lock:
            a = self.pos
            chunk = self._play_data[a:a + frames]
            n = len(chunk)
            if n:
                block = chunk.astype(np.float32) * (self.volume / 32768.0)
                outdata[:n, :2] = block
                self.level = float(np.abs(block).max())
            self.pos = a + n
            if n < frames:
                self.playing = False

    def _open(self, device):
        sr = self.stream_sr
        attempts = [{}]
        try:
            if sd.query_hostapis(sd.query_devices(device, "output")["hostapi"])["name"] == "Windows WASAPI":
                attempts.append({"extra_settings": sd.WasapiSettings(auto_convert=True)})
        except Exception:
            pass
        last = None
        for kw in attempts:
            try:
                return sd.OutputStream(device=device, samplerate=sr, channels=2, dtype="float32",
                                       callback=self._callback, latency="low", **kw)
            except Exception as ex:
                last = ex
        # fallback: resample linear ke sample rate bawaan device
        try:
            dsr = int(sd.query_devices(device, "output")["default_samplerate"])
            src = self.data.astype(np.float32)
            x_old = np.arange(len(src))
            x_new = np.linspace(0, len(src) - 1, int(len(src) * dsr / self.sr))
            res = np.stack([np.interp(x_new, x_old, src[:, c]) for c in range(2)], axis=1)
            self._play_data, self.stream_sr = res.astype(np.int16), dsr
            return sd.OutputStream(device=device, samplerate=dsr, channels=2, dtype="float32",
                                   callback=self._callback, latency="low")
        except Exception:
            raise last

    def start(self, pos_sec, device=None, volume=1.0):
        if self.data is None or sd is None:
            return False
        self.close_stream()
        self.volume = float(volume)
        self._play_data, self.stream_sr = self.data, self.sr
        self.stream = self._open(device)
        with self.lock:
            self.pos = int(max(0.0, pos_sec) * self.stream_sr)
            self.playing = True
        self.stream.start()
        return True

    def position(self):
        return self.pos / float(self.stream_sr or self.sr)

    def pause(self):
        self.playing = False

    def resume(self):
        if self.stream:
            self.playing = True

    def seek(self, pos_sec):
        with self.lock:
            self.pos = int(max(0.0, pos_sec) * (self.stream_sr or self.sr))

    def close_stream(self):
        self.playing = False
        if self.stream:
            for fn in ("stop", "close"):
                try:
                    getattr(self.stream, fn)()
                except Exception:
                    pass
            self.stream = None

    def stop(self):
        self.close_stream()
        self.pos = 0
        self.level = 0.0


# ---------------------------------------------------------------- Resolume REST
def resolume_connect_clip(host, port, layer, clip, timeout=1.0):
    url = f"http://{host}:{int(port)}/api/v1/composition/layers/{int(layer)}/clips/{int(clip)}/connect"
    req = urllib.request.Request(url, data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status


# ---------------------------------------------------------------- setting aplikasi
def settings_path():
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / "PJ_SHOWSYNC"
    d.mkdir(parents=True, exist_ok=True)
    return d


class AppSettings:
    DEFAULTS = {"recent": [], "ltc_device": "", "ltc_channel": "Left", "ltc_level": 0.65,
                "ltc_sr": 48000, "music_device": "", "music_volume": 1.0, "geometry": "1366x860",
                "autosave": True}

    def __init__(self):
        self.path = settings_path() / "settings.json"
        self.data = dict(self.DEFAULTS)
        try:
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
        except Exception:
            pass

    def __getitem__(self, k):
        return self.data.get(k, self.DEFAULTS.get(k))

    def __setitem__(self, k, v):
        self.data[k] = v

    def add_recent(self, p):
        r = [x for x in self.data.get("recent", []) if x != p]
        self.data["recent"] = ([p] + r)[:8]

    def save(self):
        try:
            self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass


def list_output_devices():
    """[(index, label)] untuk device output audio."""
    out = []
    if sd is None:
        return out
    try:
        apis = sd.query_hostapis()
        for i, d in enumerate(sd.query_devices()):
            if d["max_output_channels"] > 0:
                out.append((i, f"{d['name']}  [{apis[d['hostapi']]['name']}, {d['max_output_channels']}ch]"))
    except Exception:
        pass
    return out
