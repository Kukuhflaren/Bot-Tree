# Bot-Tree v4 — Classic Range Grid (Bitget Futures)

Bot trading futures Bitget dengan strategi **classic range grid**: kotak harga tetap dari swing, level equidistant, buy low / sell high di dalam rentang, keluar saat breakout per simbol.

Default timeframe: **15m**. Exchange: **Bitget UTA** (demo / live).

---

## Fitur utama

| Fitur | Keterangan |
|--------|------------|
| **Range grid** | `range_low`–`range_high` dari swing + buffer ATR; level linspace; spacing fee-safe |
| **Arah** | Long / short dari tren (ADX + struktur); **netral** hanya saat sideways murni (butuh *hedge mode*) |
| **TP ladder** | Take-profit = level tetangga di grid, bukan sekadar ±ATR dari entry |
| **Breakout exit** | Harga keluar range ± buffer → close **hanya simbol itu** (bukan sweep massal) |
| **Hold on rescan** | Grid aktif tidak dicabut hanya karena ranking scan bergeser |
| **Stale limit cancel** | Order pending jauh dari harga dibatalkan |
| **Screener** | Volume, spread, ATR%, ADX, skor layak |
| **Backtest** | Simulasi OHLC offline + export CSV (satu / multi simbol) |
| **Safety** | Emergency bar, near-liq, DD limit, circuit breaker, dry-run |

Warisan stabilitas v3: rekonsiliasi posisi, PnL dari fills, hedge/one-way, time sync, Telegram.

---

## Persyaratan

- Python 3.10+ (disarankan 3.11+)
- Dependensi standar: `requests` (dan modul bawaan)
- Akun Bitget API (demo dan/atau live)
- Mode posisi **hedge** jika ingin grid netral (buy + sell)

```bash
pip install requests python-dotenv
# atau: pip install -r requirements.txt  (jika ada)
```

---

## Instalasi cepat

```bash
git clone https://github.com/Kukuhflaren/Bot-tree.git
cd Bot-tree
cp env.example .env
# Edit .env → isi BITGET_DEMO_* atau BITGET_API_KEY / SECRET / PASSPHRASE
```

Jalankan file utama:

```bash
python Bot-Tree.py --test
```

---

## Konfigurasi (`.env`)

Salin dari `env.example`. Parameter penting:

### Mode & modal

| Variabel | Default | Keterangan |
|----------|---------|------------|
| `MODE` | `demo` | `demo` atau `live` |
| `HOLD_MODE` | `hedge` | `hedge` / `one_way` / kosong (auto) |
| `MODAL` | `40` | Modal acuan USDT |
| `LEVERAGE` | `10` | Leverage |
| `MARGIN_MODE` | `isolated` | Disarankan isolated untuk live |

### Timeframe (v4 default 15m)

| Variabel | Default | Keterangan |
|----------|---------|------------|
| `GRANULARITY` | `15m` | Interval candle |
| `CANDLE_LIMIT` | `800` | Jumlah bar (API max ~1000) |
| `POLL_INTERVAL` | `60` | Detik antar siklus loop |
| `RESCAN_AFTER_BARS` | `4` | Rescan ~ setiap 1 jam @15m |

### Classic range grid

| Variabel | Default | Keterangan |
|----------|---------|------------|
| `USE_RANGE_GRID` | `true` | `false` = legacy near-price grid |
| `RANGE_BUFFER_ATR` | `0.4` | Buffer di luar swing |
| `MIN_RANGE_ATR_V4` | `3.5` | Lebar minimum range (× ATR) |
| `MIN_SPACING_ATR` | `0.7` | Jarak antar level minimum |
| `FEE_SAFETY_MULT` | `2.0` | Spacing ≥ fee × multiplier |
| `MIN_GRIDS` / `MAX_GRIDS` | `4` / `8` | Jumlah segmen grid |
| `MAX_OPEN_ENTRIES` | `3` | Maks entry terbuka per sisi |
| `BREAKOUT_BUFFER_ATR` | `0.5` | Buffer breakout |
| `BREAKOUT_HALT_BOT` | `false` | `true` = halt global saat breakout |
| `HOLD_GRID_ON_RESCAN` | `true` | Jangan cabut grid aktif saat rescan |
| `STALE_ATR_MULT` | `2.5` | Batas jarak cancel limit stale |

### Screener & risiko

| Variabel | Default |
|----------|---------|
| `HARD_MAX_SYMBOLS` | `2` |
| `SCORE_MIN` | `40` |
| `ADX_TREND_MIN` | `22` |
| `ADX_SIDEWAYS_MAX` | `20` |
| `MAX_DD` | `0.15` |
| `DAILY_DD_LIMIT` | `0.06` |

