# Bot-Tree

Bot sinyal dan eksperimen trading **futures USDT Bitget UTA** (API v3).

Strategi utama: **Trend Grid Sederhana** — long/short grid saat tren jelas (bullish/bearish), mode **netral** (range) saat sideways dengan range cukup lebar. Grid = deret aritmatika berbasis ATR; satu SL untuk seluruh grid; filter **Net RR setelah fee**.

> **Status:** fokus **Demo Bitget**. Live belum diaktifkan di runner. Belum ada bukti edge setelah biaya dan slippage; ini eksperimen, bukan nasihat keuangan.

---

## Fitur

- Penyaring universe: volume, watchlist, blacklist, (opsional) filter RWA.
- Klasifikasi tren dari struktur + EMA + ADX (semua parameter lewat `.env`):
  - **bullish** → grid long
  - **bearish** → grid short
  - **sideways** → mode netral bila range ≥ ambang ATR
- Grid ATR otomatis: `jarak = GRID_SPACING_ATR × ATR`
- Risk gate: `MAX_OPEN_TOKENS`, rugi harian, rugi beruntun, kill switch
- Runner **Demo murni** (tanpa Paper/Phase 6 di jalur uji):
  - Prefilter simbol **future/swap** di market Demo
  - Auto-bump notional ke minimum bursa (dengan hard cap)
  - Order sesuai skema **Bitget UTA v3** (`marginMode=crossed`, preset TP/SL)
  - Ghost order dibersihkan (state + skrip `bersihkan_ghost_demo.py`)

Paper (`paper.py`, simulasi lokal) **opsional terpisah** — tidak wajib dan tidak digabung dengan loop Demo.

---

## Alur yang benar (Demo)

```text
.env (MODE=demo)
  → cek_koneksi / penyaring / signal_engine
  → apply_v3_order_fix (sekali, jika belum)
  → bersihkan ghost
  → uji 1 order (demo_phase7 --send)
  → DEMO_LOOP_EXECUTION_VERIFIED=on
  → uji_demo.py --days 14 --send-demo --refresh
```

Jangan campur state Paper (`state.json`) dengan state Demo (`demo_test_state.json`).

---

## Troubleshooting cepat

| Gejala | Penyebab umum | Perbaikan |
|--------|----------------|-----------|
| `40034 Parameter cross does not exist` | `marginMode: "cross"` (bukan v3) | `python apply_v3_order_fix.py` |
| Order selalu ditolak / ghost | Submit gagal atau limit sisa di exchange | `python bersihkan_ghost_demo.py --cancel --clear-state` |
| Runner masih menjalankan Paper | Unified lama | `python apply_strip_paper.py` |
| CFG pending di `paper.py --status` | Ghost **Paper**, bukan Demo | Abaikan untuk uji Demo, atau kelola terpisah |

Detail: lihat `BITGET_V3_ORDER_FIX.md`, `DEMO_ONLY.md`, `PATCH_DEMO_FIX.md`.

---

## Struktur folder (inti)

```text
Bot-Tree/
├── config.py              # semua pengaturan dari .env
├── env.example            # salin → .env
├── indikator.py           # tren, ATR, grid
├── signal_engine.py       # tulis signal.json
├── penyaring.py           # universe → daftar_40.json
├── risk.py                # sizing + auto-bump notional
├── bitget_orders.py       # validasi market / future-swap
├── demo_phase7.py         # preflight + kirim 1 order Demo (UTA v3)
├── uji_demo.py            # entrypoint Demo murni
├── uji_demo_unified.py    # runner Demo (setelah strip paper)
├── bersihkan_ghost_demo.py
├── apply_v3_order_fix.py
├── apply_strip_paper.py
├── reset_demo_data.py
├── cek_koneksi.py / cek_risk_universe.py / cek_demo_siap.py
└── archive/               # skrip & dokumen lama (tidak dihapus)
```

---

## Persyaratan

- Python 3.10+
- `requirements.txt`: `ccxt`, `python-dotenv`, `pandas`, `requests`
- Akun Bitget **UTA Demo** — API key baca + trade (jangan withdraw)
- Jangan commit `.env` / API key

---

## Instalasi

### Termux (Android)

```bash
pkg update && pkg upgrade -y
pkg install python git nano python-cryptography -y
cd ~
# git clone https://github.com/Kukuhflaren/Bot-Tree.git
cd Bot-Tree
python -m venv --system-site-packages venv
source venv/bin/activate
pip install --no-deps ccxt
pip install python-dotenv certifi requests aiohttp yarl typing_extensions
cp env.example .env
nano .env
```

### Windows (CMD)

```bat
cd /d "path\to\Bot-Tree"
py -3.12 -m venv venv
call venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
copy env.example .env
notepad .env
```

Verifikasi:

```bash
python -c "import ccxt, requests, dotenv; print('dependensi OK')"
```

---

## Konfigurasi `.env` (penting)

Salin dari `env.example`. Parameter strategi **hanya** lewat `.env` (baca di `config.py`).

