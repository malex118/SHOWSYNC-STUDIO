# PJ SHOWSYNC STUDIO v2.0
Hybrid Music + Timecode Show Controller — MIDI, Resolume, dan LTC/SMPTE untuk Avolites Titan (Windows, Python 3.10+).

## Instalasi
1. Pasang Python 3.10+ (centang *Add to PATH*).
2. Jalankan `Install_Dependencies.bat`, lalu `Run_PJ_SHOWSYNC.bat`.
3. Untuk MIDI ke Resolume, buat port virtual dengan loopMIDI.

## Yang diperbaiki dari v1.1
**Bug kritis**
- **Sync word LTC salah** (`0x3FFD`, seharusnya `0xBFFC`): dengan v1.1 Titan tidak akan pernah *lock* ke timecode. Sudah diperbaiki dan divalidasi dengan decoder (24/25/30 fps, 44.1/48/96 kHz).
- Polarity-correction bit LTC tidak diisi; kini diisi sehingga polaritas awal tiap frame konsisten.
- Menekan PLAY dari tengah show menembakkan **semua cue sebelumnya sekaligus**; kini cue sebelum posisi mulai dilewati.
- PAUSE lalu PLAY menembak ulang semua cue; kini melanjutkan dengan benar.
- Klik ruler saat show berjalan tidak memindahkan musik/LTC; kini seek berlaku ke playhead, musik, dan LTC.
- Cue dijadwalkan di loop GUI (jitter ±15 ms, canvas di-redraw penuh tiap tick). Kini sequencer berjalan di thread sendiri (~1 ms) dan GUI hanya menggeser playhead.
- Playback WAV via `pygame` tidak mendukung seek; musik kini diputar lewat engine `sounddevice` (seek akurat ke sampel untuk WAV/MP3/OGG/FLAC).
- Tipe cue "Resolume REST Clip" ada di menu tetapi tidak pernah mengirim apa pun; kini benar-benar memanggil REST API Resolume.
- Opsi Snap tidak berfungsi; kini aktif (Beat / Bar / Frame / Off).
- Tempo map hanya ada di file tetapi tidak dipakai; kini didukung penuh (perubahan BPM di tengah lagu).

**Fitur baru**
- Antarmuka tema hitam & gold (hijau = status OK, oranye = peringatan, merah = bahaya): menu, status LED (AUDIO/LTC/MIDI), jam besar, level meter musik, tab Timeline / Cue List / Settings / Event Log.
- Timeline dengan **waveform**, ruler Hybrid (Bar/Beat + Timecode), zoom/scroll, drag cue & marker dengan snap, klik-kanan menu, tampil "UP NEXT".
- Undo/Redo (100 langkah), pintasan keyboard (lihat Bantuan), autosave + pemulihan, daftar file terakhir, edit dikunci saat PLAY.
- Pilihan device & channel output terpisah untuk musik dan LTC (mis. musik ke PA, LTC ke SMPTE IN).
- LTC: frame rate 24/25/30 NDF, **LTC offset** (mis. 01:00:00:00), **pre-roll**, mode PAUSE *freeze frame* atau diam, hold di luar range saat STOP, level, ekspor LTC ke WAV.
- **Preflight Check** (F5): memeriksa audio, MIDI, device LTC, encoder, cue ganda, cue di luar durasi, dll.
- Tombol PANIC, Event Log, ekspor CSV cue list. File `.pjshow` lama (v1.x) tetap bisa dibuka.

## Desain UX untuk operator
- **Status pill di header** (AUDIO, MIDI, LTC, SIAP/CEK/MASALAH): terbaca dari jauh, bisa diklik (menuju Settings atau Preflight), tooltip menjelaskan apa yang perlu dicek.
- **Strip NEXT**: nama cue berikutnya, hitung mundur `T-3.4s` (berubah amber < 3 dtk), progress bar, dan nama SECTION yang sedang berjalan.
- **LIVE LOCK** (Ctrl+L): mengunci semua edit saat show; STOP harus ditekan dua kali dalam 2 detik. Mute lane tetap bisa dipakai.
- **Mute per lane** (tombol `M` di kepala lane): cue lane itu tidak dikirim, ditandai jelas di timeline dan Preflight.
- **Panduan awal** di timeline kosong (5 langkah dengan centang otomatis), **pembacaan kursor** (timecode + bar.beat di bawah mouse), tooltip di semua tombol, dan **validasi input langsung** (kolom merah bila nilai salah).

## Impor Audio / Video

**File > Impor Audio / Video...** menerima file audio (WAV, MP3, OGG, FLAC, AIFF, M4A, AAC, OPUS) **dan video** (MP4, MOV, MKV, AVI, WEBM, M4V, WMV, MPG, TS).
Untuk video, aplikasi mengambil **trek audio pertama** lalu memakainya persis seperti musik biasa: waveform, snap, Auto Beat Map, LTC, dan cue ikut.

- Yang diputar adalah **suaranya saja**. Gambar video tidak ditampilkan di aplikasi (gambar tetap dari Resolume).
- Pemecahan video memakai `imageio-ffmpeg` (ikut terpasang lewat `Install_Dependencies.bat` dan ikut dibundel di EXE) atau `ffmpeg` di PATH.
- Video panjang dimuat lebih lama (audio didekode penuh ke memori). Pesan progres tampil di Log.
- Bila suara terasa bergeser dari gambar di file video tertentu, koreksi dengan **Kompensasi latensi (ms)** di Settings > Musik.

