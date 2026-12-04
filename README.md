# Rencana Strategi Sistematis — Hybrid Grid + Trend

Dokumen ini adalah **konstitusi strategi**. Semua keputusan kode, parameter, dan perubahan harus merujuk ke sini. Kalau ada yang bertentangan antara dokumen ini dan instinct, **dokumen ini yang menang** — karena instinct berubah tiap hari, prinsip tidak.

---

## 1. Filosofi Inti

> **Bot ini bukan predator pasar. Bot ini adalah petani yang tahu kapan menanam dan kapan berhenti menanam.**

Tiga prinsip yang tidak boleh dilanggar:

| Prinsip | Artinya | Konsekuensi jika dilanggar |
|---|---|---|
| **Tidak melawan regime** | Grid hanya di RANGE, Trend hanya di TREND, HIGH_VOL = flat | Grid di trend = bunuh diri pelan-pelan |
| **Exit lebih cepat dari entry** | Keluar instan saat regime berubah, masuk setelah konfirmasi | Simetris = telat keluar grid saat crash |
| **Fee adalah musuh utama** | Setiap trade harus untung > 2× roundtrip cost | Cycle "profit 0.5%" dengan fee 0.14% = 78% profit hilang ke exchange |

Bot yang profit bukan bot yang paling banyak trade. Bot yang profit adalah bot yang **tahu kapan tidak trade**.

---

## 2. Arsitektur Tingkat Tinggi

```
┌─────────────────────────────────────┐
│                    SCREENER (tiap 8 bar)                    │
│  Filter 250+ pair → pilih 1-3 terbaik untuk kondisi pasar   │
│  Kriteria: volume, spread, ATR, min notional                │
└───────────────┬─────────────────────┘
                          ▼
┌─────────────────────────────────────┐
│              REGIME CLASSIFIER (per simbol)                 │
│  4 state dengan HYSTERESIS:                                 │
│  RANGE ←→ TREND_UP ←→ TREND_DOWN ←→ HIGH_VOL            │
└───────────────┬────────────────────┘
                           ▼
┌─────────────────────────────────────┐
│           TRANSITION MANAGER (asimetris)                    │
│  EXIT  : INSTAN (safety first)                              │
│  ENTER : 3 bar konfirmasi + 6 bar cooldown                  │
└───────────────┬─────────────────────┘
                           ▼
        ┌──────────┴───────────┐
        ▼                                     ▼
┌───────────┐               ┌───────────┐
│  TREND MODULE     │              │   GRID MODULE     │
│  EMA 20/50 cross  │              │  Buy limit levels │
│  + ATR trailing   │              │  + TP sell 1.2%   │
│  Risk 0.8%/trade  │              │  Max inv 40%      │
└─────┬─────┘               └───────────┘
          │                                    │
          └─────────┬────────────┘
                           ▼
┌─────────────────────────────────────┐
│                 RISK LAYER (selalu aktif)                   │
│  • Kill switch: DD > 20% → halt + flatten                   │
│  • Inventory cap: tidak beli di atas 40% equity              │
│  • Range break: harga keluar range → flatten                │
│  • Stale feed: data > 60s → skip eksekusi                   │
│  • Circuit breaker: 5 error berturut → pause 120s           │
└───────────────┬─────────────────────┘
                           ▼
┌────────────────────────────────────┐
│                 AUDIT & TELEMETRY                           │
│  Journal per bar (reason), latency, PnL attribution         │
└─────────────────────────────────────┘
```

---

## 3. Regime Detection — 4 State dengan Hysteresis

### Definisi State

| State | Kondisi | Modul Aktif | Alasan |
|---|---|---|---|
| **RANGE** | ADX < 20, ATR% < 85th percentile, EMA20 ≈ EMA50 | GRID | Harga osilasi, grid panen |
| **TREND_UP** | ADX > 25, EMA20 > EMA50 | TREND (long) | Momentum naik, ikuti |
| **TREND_DOWN** | ADX > 25, EMA20 < EMA50 | TREND (short) | Momentum turun, ikuti |
| **HIGH_VOL** | ATR% > 85th percentile | FLAT | Chaos, jangan trade |

### Mengapa Hysteresis Penting

Threshold tunggal `ADX > 25 = TREND` akan flip-flop di ADX 24-26:

```
Bar 1: ADX 24.8 → RANGE → buka grid
Bar 2: ADX 25.2 → TREND → flatten grid
Bar 3: ADX 24.9 → RANGE → buka grid lagi
Bar 4: ADX 25.1 → TREND → flatten lagi
```

