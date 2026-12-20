"""Self-test encoder LTC dari command line. Opsional: python ltc_selftest.py --wav out.wav [--fps 30] [--start 01:00:00:00] [--sec 60]"""
import argparse
import sys
import avolites_ltc as L
from showcore import tc_to_frames

ap = argparse.ArgumentParser()
ap.add_argument("--wav")
ap.add_argument("--fps", type=int, default=30, choices=L.SUPPORTED_FPS)
ap.add_argument("--start", default="00:00:00:00")
ap.add_argument("--sec", type=float, default=60)
ap.add_argument("--sr", type=int, default=48000)
a = ap.parse_args()
bad = 0
for fps in L.SUPPORTED_FPS:
    for sr in (48000, 44100, 96000):
        if sr % fps == 0:
            ok, msg = L.self_test(fps, sr)
            bad += not ok
            print(f"{'OK   ' if ok else 'GAGAL'} {fps} fps @ {sr:>5} Hz  {msg}")
if a.wav:
    L.export_ltc_wav(a.wav, tc_to_frames(a.start, a.fps), a.sec, a.fps, a.sr)
    print("WAV ditulis:", a.wav)
sys.exit(1 if bad else 0)
