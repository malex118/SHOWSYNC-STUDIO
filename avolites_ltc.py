"""LTC / SMPTE linear timecode: encoder, decoder (diagnostik) dan output audio.

Perbaikan terhadap v1.1:
  * Sync word diperbaiki. Urutan bit 64..79 harus 0011 1111 1111 1101
    (nilai LSB-first = 0xBFFC). v1.1 memakai 0x3FFD sehingga Titan tidak pernah lock.
  * Polarity correction bit (bit 27 untuk 24/30 fps, bit 59 untuk 25 fps) kini diisi
    sehingga polaritas awal setiap frame konsisten.
  * Mendukung 24 / 25 / 30 fps non-drop dan sample rate 44.1 / 48 / 96 kHz.
  * Pemilihan channel (L / R / keduanya), level, fade-out aman saat stop.
  * Decoder untuk self-test dan ekspor WAV agar bisa divalidasi dengan decoder eksternal.
"""
import threading
import wave

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None
try:
    import sounddevice as sd
except Exception:  # pragma: no cover
    sd = None

SYNC_WORD = 0xBFFC            # bit 64..79, LSB-first
SUPPORTED_FPS = (24, 25, 30)


def _put(bits, pos, value, n):
    for i in range(n):
        bits[pos + i] = (value >> i) & 1