4 bar, 4x fee, tanpa pernah profit. **Hysteresis** mencegah ini:

- RANGE → TREND: butuh ADX > **25** (threshold masuk)
- TREND → RANGE: butuh ADX < **20** (threshold keluar)

Jarak 5 poin antara masuk dan keluar = zona mati. ADX harus benar-benar turun di bawah 20 baru dianggap range lagi.

### Pseudocode

```
state = RANGE
untuk setiap bar:
  jika atr_pct > 0.85:
    state = HIGH_VOL
  elif state == HIGH_VOL dan atr_pct < 0.70:
    state = RANGE
  elif state == RANGE dan adx > 25:
    state = TREND_UP jika ema_fast > ema_slow else TREND_DOWN
  elif state == TREND_UP:
    jika adx < 20: state = RANGE
    elif ema_fast < ema_slow: state = TREND_DOWN
  elif state == TREND_DOWN:
    jika adx < 20: state = RANGE
    elif ema_fast > ema_slow: state = TREND_UP
```

---

## 4. Transisi Asimetris — Jantung Strategi

### Aturan

```
┌────────────────────────────────┐
│  EXIT: INSTAN                                       │
│  ─────────────────                       │
│  Begitu regime berubah dan modul aktif tidak cocok  │
│  → flatten SEKARANG, tanpa tunggu konfirmasi        │
│                                                      │
│  Alasan: safety > optimalitas. Grid yang telat      │
│  keluar saat trend crash bisa rugi 40% sebelum      │
│  "konfirmasi" muncul.                               │
└────────────────────────────────┘

┌────────────────────────────────┐
│  ENTER: KONFIRMASI                                  │
│  ─────────────────                       │
│  Butuh 3 bar konfirmasi + 6 bar cooldown            │
│  → cegah masuk ke fakeout                           │
│                                                      │
│  Alasan: ADX sering naik 1-2 bar lalu turun lagi.   │
│  Kalau langsung masuk trend saat ADX cross 25,      │
│  kamu masuk 3 trend palsu sebelum 1 trend benar.    │
└────────────────────────────────┘
```

### Mengapa Asimetris

Bayangkan simetris (enter + exit sama-sama tunggu 3 bar):

| Skenario | Simetris | Asimetris |
|---|---|---|
| Trend muncul | Tunggu 3 bar (sama) | Tunggu 3 bar |
| Trend palsu | Tunggu 3 bar, masuk, rugi | Tunggu 3 bar, masuk, rugi (sama) |
| **Crash dari range** | **Tunggu 3 bar = rugi 10-15%** | **Instan flatten = rugi 2-3%** |
| Whipsaw | Sama | Sama |

Asimetris **hanya** menguntungkan di skenario crash — dan crash adalah **satu-satunya** skenario yang bisa menghapus akun. Jadi asimetris selalu lebih baik.

### Cooldown Setelah Exit

Setelah DEACTIVATE, tunggu minimal 6 bar (1.5 jam di 15m) sebelum aktivasi modul apa pun. Ini mencegah "thrash" saat pasar transisi:

```
Bar 100: DEACTIVATE grid (range → trend)
Bar 101: ADX turun → RANGE lagi
Bar 102: Kalau tidak ada cooldown, buka grid lagi
Bar 103: ADX naik → flatten lagi
```

Cooldown 6 bar = filter "apakah pasar benar-benar settle di regime baru?"

---

## 5. Trend Module — Detail

### Entry Rule

Hanya masuk di **cross EMA20 / EMA50** di arah regime:

```
TREND_UP:   cross up   (ema_fast > ema_slow AND prev ema_fast <= prev ema_slow)
TREND_DOWN: cross down (ema_fast < ema_slow AND prev ema_fast >= prev ema_slow)
```

**Bukan** entry di "tengah trend" — itu butuh konfirmasi tambahan yang belum ada. Kalau ketinggalan cross, tunggu cross berikutnya. Trend panjang akan selalu punya cross berikutnya saat pullback.

### Position Sizing

```
qty = min(
    (equity × risk_per_trade) / (atr_stop_mult × ATR),
    equity × leverage / price
)
```

Dengan `risk_per_trade = 0.8%`:
- Equity $40, ATR $600, multiplier 2.5
- Stop distance = $1,500
- Risk = $0.32
- Qty = 0.32 / 1500 = 0.000213 BTC ≈ **$12.8 notional** (0.32× leverage)
- Cap leverage: aman

