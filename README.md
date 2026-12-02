# Bot-Tree — Hybrid Grid + Trend Trading Bot

Bot trading otomatis untuk **Bitget USDT-M Perpetual Futures** via **UTA v3 API**,
menggabungkan strategi **Grid** (profit dari osilasi di pasar ranging) dan
**Trend Following** (profit dari pergerakan searah di pasar trending), dengan
**state machine transisi asimetris**: keluar instan saat regime berubah,
masuk setelah konfirmasi.

> ⚠️ **Status: DEMO ONLY.** Bot ini belum diuji untuk live trading. Gunakan
> Demo API Key Bitget. Jangan pernah menjalankan dengan kredensial live sebelum melalui demo trading minimal 4 minggu.

---

## ✨ Fitur Utama

- **Regime detection dengan hysteresis** — klasifikasi 4 regime
  (`TREND_UP`, `TREND_DOWN`, `RANGE`, `HIGH_VOL`) menggunakan ADX + ATR percentile,
  dengan threshold masuk/keluar berbeda untuk mencegah flip-flop.
- **Transisi asimetris** — `EXIT` instan (safety), `ENTER` butuh
  `confirmation_bars` + `cooldown_bars` (anti-whipsaw).
- **Trend module** — EMA crossover + ATR trailing stop.
- **Grid module** — limit buy di level bawah + TP sell otomatis, dengan
  **validasi fee-aware**: `grid_spacing` harus > 2× roundtrip fee, jika tidak
  setiap cycle pasti rugi fee.
- **Kill switch** — halt otomatis + flatten semua posisi jika drawdown
  melebihi `max_total_dd`.
- **State persistence** — `uji_demo_state.json` (crash-safe, terpisah dari
  state bot lama).
- **Bitget UTA v3 native** — signing HMAC-SHA256, header `paptrading: 1`
  untuk demo, endpoint `/api/v3/*`.

---

## 📁 Struktur File

```

Bot-Tree/
├── bot_tree.py              # Entry point utama (single-file runner)
├── archive/                 # File lama yang tidak dipakai
├── .env                     # Kredensial (JANGAN di-commit!)
├── env.example              # Template .env
└── README.md

```

## 🚀 Setup

### 1. Clone & Install

```bash
git clone https://github.com/Kukuhflaren/Bot-Tree.git
cd Bot-Tree
git checkout Grid-loop

python -m venv venv
source venv/bin/activate        # Linux/macOS
# venv\Scripts\activate         # Windows

pip install -r requirements.txt
```

Jika requirements.txt belum lengkap, install manual:

```bash
pip install requests pandas numpy matplotlib ccxt optuna python-dotenv
```

### 2. Buat Demo API Key Bitget
1. Login ke Bitget → switch ke Demo Trading
2. Buka API Key Management → Create Demo API Key
3. Simpan API Key, Secret Key, dan Passphrase

Dokumentasi resmi: untuk demo trading, API key harus Demo API Key,
dan setiap request REST harus menyertakan header paptrading: 1.

### 3. Konfigurasi .env

Salin env.example ke .env, lalu isi:

```env
# Mode: demo | live
MODE=demo

# Modal (USDT)
MODAL=40.0
LEVERAGE=3

# Bitget Demo API Key
BITGET_DEMO_KEY=your_demo_api_key
BITGET_DEMO_SECRET=your_demo_secret
BITGET_DEMO_PASS=your_demo_passphrase
```

⚠️ Jangan pernah commit .env ke repo. Pastikan .env ada di .gitignore.

---

🧪 Cara Menjalankan

Step 0 — Validasi Konfigurasi

```bash
python Bot-Tree_v1.py --validate
```

Harus menampilkan ✅ READY. Jika ada error fee-aware, perlebar HY_GRID_SPACING.

Step 1 — Test Koneksi (tidak kirim order)

```bash
python Bot-Tree_v1.py --test-connection
```

Expected output: Balance, Ticker, Instrument info, Candles, ✅ CONNECTION OK.

Step 2 — Dry-Run 1 Bar

```bash
python Bot-Tree_v1.py --symbol BTCUSDT --once --dry-run
```

Bot akan fetch candle, hitung regime, dan log aksi tanpa mengirim order.
Periksa output: Regime, Transition, ACTIVATE GRID atau ACTIVATE TREND.

Step 3 — Demo 1 Bar (kirim order ke server demo)

```bash
python Bot-Tree_v1.py --symbol BTCUSDT --once --demo
```

Order akan dikirim ke Bitget Demo. Cek di Bitget Demo Console
apakah order limit muncul.

Step 4 — Demo Loop (biarkan berjalan)

```bash
python Bot-Tree_v1.py --symbol BTCUSDT --loop --demo --interval 60
```