def encode_ltc_bits(frame_number, fps=30):
    """Mengembalikan 80 bit LTC (list 0/1) untuk nomor frame absolut (non-drop)."""
    if fps not in SUPPORTED_FPS:
        raise ValueError("FPS harus 24, 25 atau 30 (non-drop).")
    frame_number = int(frame_number) % (24 * 3600 * fps)
    fr = frame_number % fps
    total = frame_number // fps
    sec, minute, hour = total % 60, (total // 60) % 60, total // 3600
    b = [0] * 80
    _put(b, 0, fr % 10, 4)
    _put(b, 8, fr // 10, 2)
    _put(b, 16, sec % 10, 4)
    _put(b, 24, sec // 10, 3)
    _put(b, 32, minute % 10, 4)
    _put(b, 40, minute // 10, 3)
    _put(b, 48, hour % 10, 4)
    _put(b, 56, hour // 10, 2)
    _put(b, 64, SYNC_WORD, 16)
    # Polarity correction: jumlah bit '1' (dan '0') per frame harus genap.
    pol = 59 if fps == 25 else 27
    b[pol] = 0
    if sum(b) % 2:
        b[pol] = 1
    return b


def bits_to_tc(bits, fps=30):
    g = lambda p, n: sum(bits[p + i] << i for i in range(n))
    fr = g(0, 4) + 10 * g(8, 2)
    sec = g(16, 4) + 10 * g(24, 3)
    mi = g(32, 4) + 10 * g(40, 3)
    hr = g(48, 4) + 10 * g(56, 2)
    return hr, mi, sec, fr


def encode_frame_samples(frame_number, fps, sr, level, start_phase=1.0):
    """Sampel satu frame LTC (biphase mark). Mengembalikan (array float32, phase_akhir)."""
    bits = encode_ltc_bits(frame_number, fps)
    spf = sr // fps
    edges = np.rint(np.arange(81) * (spf / 80.0)).astype(np.int64)
    out = np.empty(spf, dtype=np.float32)
    phase = start_phase
    for i, bit in enumerate(bits):
        a, m, z = edges[i], int(round((edges[i] + edges[i + 1]) / 2.0)), edges[i + 1]
        phase = -phase                      # transisi di awal setiap bit
        out[a:m] = phase * level
        if bit:
            phase = -phase                  # transisi tengah untuk bit '1'
        out[m:z] = phase * level
    return out, phase


def decode_ltc(samples, sr, fps=30):
    """Decoder sederhana untuk validasi. Mengembalikan list (hh, mm, ss, ff, polaritas_awal)."""
    x = np.asarray(samples, dtype=np.float32)
    s = np.sign(x)
    s[s == 0] = 1
    idx = np.nonzero(np.diff(s))[0] + 1                 # indeks transisi
    if len(idx) < 200:
        return []
    cell = sr / (fps * 80.0)
    intervals = np.diff(idx)
    bits, starts, pol = [], [], []
    i = 0
    n = len(intervals)
    while i < n:
        d = intervals[i]
        if d > cell * 0.75:                              # interval panjang => bit 0
            bits.append(0); starts.append(idx[i]); pol.append(s[idx[i]]); i += 1
        else:                                            # dua interval pendek => bit 1
            if i + 1 >= n:
                break
            bits.append(1); starts.append(idx[i]); pol.append(s[idx[i]]); i += 2
    sync = [(SYNC_WORD >> k) & 1 for k in range(16)]
    res = []
    sync = [int(v) for v in sync]
    for k in range(64, len(bits) - 15):
        if bits[k:k + 16] == sync:
            frame = bits[k - 64:k + 16]
            res.append(bits_to_tc(frame, fps) + (int(pol[k - 64]),))
    return res


class LTCOutput:
    """Output audio LTC real-time (sounddevice)."""

    def __init__(self, sample_rate=48000, fps=30, level=0.65, device=None, channel="Left"):
        if np is None or sd is None:
            raise RuntimeError("Install numpy dan sounddevice (jalankan Install_Dependencies.bat).")
        self.sr = int(sample_rate)
        self.fps = int(fps)
        if self.fps not in SUPPORTED_FPS:
            raise ValueError("FPS harus 24, 25 atau 30.")
        if self.sr % self.fps:
            raise ValueError("Sample rate harus habis dibagi FPS.")
        self.level = float(level)
        self.device = device
        self.channel = channel
        self.spf = self.sr // self.fps
        self.frame = 0
        self.running = False
        self.paused = False
        self.pause_mode = "freeze"   # freeze = ulang frame terakhir, silence = diam
        self.stream = None
        self.pos = self.spf
        self.current = np.zeros(self.spf, dtype=np.float32)
        self.phase = 1.0
        self.stop_after = None
        self.fade = 1.0
        self.finished = threading.Event()
        self.lock = threading.Lock()
        self.channels = 2

    # --- stream ------------------------------------------------------------------
    def _callback(self, outdata, frames, time_info, status):
        buf = np.zeros(frames, dtype=np.float32)
        frozen = self.paused and self.pause_mode == "freeze"
        if self.running and (not self.paused or frozen):
            written = 0
            with self.lock:
                while written < frames:
                    if self.pos >= self.spf:
                        if self.stop_after is not None and self.frame >= self.stop_after:
                            self.running = False
                            self.finished.set()
                            break
                        n = max(0, self.frame - 1) if frozen else self.frame
                        self.current, self.phase = encode_frame_samples(
                            n, self.fps, self.sr, self.level, self.phase)
                        if not frozen:
                            self.frame += 1
                        self.pos = 0
                    count = min(frames - written, self.spf - self.pos)
                    buf[written:written + count] = self.current[self.pos:self.pos + count]
                    self.pos += count
                    written += count
        outdata[:] = 0
        if self.channels == 1:
            outdata[:, 0] = buf
        else:
            if self.channel in ("Left", "Both"):
                outdata[:, 0] = buf
            if self.channel in ("Right", "Both"):
                outdata[:, 1] = buf

    def start(self, frame_number=0):
        self.close_stream()
        info = sd.query_devices(self.device, "output")
        self.channels = 1 if info["max_output_channels"] < 2 else 2
        with self.lock:
            self.frame = max(0, int(frame_number))
            self.pos = self.spf
            self.phase = 1.0
            self.paused = False
            self.stop_after = None
            self.running = True
            self.finished.clear()
        self.stream = sd.OutputStream(device=self.device, samplerate=self.sr, channels=self.channels,
                                      dtype="float32", callback=self._callback, blocksize=0, latency="low")
        self.stream.start()

    def current_frame(self):
        """Nomor frame LTC yang sedang/akan dikirim (untuk monitor)."""
        return max(0, self.frame - 1)

    def pause(self, mode=None):
        if mode in ("freeze", "silence"):
            self.pause_mode = mode
        self.paused = True

    def resume(self):
        self.paused = False

    def seek(self, frame_number):
        with self.lock:
            self.frame = max(0, int(frame_number))
            self.pos = self.spf

    def stop_at(self, frame_number, hold_frames=30):
        """Lompat ke luar range Timeline Titan, kirim `hold_frames` frame lalu diam."""
        with self.lock:
            self.paused = False
            self.frame = max(0, int(frame_number))
            self.pos = self.spf
            self.stop_after = self.frame + int(hold_frames)

    def close_stream(self):
        self.running = False
        if self.stream:
            for fn in ("stop", "close"):
                try:
                    getattr(self.stream, fn)()
                except Exception:
                    pass
            self.stream = None

    def close(self):
        self.close_stream()


# --- utilitas ---------------------------------------------------------------------
def render_ltc_array(start_frame, n_frames, fps=30, sr=48000, level=0.65):
    if sr % fps:
        raise ValueError("Sample rate harus habis dibagi FPS.")
    parts, phase = [], 1.0
    for k in range(n_frames):
        a, phase = encode_frame_samples(start_frame + k, fps, sr, level, phase)
        parts.append(a)
    return np.concatenate(parts)


def export_ltc_wav(path, start_frame, seconds, fps=30, sr=48000, level=0.65):
    """Tulis file WAV mono 16-bit berisi LTC untuk dipakai pada decoder / pemutar eksternal."""
    arr = render_ltc_array(start_frame, int(seconds * fps), fps, sr, level)
    pcm = (arr * 32767).astype("<i2").tobytes()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)


def self_test(fps=30, sr=48000):
    """Encode lalu decode ulang. Mengembalikan (ok, pesan)."""
    start = (1 * 3600 + 59 * 60 + 58) * fps + (fps - 3)       # melintasi batas jam
    arr = render_ltc_array(start, 12, fps, sr, 0.6)
    dec = decode_ltc(arr, sr, fps)
    if len(dec) < 8:
        return False, f"Decoder hanya menemukan {len(dec)} frame."
    exp = []
    for k in range(12):
        n = start + k
        exp.append((n // (3600 * fps), (n // (60 * fps)) % 60, (n // fps) % 60, n % fps))
    got = [d[:4] for d in dec]
    # decoder bisa kehilangan frame pertama/terakhir; cocokkan berurutan
    first = got[0]
    if first not in exp:
        return False, f"Frame pertama tidak dikenal: {first}"
    off = exp.index(first)
    for i, g in enumerate(got):
        if off + i < len(exp) and g != exp[off + i]:
            return False, f"Frame salah: {g} != {exp[off + i]}"
    pols = {d[4] for d in dec}
    if len(pols) != 1:
        return False, "Polaritas awal frame tidak konsisten."
    return True, f"OK  {len(dec)} frame terdecode, {fps} fps, polaritas konsisten."