| Kelompok | Variabel | Contoh / default |
|----------|----------|------------------|
| Mode | `MODE` | `demo` |
| Demo | `DEMO_API`, `DEMO_CONFIRM` | `on`, `UJI_DEMO_SAYA_PAHAM` |
| Loop | `DEMO_LOOP_EXECUTION_VERIFIED` | `off` → `on` setelah uji manual |
| UTA | `BITGET_UTA` | `on` |
| Timeframe | `CANDLE_TIMEFRAME` | `5m` |
| Modal | `MODAL_DEMO_USDT` | `40` |
| Leverage | `LEVERAGE` | `4`–`10` |
| Risk | `RISK_PER_SETUP_PCT` | `2.5` |
| Notional Demo | `DEMO_NOTIONAL_MIN_MULT`, `DEMO_NOTIONAL_CAP_PCT` | `1.2`, `50` |
| Tren | `ADX_TREND_MIN`, `ADX_SIDEWAYS_MAX` | `18`–`20` |
| Grid | `GRID_SPACING_ATR`, `SL_BUFFER_ATR` | `0.45`, `0.35` |
| RR | `RR_MIN`, `FEE_ROUNDTRIP_PCT` | `1.1`, `0.12` |
| AI | `USE_AI` | `off` (disarankan saat uji Demo) |

Contoh minimal Demo:

```dotenv
MODE=demo
DRY_RUN=off
DEMO_API=on
DEMO_CONFIRM=UJI_DEMO_SAYA_PAHAM
DEMO_LOOP_EXECUTION_VERIFIED=off
BITGET_API_KEY=
BITGET_SECRET_KEY=
BITGET_PASSPHRASE=
BITGET_UTA=on
CANDLE_TIMEFRAME=5m
USE_AI=off
```

---

## Langkah menjalankan Demo

Jalankan dari folder project dengan **venv aktif**.

### 0 — Siapkan `.env` dan patch sekali

```bash
python apply_v3_order_fix.py    # marginMode crossed + TP/SL v3
python apply_strip_paper.py      # runner tanpa Paper/Phase 6
```

### 1 — Cek koneksi

```bash
python cek_koneksi.py
```

Harus: mode demo, login API OK, saldo Demo terlihat.

### 2 — Universe + risk

```bash
python penyaring.py
python cek_risk_universe.py
```

### 3 — Sinyal

```bash
python signal_engine.py
python -c "import json; s=json.load(open('signal.json')); print('bot_ready:', s.get('bot_ready_count')); print(s.get('rejection_counts'))"
```

Jika `bot_ready_count=0`, longgarkan sedikit di `.env` (mis. `ADX_TREND_MIN`, `RISK_ATR_MIN`).

### 4 — Bersihkan ghost (jika pernah gagal submit)

```bash
python bersihkan_ghost_demo.py              # laporan
python bersihkan_ghost_demo.py --cancel --clear-state
```

### 5 — Uji satu order Demo (manual)

Ganti angka dengan setup nyata dari `signal.json` / harga market:

```bash
python demo_phase7.py BTC LONG ENTRY SL TP NOTIONAL --send
```

Contoh konsep saja:

```bash
python demo_phase7.py BTC LONG 95000 94500 96000 20 --send
```

Periksa di **Bitget Demo**: order id, fill, TP/SL.  
Jika muncul `40034 Parameter cross` → patch v3 belum diterapkan.

### 6 — Loop Demo

Setelah uji manual lulus, di `.env`:

```dotenv
DEMO_LOOP_EXECUTION_VERIFIED=on
```

Lalu:

```bash
python uji_demo.py --once --send-demo --refresh
python uji_demo.py --days 14 --interval 300 --send-demo --refresh
```

Tanpa mengirim order:

```bash
python uji_demo.py --once
```

`Ctrl+C` hanya menghentikan proses lokal — order di exchange bisa tetap ada.

### 7 — Reset state Demo (opsional)

Akun Demo harus bersih (tanpa posisi/order), lalu:

```bash
python reset_demo_data.py --confirm RESET_DEMO_BERSIH
```

Backup ada di `demo_backups/`.

---

## Ringkasan perintah

| Tujuan | Perintah |
|--------|----------|
| Patch order UTA v3 | `python apply_v3_order_fix.py` |
| Runner tanpa Paper | `python apply_strip_paper.py` |
| Koneksi | `python cek_koneksi.py` |
| Universe | `python penyaring.py` |
| Sinyal | `python signal_engine.py` |
| Ghost Demo | `python bersihkan_ghost_demo.py --cancel --clear-state` |
| 1 order Demo | `python demo_phase7.py SYMBOL SIDE ENTRY SL TP NOTIONAL --send` |
| Loop Demo | `python uji_demo.py --days 14 --interval 300 --send-demo --refresh` |
| Reset state Demo | `python reset_demo_data.py --confirm RESET_DEMO_BERSIH` |

---

## Menuju Live (belum di runner default)

Baru setelah Demo stabil (order masuk, TP/SL, cancel, rekonsiliasi):

1. API key **live** (bukan Demo), izin trade tanpa withdraw  
2. `MODE=live` + `LIVE_CONFIRM=SAYA_PAHAM_RISIKONYA`  
3. Modal/risk kecil, `MAX_OPEN_TOKENS=1`  
4. Jangan campur Paper dengan live  

---

## File arsip

| Lokasi | Isi |
|--------|-----|
| `archive/` | skrip/tes lama |
| `docs/phases/` | catatan fase lama |
| `PHASE6.md` / `PHASE7.md` | dokumentasi historis |

Isi arsip **tidak dihapus**; jalur uji Demo tidak bergantung padanya.

---

## Peringatan

- Eksperimen, bukan nasihat keuangan.
- Paper ≠ Demo ≠ Live.
- Fee, funding, dan slippage bisa menghapus edge uji singkat.
- Jangan commit `.env` atau API key.
- Jangan aktifkan izin withdraw pada API key.
