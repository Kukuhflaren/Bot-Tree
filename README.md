# Bot-Tree v3

Bot trading otomatis untuk **Bitget USDT-M Perpetual Futures** (UTA v3),
menggabungkan **Grid** dan **Trend Following** dengan pemilihan token otomatis
dan **emergency halt** saat pasar tidak normal.

> ⚠️ **Status: DEMO ONLY.** Bot ini belum diuji live. Gunakan **Demo API Key**
> Bitget (`paptrading: 1`). Jangan jalankan dengan kredensial live sebelum
> melalui demo minimal 2 minggu tanpa anomali.

---

## Daftar Isi

1. [Apa yang Bot Ini Lakukan](#apa-yang-bot-ini-lakukan)
2. [Filosofi](#filosofi)
3. [Cara Kerja Singkat](#cara-kerja-singkat)
4. [Instalasi](#instalasi)
5. [Setup API Key Bitget Demo](#setup-api-key-bitget-demo)
6. [Konfigurasi .env](#konfigurasi-env)
7. [Cara Menjalankan](#cara-menjalankan)
8. [Parameter Penting](#parameter-penting)
9. [Emergency Halt](#emergency-halt)
10. [Troubleshooting](#troubleshooting)
11. [Roadmap](#roadmap)
12. [Peringatan](#peringatan)

---

## Apa yang Bot Ini Lakukan

Bot ini bekerja dalam 4 tahap, berulang setiap 60 detik:

1. **Scan pasar** — cek semua pair USDT-M di Bitget (~250 pair), buang yang likuiditasnya rendah, spread lebar, atau ATR terlalu kecil.
2. **Analisis token terpilih** — deteksi apakah token sedang
   **trending naik**, **trending turun**, atau **sideways** menggunakan struktur swing (HH/HL), EMA, dan ADX.
3. **Pasang grid** — buat level beli/jual otomatis berdasarkan support/resistance aktual, dengan spacing yang menjamin profit > fee.
4. **Emergency check** — kalau pasar bergerak abnormal (trend flip, crash 1 bar > 20%, mendekati likuidasi), bot **tutup semua
   posisi dan berhenti** untuk kamu review.

Bot **tidak** menebak harga. Bot **tidak** pakai AI. Bot hanya mengikuti
struktur pasar dan disiplin eksekusi.

---

## Filosofi

> **Bot ini bukan predator pasar. Ini petani yang tahu kapan menanam dan kapan berhenti.**

- Grid profit dari **osilasi** (pasar sideways).
- Trend profit dari **momentum** (pasar trending).
- Yang membunuh trader adalah **memaksakan strategi di kondisi yang salah**.

---

## Yang Berubah di v3 — Ringkasan Teknis

| Fitur | Fungsi Baru | Behavior |
|---|---|---|
| **Fill sync** | `sync_grid_fills()`, `calculate_tp_price()` | Setiap siklus, fetch `open_orders` + `history_orders`. Buy hilang → cek history → filled = place TP, cancel = reset. TP hilang → cycle complete, journal + PnL |
| **Inventory cap** | `grid_inventory_value()`, cek di `sync_grid_fills()` | Kalau `filled_value >= max_inv × 0.90` → cancel semua pending buy |
| **Trailing stop** | `update_trailing_stop()` | Setiap siklus sebelum place grid baru. Update stop dari ATR. Kalau hit → close posisi + journal |
| **Multi-token** | Loop `for symbol in symbols:` dengan `sym_state` terpisah | Setiap simbol punya state grid, trend, mode sendiri |
| **Order history** | `get_history_orders()` di `BitgetClient` | Fallback ke kosong jika endpoint beda |

---


## Cara Kerja Singkat

```
┌─────────────────────────────────────────────────┐
│  SCAN (tiap 8 bar)                              │
│  Filter 250+ pair → pilih 1 token terbaik       │
└──────────────────────┬──────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────┐
│  ANALISIS (per token)                           │
│  Deteksi: bullish / bearish / sideways          │
│  Bangun grid dari swing HH/HL aktual            │
└──────────────────────┬──────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────┐
│  EKSEKUSI                                       │
│  Bullish + sideways → grid beli                 │
│  Bearish + sideways → grid jual (short)         │
│  Sideways murni     → grid 2 arah (long+short)  │
└──────────────────────┬──────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────┐
│  EMERGENCY CHECK (setiap siklus, PALING DULU)   │
│  Trend flip? → close all                        │
│  Crash 1 bar > 20%? → close all + halt          │
│  Mendekati likuidasi? → close all + halt        │
└─────────────────────────────────────────────────┘
```
## Alur v3 — Satu Siklus

```
┌─────────────────────────────────────────────────────┐
│ 1. EMERGENCY CHECK (per simbol dengan posisi)      │
│    - Trend flip? → close + halt                     │
│    - Bar crash? → close + halt                      │
│    - Near liq? → close                              │
└──────────────────────┬──────────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────────┐
│ 2. BALANCE & DD                                     │
│    - DD > max? → close all + halt                   │
└──────────────────────┬──────────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────────┐
│ 3. RESCAN? (tiap N bar)                             │
│    - Fetch universe, filter, rank                   │
│    - Pilih top N (SCREENER_MAX_SYMBOLS)             │
└──────────────────────┬──────────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────────┐
│ 4. PER SIMBOL (loop N kali)                         │
│                                                      │
│  4a. SYNC FILLS                                     │
│      - Buy filled → place TP                        │
│      - TP filled → cycle complete, PnL, journal     │
│      - Inventory cap → cancel pending buys          │
│                                                      │
│  4b. ANALISIS ulang                                 │
│      - Regime masih sama? sync terus                │
│      - Regime berubah? cancel grid lama, place baru │
│                                                      │
│  4c. TRAILING STOP (jika ada posisi trend)          │
│      - Update stop                                  │
│      - Hit? → close + journal                       │
│                                                      │
│  4d. PLACE GRID (jika baru / mode berubah)          │
│      - Long / Short / Netral                        │
│      - Store order_ids                              │
└──────────────────────┬──────────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────────┐
│ 5. SUMMARY                                          │
│    - Total cycles, total PnL, save state            │
└─────────────────────────────────────────────────────┘
```

---

## Instalasi

### Opsi A — Termux (Android)

**Gunakan Termux dari F-Droid**

```bash
# 1. Update Termux
pkg update -y && pkg upgrade -y
pkg install -y git python clang rust make pkg-config libffi openssl binutils tmux

# 2. Clone repo
cd ~
git clone https://github.com/Kukuhflaren/Bot-Tree.git
cd Bot-Tree
git checkout Grid-loop

# 3. Install NumPy & Pandas dari Termux (JANGAN pip install)
pkg install python-numpy python-pandas

# 4. Buat venv dengan akses ke paket sistem
python -m venv venv --system-site-packages
source venv/bin/activate

# 5. Install library lain
pip install requests

# 6. Verifikasi
python -c "import numpy, pandas, requests; print('OK')"
```

### Opsi B — VPS/Linux (Ubuntu/Debian)

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-pip python3-venv git

cd ~
git clone https://github.com/Kukuhflaren/Bot-Tree.git
cd Bot-Tree
git checkout Grid-loop

python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install numpy pandas requests
```

---


## Konfigurasi .env

Copy template dan isi:

```bash
cp env.example .env
nano .env
```

### Minimal yang harus diisi:

```env
MODE=demo
BITGET_DEMO_KEY=your_demo_api_key
BITGET_DEMO_SECRET=your_demo_secret
BITGET_DEMO_PASS=your_demo_passphrase

MODAL=40
LEVERAGE=20
```

---

## Cara Menjalankan

### 0. Aktifkan venv

via Termux

```bash
cd ~/Bot-Tree
source venv/bin/activate
```

Prompt akan berubah jadi `(venv) ~/Bot-Tree $`.

via cmd

```bash
cd Bot-Tree
source venv/scripts/activate
```

## Test Plan — Verifikasi v3

### Test 1 — Connection + History Endpoint

```bash
python Bot-Tree_v3.py --test
```

Yang harus muncul:
```
Balance: {'USDT': 50.08}
Instruments: 250 pair
Tickers: 250 pair
BTCUSDT candles: 100 bar
History orders (BTCUSDT): X records
  Sample: orderId=... status=...
✅ CONNECTION OK
```

Kalau `History orders` gagal → fill sync akan tetap jalan tapi fallback (deteksi via positions). Bisa ditest dengan fill manual nanti.

### Test 2 — Scan + Multi-Token

```bash
# Set di .env dulu:
SCREENER_MAX_SYMBOLS=2

python Bot-Tree_v3.py --scan
```

Yang harus muncul:
```
Universe: 250 | ... | Kandidat: 30
Eligible: 5
PICKED: ['SOLUSDT', 'AVAXUSDT']   ← 2 simbol
```

Kalau tetap 1, cek `.env` — `SCREENER_MAX_SYMBOLS` mungkin tidak terbaca.

### Test 3 — Dry-Run 1 Siklus

```bash
python Bot-Tree_v3.py --once --dry-run
```

Yang harus muncul:
```
[EMERGENCY CHECK]
Equity: 40.00 | Peak: 40.00 | DD: 0.00%
🔍 RESCAN universe...
PICKED: ['SOLUSDT']
Trading 1 symbols: ['SOLUSDT']

── SOLUSDT ──
mode=tren label=bullish adx=28.3 skor=72
range $142.00 .. $156.00 (mid $149.00)
📊 GRID LONG placed: 3 buy levels
  → BUY SOLUSDT qty=0.014 @145.10
  → BUY SOLUSDT qty=0.014 @142.30
  ...

Summary: 0 cycles | total PnL $+0.0000
```

### Test 4 — Demo 1 Siklus (Order Real)

```bash
python Bot-Tree_v3.py --once --demo
```

**Cek di Bitget demo console:**
- Order limit muncul
- Order ID tercatat di `bot_state.json`

### Test 5 — Fill Sync (Manual)

```bash
# 1. Setelah order terpasang (dari test 4), buka Bitget demo UI
# 2. Manual close satu buy order (simulasi fill)
# 3. Jalankan sync
python Bot-Tree_v3.py --once --demo

# Expected log:
# ── SOLUSDT ──
#   🟢 BUY filled: 145.10 qty=0.014
#   → SELL SOLUSDT qty=0.014 @148.30 reduceOnly
#   📓 grid_buy_filled
```

### Test 6 — TP Fill (Manual)

```bash
# 1. Setelah TP terpasang, manual close TP di Bitget demo UI
# 2. Jalankan sync
python Bot-Tree_v3.py --once --demo

# Expected log:
#   🔵 TP filled: long entry=145.10 exit=148.30 PnL=$+0.045
#   ✅ Grid cycle SOLUSDT long: +$0.04
#   📓 grid_cycle_complete
```

### Test 7 — Inventory Cap

```bash
# Set di .env sementara:
GRID_MAX_INV=0.10
GRID_QTY_PCT=0.08

# Place grid, manual close 2 buy
python Bot-Tree_v3.py --once --demo

# Expected: pending buy di-cancel karena inventory > 90% cap
```

### Test 8 — Trailing Stop

```bash
# Set di .env:
TRAIL_ENABLED=true
TRAIL_ATR_MULT=3.0

# Place grid long, tunggu harga naik
python Bot-Tree_v3.py --loop --demo

# Expected: trailing stop naik setiap siklus saat harga naik
# 📈 Trail stop LONG: 145.10 → 146.20
```

### Test 9 — Multi-Token Loop

```bash
# Set .env:
SCREENER_MAX_SYMBOLS=2

python Bot-Tree_v3.py --loop --demo
```

Yang harus muncul:
```
Trading 2 symbols: ['SOLUSDT', 'AVAXUSDT']

── SOLUSDT ──
  mode=tren label=bullish adx=28.3
  📊 GRID LONG placed: 3 buy levels

── AVAXUSDT ──
  mode=netral label=sideways adx=18.5
  📊 GRID NETRAL placed: 2 buy + 2 sell
```

---

## Parameter Penting

### Yang paling sering diubah

| Parameter | Default | Arti |
|---|---|---|
| `MODAL` | 40 | Modal USDT |
| `LEVERAGE` | 20 | Leverage (tidak ada guard) |
| `GRANULARITY` | 15m | Timeframe candle |
| `CANDLE_LIMIT` | 800 | Jumlah bar untuk analisis |
| `SCREENER_MAX_SYMBOLS` | 1 | Jumlah token yang ditradingkan |
| `MAX_DD` | 0.20 | Halt jika DD > 20% |

### Kenapa CANDLE_LIMIT=800?

- EMA(200) butuh minimal **600 bar** untuk konvergen
- ADX butuh **300+ bar** untuk stabil (double Wilder smoothing)
- Swing detection butuh **500+ bar** untuk 3+ swing per sisi
- 800 adalah **sweet spot**: cukup untuk semua indikator, tidak overweight historis

**200 bar terlalu sedikit** (16 jam di 5m — cuma 1 sesi trading).
**1500 bar terlalu banyak** (5 hari — data lama tidak relevan).

### Kenapa GRANULARITY=15m (bukan 5m)?

| Timeframe | ATR% BTC | Spacing (ATR×2) | Net/cycle |
|---|---|---|---|
| 5m | ~0.4% | 0.8% | **+0.52%** ✓ marginal |
| 15m | ~1.0% | 2.0% | **+1.72%** ✓✓ |

Di 5m, BTC ATR% hanya 0.4%, jadi spacing grid jadi 0.8%, net profit per
cycle cuma 0.52% — **tipis banget** dan kena slippage dikit langsung rugi.
Di 15m margin lebih tebal.

**Kalau mau 5m**: ganti `GRANULARITY=5m` dan **naikkan** `GRID_SPACING_ATR`
ke `3.0` atau lebih. Bot akan otomatis **reject BTC** (karena `MIN_ATR_PCT`
tidak terpenuhi) dan hanya trade altcoin volatil.

---

## Emergency Halt

Bot punya **3 kondisi emergency** yang membuatnya otomatis berhenti:

### 1. Trend Flip

Posisi aktif **long**, tapi struktur pasar berubah jadi **bearish**
(LH+LL + EMA turun + ADX > 25). Atau sebaliknya.

**Aksi:** close semua posisi simbol itu, lalu **halt bot** (kalau
`EMERGENCY_HALT_AFTER=true`).

**Kenapa halt:** trend flip adalah kejadian langka yang menandakan
sesuatu berubah signifikan di pasar. Kamu harus review dulu.

### 2. Single Bar Crash

Satu candle turun > **20%** (atau adaptive: > **10× ATR** kalau
`EMERGENCY_USE_ADAPTIVE=true`).

**Aksi:** close semua posisi simbol itu, halt bot.

**Kenapa adaptive:** 20% fixed terlalu longgar untuk BTC. Adaptive 10×ATR
lebih responsif — kalau ATR saat itu 0.5%, trigger di 5% (BTC crash 5%
= krisis lokal).

### 3. Near Liquidation

Jarak harga mark ke harga likuidasi < **5%** (`EMERGENCY_NEAR_LIQ_DIST`).

**Aksi:** close posisi sebelum likuidasi.

**Kenapa:** lebih baik rugi 5% sekarang daripada likuidasi 100%.

### Setelah Halt

Bot **berhenti** sampai kamu jalankan:
```bash
python Bot-Tree_v2.py --resume
```

**Jangan resume tanpa review.** Cek:
- Log di `bot_journal.jsonl`
- Posisi di Bitget console
- Berita pasar (ada berita besar?)

---

## Troubleshooting

### `ModuleNotFoundError: No module named 'numpy'`

Kamu lupa aktifkan venv, atau venv tidak `--system-site-packages`.

```bash
deactivate 2>/dev/null
cd ~/Bot-Tree
rm -rf venv
python -m venv venv --system-site-packages
source venv/bin/activate
python -c "import numpy; print('OK')"
```

### `pip install numpy` gagal compile di Termux

**Jangan** `pip install numpy`. Pakai:
```bash
pkg install python-numpy
```

### `HTTP 400 invalid signature`

- Cek `BITGET_DEMO_PASS` — ini **passphrase**, bukan password login
- Cek jam HP: Settings → Date & Time → Automatic. Bitget butuh timestamp
  dalam 5 detik dari server

### `HTTP 400 paptrading header missing`

- Pastikan `MODE=demo` di `.env`
- Pastikan API key adalah **Demo API Key**, bukan Live

### `⚠ Tidak ada simbol eligible`

Scan tidak menemukan token yang lolos. Cek:

```bash
python Bot-Tree_v2.py --scan
# Lihat stats di atas: universe, vol rendah, ATR, dll
```

Solusi:
- Turunkan `MIN_VOL24_USDT` dari 50M ke 20M
- Turunkan `ADX_TREND_MIN` dari 25 ke 20
- Turunkan `MIN_ATR_PCT` dari 0.0084 ke 0.006 (tapi ini berisiko — margin
  per cycle jadi tipis)

**Kalau pasar sedang semuanya trending tinggi**, memang tidak ada token
yang cocok grid. Sabar, tunggu 1-2 jam lagi.

### Loop mati sendiri setelah beberapa jam (Termux)

Android kill Termux saat battery optimization aktif.

```bash
# Sebelum start loop
termux-wake-lock

# Matikan battery optimization untuk Termux di Settings Android
# Jangan swipe Termux dari recent apps
```

### Order reject `quantity too small`

Modal terlalu kecil untuk pair tertentu.

- Cek `minTradeUSDT` untuk pair tersebut
- Kalau min $5 dan slot kamu $1.6, tidak muat → bot sudah filter ini otomatis
- Kalau tetap reject, mungkin `sizeMultiplier` butuh presisi berbeda —
  laporkan bug

### Bot tidak pasang order meskipun `--scan` menemukan token

Cek log `--once --dry-run`:
- `layak=False`? → analisis menolak, lihat `alasan_tren`
- `grid=[]`? → range terlalu sempit
- `mode=skip`? → regime tidak cocok

Biasanya karena `SKOR_MIN` terlalu tinggi atau `ADX_TREND_MIN` tidak cocok
dengan kondisi pasar.

---

## Roadmap

### Sudah ada (v2)

- [x] Bitget UTA v3 client dengan signing
- [x] Screener otomatis (volume, spread, RWA, ATR)
- [x] Analisis tren (HH/HL, EMA, ADX)
- [x] Grid builder ATR-based dari swing
- [x] Mode: grid long, grid short, grid netral 2 arah
- [x] Emergency halt: trend flip, bar crash, near liq
- [x] Telegram alert
- [x] State persistence
- [x] Display posisi + liq price + entry price

### Belum ada (bisa ditambah nanti)

- [x] **Grid fill sync** — deteksi buy fill → place TP sell otomatis
      (PENTING: tanpa ini grid stuck setelah fill)
- [x] **Inventory cap enforcement** — config ada, logic belum
- [x] **Trailing stop** untuk trend mode
- [x] **Multi-timeframe** — 1 TF per run saat ini
- [x] **Backtest engine** — validasi parameter sebelum live
- [x] **Multi-token** — saat ini `SCREENER_MAX_SYMBOLS=1`

### Status demo kamu

- [ ] `--test` OK
- [ ] `--scan` menemukan token
- [ ] `--once --dry-run` OK
- [ ] `--once --demo` order muncul di Bitget demo
- [ ] `--loop --demo` 24 jam tanpa anomali
- [ ] `--loop --demo` 3 hari tanpa anomali
- [ ] Grid fill sync ditambahkan
- [ ] Baru bicara live

---

## Peringatan

### Yang perlu kamu tahu sejak awal

1. **Demo ≠ Live.** Fill rate di demo bisa berbeda dari live karena
   antrian order book. Setelah demo stabil 2 minggu, deploy live
   **5–10% modal** dulu.

2. **Jangan tuning saat posisi terbuka.** Stop bot, tuning, restart.

3. **Jangan override kill switch.** Kalau bot halt karena DD, review
   dulu — jangan langsung `--resume` berharap harga naik.

4. **Jangan tambah modal setelah loss.** Loss = sinyal evaluasi, bukan
   balas dendam.

### Disclaimer

Trading futures memiliki risiko tinggi. Bot ini disediakan untuk
edukasi. Gunakan dengan risiko sendiri. Jangan pakai uang yang tidak
siap hilang.

---

## Referensi

- [Bitget UTA v3 API Docs](https://www.bitget.com/api-doc/uta/intro)
- [Bitget Demo Trading](https://www.bitgetapps.com/api-doc/uta/quick-start)
  — header `paptrading: 1` wajib
- [Passivbot](https://github.com/enarjord/passivbot) — referensi grid bot
- [Freqtrade](https://www.freqtrade.io/) — referensi backtest framework

---

**Version:** 3.0
**Last updated:** 2026-12
**Mode:** Demo only — belum untuk live
```

---