**Prinsip:** risk dollar per trade **konstan**. Kalau ATR naik 2×, posisi mengecil 2×. Ini yang membuat equity curve tidak meledak saat volatilitas naik.

### Exit Rule (3 kondisi)

1. **Trailing stop hit** — `low <= stop` untuk long, `high >= stop` untuk short
2. **Regime flip** — TREND_UP berubah ke TREND_DOWN (langka, tapi mungkin)
3. **DEACTIVATE** — regime berubah ke RANGE atau HIGH_VOL

### Trailing Stop

```
Long:  new_stop = max(old_stop, close - (trail_atr_mult × ATR))
Short: new_stop = min(old_stop, close + (trail_atr_mult × ATR))
```

Dengan `trail_atr_mult = 3.0`, stop mengikuti harga dengan jarak 3×ATR. **Tidak pernah mundur.** Ini yang mengubah trend panjang dari "profit di atas kertas" jadi "profit di kantong".

---

## 6. Grid Module — Detail
### 🕸️ Grid 3 Mode — Long / Short / Neutral

Desainnya:

#### Mode 1: Grid LONG (bullish )

```
Harga: 60,000
Level BUY  : 59,280 / 58,570 / 57,870 / 57,180 / 56,500
Level SELL : 60,720 (dari level 1 buy) / 60,000 (dari level 2 buy) / dst

Logika: beli bawah → jual atas → profit
Aktif saat: RANGE + global bias BULLISH
```

### Mode 2: Grid SHORT (bearish range)

```
Harga: 60,000
Level SELL : 60,720 / 61,440 / 62,160 / 62,880 / 63,600
Level BUY  : 59,280 (dari level 1 sell) / 60,000 (dari level 2 sell) / dst

Logika: jual atas → beli bawah → profit
Aktif saat: RANGE + global bias BEARISH
```

### Mode 3: Grid NEUTRAL (2-directional, sideways murni)

```
Harga: 60,000
Level SELL (di atas): 60,720 / 61,440 / 62,160
Level BUY  (di bawah): 59,280 / 58,570 / 57,870

Logika: 
  - Kalau harga naik ke 60,720 → SELL fill → TP buy di 60,000
  - Kalau harga turun ke 59,280 → BUY fill → TP sell di 60,000
  - Dua arah dapat profit dari osilasi
Aktif saat: RANGE + global bias NEUTRAL (pasar sideways murni)
```

### Level Construction

Geometric, bukan arithmetic:

```
buy_level_i  = center × (1 - spacing)^i   untuk i = 1..5
sell_level_i = center × (1 + spacing)^i   untuk i = 1..5
```

**Kenapa geometric:** BTC dari $50k ke $25k = -50%, sama dengan $5k ke $2.5k. Spacing harus persentase, bukan dollar absolut.

### Range Bounds (WAJIB)

```
lower_bound = range_low × (1 - 3%)    // buffer di bawah support
upper_bound = range_high × (1 + 3%)   // buffer di atas resistance

buy_level_i  hanya valid jika ≥ lower_bound
sell_level_i hanya valid jika ≤ upper_bound
```

Tanpa bounds, grid akan terus beli saat BTC crash dari $60k ke $20k. Bounds adalah **satu-satunya** alasan grid selamat dari crash 2022.

### Fee-Aware Validation

```
min_spacing = 2 × roundtrip_cost
            = 2 × (maker + taker + 2×slippage) / 10000
            = 2 × (2 + 6 + 6) / 10000
            = 0.28%

actual_spacing = 1.2%  ✓ (1.2% > 0.28%)
```

Jika `actual_spacing < min_spacing` → **JANGAN TRADE**. Setiap cycle akan rugi setelah fee.

Dengan spacing 1.2% dan fee 0.28%, profit per cycle = **1.2% - 0.28% = 0.92% net**. Dalam 10 cycle = 9.2%.

### TP (Take Profit) per Level

```
Setiap buy filled di level L:
  → place sell limit di L × (1 + spacing)
  → qty = qty buy yang filled
  → post_only (maker fee)
```

**Gap analysis**: kalau post_only reject (harga sudah di atas target), fallback ke:
- Cek profit aktual > `1.5 × roundtrip_cost`? Ya → market sell
- Tidak → hold, retry bar berikutnya

Ini mencegah orphan position yang stuck tanpa TP.