Monitor log tiap menit. Tekan Ctrl+C untuk stop.

Step 5 — Reset State (jika macet / kill switch aktif)

```bash
python Bot-Tree_v1.py --reset
```

---

🧠 Strategi: Hybrid Grid + Trend

Regime Detection

Regime Kondisi Modul Aktif
TREND_UP ADX > 25 dan EMA fast > EMA slow Trend (long)
TREND_DOWN ADX > 25 dan EMA fast < EMA slow Trend (short)
RANGE ADX < 20, ATR percentile rendah Grid (buy low, sell high)
HIGH_VOL ATR percentile > 0.85 FLAT (cash)

Transisi Asimetris

```
RANGE ──(ADX > 25, konfirmasi 3 bar)──▶ TREND
TREND ──(ADX < 20, INSTAN)──▶ RANGE
HIGH_VOL ──(ATR% < 0.70)──▶ RANGE
```

· EXIT dari GRID ke TREND: instan. Grid langsung di-flatten saat ADX naik,
  tanpa menunggu konfirmasi. Ini melindungi dari crash saat trend turun.
· ENTER ke TREND: butuh konfirmasi 3 bar + cooldown 6 bar. Mencegah masuk
  ke fakeout.

Fee-Aware Grid

Bitget futures standard: maker 0.02%, taker 0.06% (roundtrip ~0.12%).
Dengan slippage 3 bps per sisi, roundtrip cost ≈ 0.14%.

Aturan:

```
grid_spacing > 2 × roundtrip_cost
```

Jika grid_spacing = 1.2% dan roundtrip = 0.14%, maka 1.2% > 0.28% ✅.
Setiap cycle grid menghasilkan profit bersih setelah fee.

---

🛡️ Risk Management

Parameter Default Fungsi
max_total_dd 20% Kill switch: halt + flatten jika DD > 20%
daily_dd_limit 5% Batas DD harian (belum diimplementasi penuh)
risk_per_trade_trend 0.8% Risk per trade trend (dari equity)
max_inventory_pct 40% Max equity yang boleh jadi inventory grid
leverage 3× Leverage futures (bisa diubah)

---

⚠️ Batasan & Peringatan

1. Demo ≠ Live. Fill rate di demo bisa berbeda dari live karena antrian
   order book. Setelah demo stabil 4 minggu, deploy live dengan 5–10% modal
   dulu, bandingkan fill rate demo vs live.
2. Bitget USDT-M Futures hanya crypto perpetual. Tidak ada saham/komoditas/
   indeks sebagai USDT futures di Bitget. Yang tersedia adalah ratusan pair
   crypto (BTCUSDT, ETHUSDT, SOLUSDT, dll).
3. Regime detection lagging. ADX adalah indikator lagging. Kamu akan kadang
   kena 1–2 bar trend sebelum deteksi. Trailing stop di trend module mitigasi,
   tapi tidak menghilangkan.
4. Correlation risk. Jika trade multi-pair, BTC/ETH/SOL crash bersama.
   Hybrid di satu pair ≠ portfolio hedge.

---

🗺️ Roadmap

☑ Bitget UTA v3 client (signing + demo header)
☑ Regime detection dengan hysteresis
☑ TransitionManager (exit instan, enter konfirmasi)
☑ Trend module (EMA cross + trailing stop)
☑ Grid module (fee-aware spacing)
☑ Kill switch (max DD)
☐ Grid limit order placement (sebagian — perlu test di demo)
☐ Backtest engine (walk-forward OOS)
☐ Optuna hyperparameter optimization
☐ Multi-pair portfolio + correlation limit
☐ Paper trading harness (loop real-time)
☐ Live trading (setelah demo 4 minggu stabil)

---

🐛 Troubleshooting

Masalah Solusi
SyntaxError di CFG Perbaiki definisi CFG — lihat bagian "Known Issues"
ModuleNotFoundError: dotenv pip install python-dotenv
bitget_orders.client tidak ada Gunakan bot_tree.py (single-file), bukan runner lama
Order ditolak: precision Cek sizeMultiplier dan pricePlace dari get_instruments
paptrading header hilang Pastikan MODE=demo dan client dibuat dengan demo=True

---

📚 Referensi

· Bitget UTA v3 API Docs
· Bitget Demo Trading REST
  — header paptrading: 1 wajib untuk demo
· CCXT Bitget
· Passivbot — referensi grid bot
  untuk perpetual futures

---

📜 Lisensi

Lihat file LICENSE.

---

Disclaimer: Trading futures memiliki risiko tinggi. Bot ini disediakan
untuk tujuan edukasi. Gunakan dengan risiko sendiri.

```