Isi `TELEGRAM_TOKEN` + `TELEGRAM_CHAT_ID` untuk notifikasi.

---

## Perintah CLI

### Koneksi & diagnostik

```bash
python Bot-Tree.py --test              # tes API
python Bot-Tree.py --test-telegram     # tes Telegram
python Bot-Tree.py --diagnose          # cek posisi / order / state
python Bot-Tree.py --status            # status bot
```

### Scan

```bash
python Bot-Tree.py --scan              # screener ringkas
python Bot-Tree.py --scan-full         # laporan detail
```

### Trading

```bash
python Bot-Tree.py --once --dry-run    # satu siklus, tanpa order
python Bot-Tree.py --once --demo       # satu siklus, order demo
python Bot-Tree.py --loop --demo       # loop kontinu demo
python Bot-Tree.py --loop --live       # ⚠ live nyata

python Bot-Tree.py --pause
python Bot-Tree.py --resume
python Bot-Tree.py --close-all --demo  # tutup semua posisi bot
python Bot-Tree.py --reset             # hapus state file
```

Tanpa `--demo` / `--live`, flag trading cenderung **dry-run** (aman).

### Replay sinyal (tanpa PnL)

```bash
python Bot-Tree.py --replay BTCUSDT
```

### Backtest range grid

```bash
# Satu simbol → print hasil + CSV trades
python Bot-Tree.py --backtest BTCUSDT
python Bot-Tree.py --backtest ETHUSDT --bars 800

# Multi simbol eksplisit
python Bot-Tree.py --backtest BTCUSDT,ETHUSDT,SOLUSDT

# Top dari screener (atau state)
python Bot-Tree.py --backtest-multi --top 5 --bars 800

# Tanpa export CSV
python Bot-Tree.py --backtest-multi --top 3 --no-csv
```

**File CSV** (working directory):

- `backtest_trades_{SYMBOL}_{timestamp}.csv` — detail trade
- `backtest_trades_multi_{timestamp}.csv` — semua trade
- `backtest_summary_{timestamp}.csv` — ranking per simbol

Model fill: OHLC touch (entry/TP dari high-low bar), fee dari `MAKER_BPS` + `TAKER_BPS` + slippage. Maks ~1000 bar per simbol dari API Bitget (~10 hari @15m).

---

## Alur strategi (ringkas)

```
1. Screener  → pair liquid, ATR & spread layak
2. analyze_token
     · tren jelas  → arah long/short + swing bounds
     · sideways murni → netral (buy < mid, sell > mid)
3. build_range_grid
     · range = swing ± buffer ATR
     · tolak jika terlalu sempit / spacing < fee×safety
     · levels = linspace; buy/sell sesuai arah
     · TP = level tetangga di ladder
4. place_grid_orders → limit di exchange
5. sync fills → cycle + PnL
6. breakout / emergency / stale cancel → close per simbol
7. HOLD_GRID_ON_RESCAN → grid aktif tidak diganti asal-asalan
```

---

## State & log

| File | Isi |
|------|-----|
| `bot_state_demo.json` / `bot_state_live.json` | State runtime |
| `bot_journal.jsonl` | Event (grid_decision, range_breakout, backtest, …) |

Jangan commit `.env` atau state berisi kunci API.

---

## Peringatan risiko

- Futures + leverage = risiko likuidasi. Mulai **demo** dan modal kecil.
- Backtest OHLC **bukan** jaminan hasil live (fill optimistis, tanpa funding/slippage orderbook).
- `HARD_MAX_SYMBOLS` rendah (default 2) disengaja agar eksposur terkontrol.
- Live: pastikan `MARGIN_MODE=isolated`, pahami `MAX_DD` / `DAILY_DD_LIMIT`.

---

## Struktur repo (inti)

```
Bot-Tree.py      # bot utama v4
env.example      # template konfigurasi
README.md        # dokumen ini
```

Branch / nama file historis (`Bot-Tree_v3.py`, dll.) boleh ada untuk arsip; **jalankan `Bot-Tree.py`**.

---

## Changelog singkat v4

1. Classic range grid (`build_range_grid`) menggantikan fokus near-price scalping  
2. TP ladder antar level grid  
3. Breakout exit **per simbol**  
4. Hold grid on rescan + cancel stale limit  
5. Logging keputusan grid (`grid_decision`)  
6. Default TF **15m** + parameter disetel ulang  
7. Backtest tunggal / multi + export CSV  

---

## Lisensi & kontribusi

Gunakan dengan tanggung jawab sendiri. Pull request untuk perbaikan bug, dokumentasi, dan uji parameter 15m sangat diterima.