### Inventory Cap

```
max_inventory = equity × leverage × max_inventory_pct
              = $40 × 3 × 0.40
              = $48 notional

Setiap slot = equity × qty_per_grid_pct
            = $40 × 0.04
            = $1.6 notional

Max level bisa filled = 48 / 1.6 = 30 level
```

Dengan 5 level, tidak akan pernah kena cap. Tapi kalau `qty_per_grid_pct = 0.15`, cap akan kena di level 3, dan bot berhenti beli. **Ini disengaja** — mencegah "grid habiskan margin lalu margin call".

### Range Break Protection

Sebelum bar baru diproses, cek **candle yang sudah tutup** (bukan candle aktif):

```
closed_candle = df.iloc[-2]  // sudah tutup
low_px  = closed_candle['low']
high_px = closed_candle['high']

lower_break = range_low  × (1 - (range_buffer + break_buffer))
            = range_low  × (1 - 3.5%)
upper_break = range_high × (1 + (range_buffer + break_buffer))
            = range_high × (1 + 3.5%)

jika low_px < lower_break atau high_px > upper_break:
  → cancel semua open orders
  → market close semua posisi
  → set module = FLAT
  → tunggu regime baru
```

**Kenapa closed candle**: kalau pakai candle aktif, wick sementara bisa memicu flatten yang kemudian reversal. Banyak bot grid mati karena ini.

---

## 7. Risiko — 5 Lapis Pertahanan

| Lapis | Trigger | Aksi | Kenapa |
|---|---|---|---|
| **1. Fee validation** | spacing < 2× roundtrip | Refuse start | Cegah kerugian sistematis |
| **2. Range break** | harga keluar range ± 3.5% | Flatten modul | Cegah grid beli terus |
| **3. Inventory cap** | filled + pending > 40% equity × leverage | Refuse buy baru | Cegah habiskan margin |
| **4. Stale feed** | data > 60s | Skip eksekusi | Cegah trade data basi |
| **5. Kill switch** | DD > 20% | Halt + flatten semua | Cegah blow up |

### Circuit Breaker (bukan risk, tapi safety)

```
Jika 5 error API berturut-turut:
  → pause semua eksekusi 120 detik
  → set flag "manual_intervention_required = True"
  → log alert
  → setelah 120s, coba lagi (reset error counter)
```

Ini melindungi dari exchange outage. Lebih baik bot diam 2 menit daripada spam request dan kena rate limit 1 jam.

---

## 8. Screener — Pilih Token yang Tepat

### Kriteria Wajib Lolos

| Kriteria | Threshold | Alasan |
|---|---|---|
| **Pair** | USDT-M Perpetual | Hanya ini yang didukung Bitget futures |
| **Volume 24h** | > $50M (demo), > $200M (live) | Likuiditas untuk fill tanpa slippage ekstrem |
| **Spread** | < 5 bps | Fee tersembunyi di spread |
| **Min notional** | < slot_value × 0.9 | Kalau min order > slot, tidak muat |
| **ATR (15m)** | 0.5% – 3.0% | < 0.5% tidak ada profit, > 3% HIGH_VOL mati |
| **ADX match** | Grid: < 22, Trend: > 25 | Strategi harus cocok dengan kondisi |

### Scoring (untuk ranking)

```
score = volume_factor       (0-30 poin)
      + spread_factor       (0-10 poin)
      + regime_factor       (0-15 poin)

Pilih top N (default N=1 untuk modal < $100)
```

### Kapan Rescan

- Setelah 8 bar (2 jam di 15m)
- Setelah DEACTIVATE dari regime yang tidak cocok
- Setelah kill switch reset

**Bukan** setiap bar — itu 250 API call × 96 bar/hari = 24.000 call/hari. Kena rate limit dalam 2 jam.

---

## 9. Parameter Default (Starting Point)

```yaml
# Modal & leverage
capital_usdt:        40          # Bisa diubah
leverage:            3           # Jangan > 5 sampai live terbukti
margin_mode:         crossed

# Regime
adx_trend:           25
adx_range:           20
atr_pctile_high:     0.85
atr_pctile_restore:  0.70

# Transisi
confirmation_bars:   3
cooldown_bars:       6

# Trend
ema_fast:            20
ema_slow:            50
atr_stop_mult:       2.5
trail_atr_mult:      3.0
risk_per_trade:      0.008    # 0.8%

# Grid
grid_levels:         5
grid_spacing:        0.012    # 1.2%
qty_per_grid_pct:    0.04     # 4% equity/slot
max_inventory_pct:   0.40
range_lookback:      200
range_buffer_pct:    0.03

# Risk
max_total_dd:        0.20     # 20% = halt

# Screener
min_vol24_usdt:      50_000_000
max_spread_bps:      5
min_atr_pct:         0.5
max_atr_pct:         3.0
screener_max_symbols: 1        # naikkan hanya jika modal > 100
```