## Auto Beat Map (analisis musik otomatis)
Impor audio, lalu klik **⚡ AUTO BEAT** (toolbar Timeline, Settings > Musik, atau menu Edit). Aplikasi menganalisis file dan mengusulkan:
- **BPM** dan **posisi beat 1** (awal bar 1, dicari dari kick/bass, bukan hi-hat),
- **section** (INTRO, BUILD UP, DROP, BREAK, OUTRO) berdasarkan perubahan energi per 4 bar,
- opsional **cue referensi kosong** di tiap section pada lane Lighting & Resolume.

Setelah diterapkan: grid bar/beat pada timeline mengikuti musik, tick beat muncul di lane AUDIO, dan **Snap** (Beat/Bar) langsung selaras dengan musik, sehingga Anda tinggal menaruh dan mengisi konten.
Koreksi manual: tombol ×2 / ÷2 bila tempo terdeteksi setengah/dua kali, Edit > *Set Beat 1 di Playhead*, kolom *Beat 1* di Settings, dan Tempo Map. Koreksi ×2/÷2 tidak menggeser waktu cue yang sudah ada.
Batasan: tempo dianggap **konstan** (cocok untuk musik elektronik/edit DJ); lagu dengan tempo berubah, live drum, atau awal tanpa ketukan jelas bisa meleset. Lihat nilai *Keyakinan* di dialog dan selalu periksa dengan memutar musik. Pada uji sintetis akurasi BPM ±0,03 dan posisi beat ±3 ms; hasil pada musik nyata perlu Anda verifikasi.

## Setup Tiger Touch (Titan)
1. Program dan simpan Timeline lighting.
2. Timeline View → Link = **Linked**; sumber timecode = **SMPTE**, frame rate sama dengan PJ.
3. `Activate In Range` = **Activate at 100%**; `Kill Out Of Range` = On (opsional).
4. Samakan Start/End Timeline dengan *LTC saat show 00:00:00:00* + durasi. Disarankan offset `01:00:00:00` agar pre-roll bisa dipakai (Titan sempat lock sebelum Timeline aktif).
5. Hubungkan output audio LTC ke SMPTE IN lewat interface dengan level line dan isolasi. **Jangan** dari headphone out.

## Verifikasi sebelum live
- `Self_Test_LTC.bat` atau menu Tools → Self-Test: encoder → decoder internal.
- Menu File → Ekspor LTC ke WAV: putar di perangkat lain / periksa dengan decoder LTC eksternal.
- Settings → TEST LTC, lalu amati indikator SMPTE di Titan.
- Preflight Check, kemudian rehearsal penuh.

## Status pengujian dan batasan (baca ini)
- Teruji otomatis: encoder LTC ↔ decoder (semua kombinasi fps/sample rate), WAV hasil ekspor, tempo map, penjadwal cue (mulai tengah show, pause/resume, seek, pre-roll, akhir show), simpan/buka termasuk file v1.x, serta alur UI dengan toolkit tiruan. Ketepatan waktu cue pada uji: ≤ ~1 ms dari jadwal.
- **Belum teruji**: tampilan GUI pada Windows sungguhan, output audio fisik, dan penerimaan oleh Tiger Touch. Kemungkinan perlu penyesuaian kecil saat pertama dijalankan.
- Drop-frame (29.97 DF) belum didukung. Windows bukan sistem real-time; kendali LTC/musik mengikuti jam audio masing-masing dan bisa bergeser sangat kecil (ppm) pada show panjang.
- Musik dimuat ke RAM (WAV 5 menit stereo ≈ 53 MB). File dengan sample rate berbeda dari device akan di-resample linear bila device menolak; gunakan device dengan sample rate yang sama bila memungkinkan.
- Resolume: aktifkan Webserver (Preferences → Webserver), port default 8080.

## Membuat satu file EXE
Jalankan `Build_EXE.bat` di Windows (butuh Python 3.10+ dan internet saat build). Hasilnya: `dist\PJ_SHOWSYNC_STUDIO.exe`, satu file yang bisa disalin ke PC mana pun tanpa Python.
- Start pertama agak lambat karena mode satu-file mengekstrak diri ke folder temporer.
- Pengaturan dan autosave tersimpan di `%APPDATA%\PJ_SHOWSYNC`.
- Antivirus kadang salah menandai EXE PyInstaller; tambahkan pengecualian bila perlu.
- Untuk show live, uji EXE hasil build dengan Preflight Check (F5) di PC show.

## Build EXE otomatis lewat GitHub Actions
1. Buat repository baru di GitHub, lalu unggah **isi** folder proyek (bukan folder pembungkusnya) agar `.github/workflows/build-exe.yml` berada di root repo:
   ```
   git init && git add . && git commit -m "PJ SHOWSYNC STUDIO v2.0"
   git branch -M main
   git remote add origin https://github.com/USERNAME/pj-showsync-studio.git
   git push -u origin main
   ```
2. Tab **Actions** → *Build Windows EXE* → **Run workflow**. Setelah ±3-5 menit, unduh `PJ_SHOWSYNC_STUDIO_windows` dari bagian *Artifacts*.
3. Untuk rilis resmi: `git tag v2.0.0 && git push origin v2.0.0`. EXE otomatis terlampir di halaman *Releases*.
Workflow juga menjalankan self-test encoder LTC pada setiap build; build gagal bila encoder rusak.
