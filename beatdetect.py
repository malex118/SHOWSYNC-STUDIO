"""Analisis musik otomatis: BPM, beat grid, downbeat dan usulan section. Hanya butuh numpy.

Asumsi: tempo konstan (musik elektronik / DJ edit / show opener). Untuk lagu dengan tempo yang berubah
hasilnya hanya akurat pada bagian terkuat; gunakan Tempo Map untuk koreksi manual.
"""
import numpy as np

HOP = 128
WIN = 512
TARGET_SR = 11025
LATENCY_SEC = -0.042         # kompensasi bias jendela STFT (dikalibrasi dengan klik/kick sintetis)


def _downsample(data, sr):
    x = data.astype(np.float32)
    x = x.mean(axis=1) if x.ndim == 2 else x
    x /= 32768.0
    f = max(1, int(round(sr / TARGET_SR)))
    n = len(x) // f * f
    return x[:n].reshape(-1, f).mean(axis=1), sr / f


def _flux(y, sr):
    """Onset envelope penuh dan pita bass (<200 Hz). Mengembalikan (env, env_low, frame_rate)."""
    win = np.hanning(WIN).astype(np.float32)
    n = 1 + (len(y) - WIN) // HOP
    if n < 100:
        raise ValueError("Audio terlalu pendek untuk dianalisis.")
    nb = WIN // 2 + 1
    low_hi = max(2, int(200.0 / (sr / WIN)) + 1)
    env = np.zeros(n, dtype=np.float32)
    low = np.zeros(n, dtype=np.float32)
    prev = None
    step = 2048
    for s in range(0, n, step):
        e = min(n, s + step)
        idx = np.arange(WIN)[None, :] + HOP * np.arange(s, e)[:, None]
        mag = np.abs(np.fft.rfft(y[idx] * win, axis=1))[:, :nb]
        lm = np.log1p(10.0 * mag).astype(np.float32)
        d = np.diff(lm, axis=0, prepend=(lm[:1] if prev is None else prev[None, :]))
        d[d < 0] = 0
        env[s:e] = d.sum(axis=1)
        low[s:e] = d[:, 1:low_hi].sum(axis=1)
        prev = lm[-1]
    return env, low, sr / HOP


def _norm(e, fr):
    w = max(3, int(0.4 * fr))
    mean = np.convolve(e, np.ones(w) / w, mode="same")
    e = np.clip(e - mean, 0, None)
    for _ in range(2):
        e = np.convolve(e, [0.25, 0.5, 0.25], mode="same")
    return e / (e.std() + 1e-9)


def _tempo(env, fr, lo, hi):
    n = len(env)
    f = np.fft.rfft(env, 2 * n)
    ac = np.fft.irfft(f * np.conj(f))[:n]
    ac /= ac[0] + 1e-9
    bpms = np.arange(lo, hi, 0.25)
    sc = np.zeros(len(bpms))
    x = np.arange(n)
    for k, b in enumerate(bpms):
        L = fr * 60.0 / b
        s = 0.0
        for m, w in ((1, 1.0), (2, 0.5), (4, 0.25)):
            if L * m < n - 1:
                s += w * np.interp(L * m, x, ac)
        sc[k] = s * np.exp(-0.5 * (np.log2(b / 120.0) / 0.9) ** 2)
    return float(bpms[int(np.argmax(sc))])


def _comb(env, fr, bpm0):
    """Cari (bpm, phase_frames, skor, skor_rata2) terbaik untuk grid tempo konstan (dua tahap)."""
    n = len(env)
    x = np.arange(n)
    best = [-1.0, bpm0, 0.0, 0.0]

    def scan(bpms):
        for bpm in bpms:
            period = fr * 60.0 / bpm
            k = int((n - period) / period)
            if k < 8:
                continue
            phases = np.arange(0, period, 0.5)
            pos = phases[:, None] + period * np.arange(k)[None, :]
            on = np.interp(pos, x, env).mean(axis=1)
            off = np.interp(pos + period / 2.0, x, env).mean(axis=1)
            sc = on - 0.5 * off                      # kick di on-beat harus lebih kuat dari hi-hat off-beat
            j = int(np.argmax(sc))
            if sc[j] > best[0]:
                best[:] = [float(sc[j]), float(bpm), float(phases[j]), float(sc.mean())]

    scan(np.arange(bpm0 * 0.98, bpm0 * 1.02, 0.1))
    c = best[1]
    scan(np.arange(c - 0.2, c + 0.2, 0.01))
    return best[1], best[2], best[0], best[3]