Parameter ini **belum dioptimasi**. Setelah demo stabil 2 minggu, baru pertimbangkan tuning. **Jangan tuning di hari pertama** — kamu akan overfit ke kondisi pasar hari itu.

---

## 10. Alur Eksekusi per Bar

```
1. Fetch candles + ticker
   ↓
2. Cek stale feed (> 60s?)
   YA → skip, tunggu bar berikutnya
   TIDAK → lanjut
   ↓
3. Hitung indikator (ATR, ADX, EMA, range)
   ↓
4. Klasifikasi regime (hysteresis)
   ↓
5. Cek range break (grid aktif?)
   YA → flatten, set FLAT
   ↓
6. Cek transition
   DEACTIVATE → cancel + close, tunggu cooldown
   ACTIVATE   → entry sesuai modul
   HOLD       → manage posisi aktif
   ↓
7. Manage trend (trailing stop, exit)
   ↓
8. Sync grid fills (detect buy fill → place TP)
   ↓
9. Record decision ke journal
   ↓
10. Save state
```

**Total: ~8 operasi per bar per simbol.** Tidak ada loop yang kompleks. Ini yang membuat strategi mudah di-debug dan diaudit.

---

## 11. Kriteria Sukses & Evaluasi

### Demo

| Metrik | Target | Kenapa |
|---|---|---|
| **Uptime bot** | > 95% | Kalau sering crash, ada bug |
| **Order fill rate** | > 70% dari limit yang terpasang | Di bawah itu, harga limit tidak realistis |
| **Fee aktual vs asumsi** | Selisih < 30% | Kalau jauh, model fee salah |
| **State consistency** | 100% (state = exchange) | Selisih = bug reconciliation |
| **Kill switch trigger** | 0× | Kalau trigger di demo, sizing terlalu agresif |
| **Regime detection akurat** | Bot transisi regime < 3 bar setelah manusia sadar | |
| **Grid cycle completion** | > 60% buy fill → TP fill | |
| **Trend hold duration** | Median > 5 bar (kalau < 2 bar, whipsaw) | |
| **Transition frequency** | < 10 transisi/minggu (kalau > 20, threshold salah) | |
| **Sharpe rolling** | > 0.5 | |

---

## 12. Prinsip yang Tidak Boleh Dilanggar

1. **Tidak pernah trade tanpa fee-aware validation.** Setiap start harus cek `spacing > 2 × roundtrip`.
2. **Tidak pernah override kill switch.** Kalau DD > 20% dan bot halt, jangan "reset karena yakin besok naik". Kill switch adalah **kontrak**, bukan saran.
3. **Tidak pernah skip demo untuk live langsung.** Demo membuktikan eksekusi, live membuktikan uang. Urutannya tidak bisa dibalik.
4. **Tidak pernah trade > 1 simbol dengan modal < $100.** Di bawah $100, satu simbol fokus. Multi-simbol = error kompleks.
5. **Tidak pernah tuning parameter saat posisi terbuka.** Tuning di tengah = data contaminasi. Stop bot, tuning, restart.
6. **Tidak pernah meninggalkan bot tanpa alert.** Kalau kamu tidak tahu bot mati, kamu tidak punya bot.
7. **Tidak pernah menambah modal setelah loss.** Loss = sinyal untuk evaluasi, bukan untuk "balas dendam" dengan modal lebih besar.
8. **Tidak pernah trade pair yang tidak lolos screener** karena "insting bilang bagus". Screener ada untuk memfilter bias emosional.

---

---

## Penutup

Kalau kamu hanya ingat satu hal dari dokumen ini, ingat ini:

> **Strategi ini menang karena tidak bermain di regime yang salah, bukan karena pintar di regime yang benar.**

Grid di range akan selalu profit — itu matematika. Trend follow di trend akan selalu profit — itu momentum. Yang membunuh trader adalah **memaksakan strategi di regime yang tidak cocok**.

Bot ini disiplin di situ.