def _sections(y, sr_ds, offset, bar_len, bpb):
    nbars = int((len(y) / sr_ds - offset) / bar_len)
    if nbars < 8:
        return []
    e = np.zeros(nbars)
    for b in range(nbars):
        a = int((offset + b * bar_len) * sr_ds)
        z = int((offset + (b + 1) * bar_len) * sr_ds)
        seg = y[a:z]
        e[b] = 20 * np.log10(np.sqrt(np.mean(seg ** 2)) + 1e-5) if len(seg) else -100
    cand = []
    for b in range(4, nbars - 3, 4):
        d = e[b:b + 4].mean() - e[b - 4:b].mean()
        cand.append((b, d))
    peaks = []
    for b, d in sorted(cand, key=lambda t: -abs(t[1])):
        if abs(d) >= 3.0 and all(abs(b - p[0]) >= 8 for p in peaks):
            peaks.append((b, d))
    peaks.sort()
    out = [{"bar": 1, "name": "INTRO"}]
    drops = breaks = 0
    for i, (b, d) in enumerate(peaks):
        if d > 0:
            nxt = peaks[i + 1] if i + 1 < len(peaks) else None
            if nxt and nxt[1] > 0 and nxt[0] - b <= 12:
                out.append({"bar": b + 1, "name": "BUILD UP"})
                continue
            drops += 1
            if (not out[-1]["name"] == "BUILD UP") and b - 8 > out[-1]["bar"] + 4 \
                    and np.all(np.diff(e[b - 8:b]) > -1.0) and e[b - 1] - e[b - 8] > 2.0:
                out.append({"bar": b - 8 + 1, "name": "BUILD UP"})
            out.append({"bar": b + 1, "name": "DROP" if drops == 1 else f"DROP {drops}"})
        else:
            breaks += 1
            out.append({"bar": b + 1, "name": "BREAK" if breaks == 1 else f"BREAK {breaks}"})
    if peaks and peaks[-1][1] < 0 and peaks[-1][0] > nbars * 0.7 and out[-1]["name"].startswith("BREAK"):
        out[-1]["name"] = "OUTRO"
    uniq, seen = [], set()
    for s in out:
        if s["bar"] not in seen:
            seen.add(s["bar"])
            uniq.append(s)
    return uniq


def analyze(data, sr, beats_per_bar=4, bpm_range=(70.0, 180.0), progress=None):
    """data: array int16 (n, ch). Mengembalikan dict hasil analisis."""
    p = progress or (lambda *_: None)
    p("Menyiapkan audio...")
    y, sr_ds = _downsample(data, sr)
    duration = len(data) / float(sr)
    p("Menghitung onset...")
    env_raw, low_raw, fr = _flux(y, sr_ds)
    low = _norm(low_raw, fr)
    env = _norm(_norm(env_raw, fr) + 2.0 * low, fr)      # bass (kick) dominan
    p("Mencari tempo...")
    bpm0 = _tempo(env, fr, *bpm_range)
    p("Menyelaraskan grid beat...")
    bpm, phase, best, mean = _comb(env, fr, bpm0)
    period = 60.0 / bpm
    t0 = phase / fr - LATENCY_SEC
    while t0 < 0:
        t0 += period
    nb = int((duration - t0) / period) + 1
    idx = np.clip(np.round((t0 + np.arange(nb) * period) * fr).astype(int), 0, len(env) - 1)
    # downbeat: offset beat dalam bar dengan energi bass terkuat
    sc = []
    for o in range(beats_per_bar):
        sel = idx[o::beats_per_bar]
        sc.append(float(low[sel].mean() + 0.5 * env[sel].mean()) if len(sel) else -1.0)
    o = int(np.argmax(sc))
    t_down = t0 + o * period
    bar_len = period * beats_per_bar
    offset = t_down % bar_len
    p("Mencari section...")
    secs = _sections(y, sr_ds, offset, bar_len, beats_per_bar)
    for s in secs:
        s["time"] = offset + (s["bar"] - 1) * bar_len
    conf = float(np.clip((best - mean) / (best + 1e-9), 0, 1))
    if abs(bpm - round(bpm)) < 0.06:
        bpm = float(round(bpm))                   # tempo studio biasanya bulat (mis. 128.0)
    return {"bpm": round(bpm, 2), "bpm_raw": bpm0, "offset": round(offset, 3), "first_beat": round(t0, 3),
            "beats_per_bar": beats_per_bar, "confidence": conf, "downbeat_scores": sc, "duration": duration,
            "bars": int((duration - offset) / bar_len), "sections": secs}
