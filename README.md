# Bot-Tree v5.0 — Long/Short Martingale Grid berbasis Rezim HTF (Bitget USDT-M Futures, UTA v3)

Bot trading otomatis dengan satu strategi: **grid martingale satu arah (all-buy atau all-sell), 2–4 order per basket**.
Arah **long atau short ditentukan oleh rezim timeframe tinggi** (default 1 jam: EMA50/EMA200 + ADX). Bila rezim tidak jelas, bot **tidak trade**.
Ada dua file: `Bot-Tree.py` (bot) dan `backtest_tree.py` (backtest multi-aset, memakai logika strategi yang sama persis, termasuk rezim).

> ⚠️ **Status jujur.** v5 sudah berjalan di Bitget Demo (long dan short), dan logika alurnya diuji dengan bursa tiruan (mock) serta data sintetis. Tetapi strategi ini **belum dibuktikan untung di data pasar nyata**.
> Martingale punya bentuk hasil *menang kecil sering, kalah besar jarang*. Layak dipakai hanya jika **backtest data nyata** dan **demo** menunjukkan win-rate di atas titik impas (lihat bagian Backtest).
> Gunakan hanya uang yang siap hilang.

---

## 0. Perubahan dari v4.1

| Perubahan | Keterangan |
|---|---|
| **Rezim HTF sebagai penentu arah** | bullish kuat → hanya LONG, bearish kuat → hanya SHORT, selain itu → tidak trade |
| **Jalur "netral → short" dihapus** | v4.1 masih boleh short saat rezim netral; v5 tidak |
| **Strategi simetris** | `plan_basket`, `open_basket`, `tp_price_for`, `ensure_sl/ensure_tp`, `sync_basket`, `finalize_basket`, `chase_first_level`, guard likuidasi, dan `backtest_tree.py` semuanya dicerminkan untuk long |
| **Pembatalan level karena rezim berbalik** | level yang belum terisi dibatalkan bila rezim HTF berbalik melawan basket (posisi yang sudah terisi tidak ditutup) |
| **Backtest ikut rezim** | candle HTF diresample dari candle TF-entry; ada `--compare-regime` |
| **Env baru** | `REGIME_*`, `RSI_MAX_LONG`, `EXT_ABOVE_EMA_ATR` (lihat bagian 6) |

Catatan migrasi:
- **State lama (v4.1)** tidak punya field arah; basket lama otomatis dianggap **short**, jadi aman diteruskan. Meski begitu, sebaiknya tidak ada basket terbuka saat Anda berpindah versi.
- `plan_basket(...)` dan `tp_price_for(...)` sekarang mewajibkan argumen `side=` (keyword). Skrip pihak ketiga yang memanggilnya dengan signature lama akan error, bukan diam-diam menghitung short.
- Salin `env.example` terbaru ke `.env` Anda (atau tambahkan variabel baru). Tanpa itu, nilai default dipakai.

---

## 1. Cara kerja

```
Scan (tiap ~30 menit) → hitung rezim HTF per simbol → pilih simbol layak (arah dari rezim)
  → pasang basket 2–4 limit (SELL naik bertingkat untuk short, BUY turun bertingkat untuk long)
  level terisi → TP gabungan dari harga rata-rata + SL basket di luar level terakhir
  TP kena → selesai, cooldown singkat   |   SL kena → selesai, cooldown lebih lama
```

### Rezim HTF (penentu arah)

Rezim dihitung dari candle **yang sudah tutup** pada timeframe `REGIME_TF` (default `1h`), per simbol, lalu di-cache sampai bar HTF berikutnya tutup.

| Rezim | Syarat (semuanya, dan bertahan `REGIME_CONFIRM_BARS` bar HTF berturut-turut) | Aksi |
|---|---|---|
| **bullish_kuat** | EMA50 > EMA200, close > EMA200, ADX ≥ `REGIME_ADX_MIN`, +DI > −DI | hanya **LONG** |
| **bearish_kuat** | EMA50 < EMA200, close < EMA200, ADX ≥ `REGIME_ADX_MIN`, −DI > +DI | hanya **SHORT** |
| **netral** | selain di atas | **tidak trade** |

Selain rezim HTF, timeframe entry (default 5m) juga harus **searah**: long butuh EMA cepat > EMA lambat dan harga di atas EMA lambat, short sebaliknya. Tidak ada lagi jalur masuk saat TF entry netral.

Rezim dihitung **per simbol**, jadi BTC bisa long sementara altcoin short. Satu simbol hanya punya satu basket sekaligus.

### Basket

Contoh 3 order, jarak 1 ATR, pengali ×1,5:

| Level | **Short** (harga naik) | **Long** (harga turun) | Ukuran |
|---|---|---|---|
| 1 | harga + 0,25 ATR | harga − 0,25 ATR | 1,0 × |
| 2 | level 1 + 1 ATR | level 1 − 1 ATR | 1,5 × |
| 3 | level 2 + 1 ATR | level 2 − 1 ATR | 2,25 × |
| SL | level 3 + 1,5 ATR | level 3 − 1,5 ATR | menutup seluruh posisi |

- **Ukuran dihitung dari batas risiko**: rugi maksimum bila SL kena = `RISK_PCT` × equity (default 5%), dibatasi lagi oleh margin (`USABLE_PCT`). Kerugian maksimum basket diketahui sebelum order dipasang dan dicetak di log. Rumusnya identik untuk long dan short.
- **TP gabungan**: short = harga rata-rata − jarak, long = harga rata-rata + jarak, dengan jarak = max(`TP_ATR_MULT` × ATR, biaya + `TP_MIN_NET_PCT`). TP selalu menutup biaya + laba bersih minimum, dan dipasang ulang otomatis setiap level baru terisi.
- **SL basket** dipasang di exchange (`place-strategy-order`, tipe `tpsl`, mode `full`, trigger mark price) sesuai arah posisi. Ada **SL software cadangan** bila SL exchange gagal.
- **Break-even**: bila basket tertahan lebih dari `BE_AFTER_BARS` (default 36 bar = 3 jam), TP digeser ke titik impas + biaya, supaya tidak tersangkut lama.
- **Guard likuidasi**: bila SL lebih jauh dari 60% jarak ke likuidasi, jumlah order dikurangi atau simbol dilewati.

### Filter masuk (saling cermin)

| Filter | Short | Long |
|---|---|---|
| RSI | tolak bila RSI < `RSI_MIN_SHORT` (oversold) | tolak bila RSI > `RSI_MAX_LONG` (overbought) |
| Jauh dari EMA cepat | tolak bila harga sudah > `EXT_BELOW_EMA_ATR` × ATR **di bawah** EMA | tolak bila harga sudah > `EXT_ABOVE_EMA_ATR` × ATR **di atas** EMA |
| Gerak ekstrem baru | tolak setelah **pump** (`PUMP_ATR` × ATR dalam `PUMP_LOOKBACK` bar) | tolak setelah **dump** (kriteria yang sama ke arah turun) |
| Umum | ATR di luar `MIN_ATR_PCT`–`MAX_ATR_PCT`, gejolak baru, ATR melonjak, skor < `SCORE_MIN` | sama |

### Mode entry level-1 (`ENTRY_MODE`, default `hybrid`)

Hanya level-1 yang berubah; level 2..N selalu limit (maker).

| Mode | Perilaku | Fee level-1 |
|---|---|---|
| `limit_far` | limit jauh dari harga (`GRID_FIRST_OFFSET_ATR`, perilaku lama) | maker |
| `limit_near` | limit post-only tipis (`ENTRY_NEAR_OFFSET_ATR`): short **di atas ask**, long **di bawah bid** | maker |
| `market` | market langsung bila harga tidak lebih buruk dari level-1 sebesar `ENTRY_MAX_SLIP_BPS` (short: bid ≥ L1 − slip, long: ask ≤ L1 + slip) | taker + slippage |
| `hybrid` | limit post-only tipis; bila belum terisi `ENTRY_CHASE_SEC` detik → batalkan & market (syarat slippage sama) | maker, sebagian taker |

- Fallback market **tidak** dikirim bila: spread > `MAX_SPREAD_BPS`, harga sudah lari menjauh melewati batas slippage (short: turun, long: naik; limit tetap menunggu pantulan), atau limit ternyata terisi saat dibatalkan (dicek lewat posisi — tidak ada double-fill). Bila market gagal, basket dibatalkan.
- Entry dilewati bila harga live menyimpang > `ENTRY_STALE_ATR` × ATR dari harga sinyal, atau spread melebar.
- Rugi maksimum basket sudah menghitung skenario terburuk (fee taker + slippage di level-1), dan TP minimum otomatis naik sesuai porsi posisi yang masuk via market.
- Backtest: `python backtest_tree.py --compare-entry` membandingkan semua mode pada sinyal yang sama. Porsi limit tipis yang terisi maker di mode hybrid adalah **asumsi** (`BT_MAKER_FILL_PROB`); ukur dari log demo (hitung entry maker vs baris `⚡ ... MARKET`) lalu isi nilainya.

## 2. Pengaman

Prinsip tetap: **tren, rezim, dan gejolak tidak pernah menutup posisi yang sudah terisi.** Mereka hanya membatalkan order yang *belum* terisi dan menahan entry baru.

| Kondisi | Aksi |
|---|---|
| Tren **kuat melawan arah basket** terkonfirmasi `BULL_CONFIRM_BARS` (6) bar berturut-turut di TF entry (long: tren turun kuat, short: tren naik kuat) | batalkan order **yang belum terisi**. Posisi tetap dengan TP/SL |
| **Rezim HTF berbalik** melawan arah basket (long → bearish_kuat, short → bullish_kuat) | sama seperti di atas. Rezim *netral* tidak membatalkan apa pun |
| Gejolak (candle ≥ 5×ATR dan ≥ 1,5%) | sama seperti di atas, jeda 12 bar |
| Harga tembus SL basket | exchange menutup (SL software jika perlu): short bila harga naik, long bila harga turun |
| Jarak ke likuidasi < 4% | tutup posisi |
| 3 basket beruntun keluar bukan di TP | entry baru dijeda 48 bar |
| Rugi harian ≥ 8% | entry baru dihentikan sampai besok (`DAILY_ACTION=close` untuk tutup semua) |
| Drawdown dari puncak ≥ 20% | kill-switch: tutup semua + berhenti |

Konsekuensi yang perlu dipahami: bila rezim berbalik **setelah** level terisi, posisi itu tetap berjalan sampai TP, SL, atau guard likuidasi. Itulah risiko utama strategi ini (lihat bagian 9).

Indikator **hanya memakai candle yang sudah tutup** (tidak repaint) dan kausal (tanpa look-ahead). Order milik bot ditandai `clientOid` berawalan `bt`; order/posisi manual tidak disentuh (`--close-all` hanya menutup milik bot kecuali pakai `--everything`, dan menutup kedua arah).

## 3. Instalasi

```bash
git clone https://github.com/Kukuhflaren/Bot-Tree.git && cd Bot-Tree
python3 -m venv venv && source venv/bin/activate     # Windows: venv\Scripts\activate
pip install requests
cp env.example .env && nano .env
```
Termux: `pkg install python git` lalu langkah di atas. Hanya `requests` yang dibutuhkan (tanpa numpy/pandas).

**Pengaturan Bitget:** pakai **Hold Mode = Hedge** (wajib). API key perlu izin *UTA trade (read & write)*, **tanpa izin withdraw**. Untuk live, batasi key ke IP server Anda.

## 4. Urutan wajib sebelum live

```bash
python Bot-Tree.py --test                  # koneksi, hold mode, rezim BTC, contoh ukuran basket long & short
python Bot-Tree.py --test-order ETHUSDT    # pasang+batalkan order jauh untuk KEDUA arah (SELL di atas, BUY di bawah)
python Bot-Tree.py --scan                  # rezim, arah, dan alasan tiap kandidat lolos/gagal
python Bot-Tree.py --once --dry-run        # 1 siklus, hanya mencetak rencana
python Bot-Tree.py --loop --demo           # jalan di Bitget Demo — minimal 1–2 minggu
python Bot-Tree.py --stats                 # ringkasan hasil dari journal
```
Perhatikan saat demo, terutama basket pertama yang terisi **di masing-masing arah**: log `🛡 SL basket ... dipasang` harus muncul untuk long maupun short. Bila muncul `SL exchange gagal`, **jangan lanjut live** sebelum penyebabnya jelas.

**Live:** set `MODE=live`, `CONFIRM_LIVE=yes`, isi kunci live, lalu `python Bot-Tree.py --loop --live`. Mulai dengan modal kecil (5–10% dari rencana).

Perintah lain: `--status`, `--pause`, `--resume`, `--close-all [--demo|--live] [--everything]`, `--reset`, `--test-telegram`.

Menghentikan bot (Ctrl+C): order entry yang belum terisi ditarik; posisi yang sudah terisi tetap dijaga TP + SL di exchange. `FLATTEN_ON_SHUTDOWN=true` untuk menutup semuanya.

## 5. Backtest multi-aset

```bash
python backtest_tree.py --download --symbols auto:15 --days 90     # unduh top-15 volume → data/*.csv
python backtest_tree.py --data-dir data                            # jalankan (1 portofolio, banyak aset)
python backtest_tree.py --set regime_tf=30m                        # coba satu timeframe rezim
python backtest_tree.py --compare-regime 15m,30m,1h                # bandingkan rezim pada data & periode identik
python backtest_tree.py --compare-regime --set min_atr_pct=0.0016  # kombinasikan dengan override lain
python backtest_tree.py --compare-entry                            # bandingkan mode entry
python backtest_tree.py --optimize 60                              # cari parameter, train 60% / test 40%
```
- **Candle HTF diresample dari candle TF-entry** (tidak perlu unduhan terpisah). Setiap bar entry hanya memakai bar HTF yang **sudah tutup**, sehingga tidak ada look-ahead.
- **Masa pemanasan:** EMA200 HTF butuh data awal (kira-kira 15m ≈ 2,5 hari, 30m ≈ 5 hari, 1h ≈ 10 hari, 4h ≈ 40 hari). Simulasi baru dimulai setelah pemanasan; gunakan `--days 90` atau lebih bila membandingkan TF besar. Backtest memberi peringatan bila data terlalu pendek.
- Satu portofolio: equity, jumlah slot, batas harian, dan kill-switch dibagi semua aset.
- Simetri long/short: short terisi bila high ≥ level, long bila low ≤ level; SL, likuidasi, dan TP dicerminkan. Fill konservatif: SL dianggap lebih dulu bila SL & TP di bar yang sama; TP baru aktif bar setelah level terisi; TP harus ditembus, bukan sekadar disentuh. Funding rate **tidak** disimulasikan.
- Laporan: equity, max drawdown, win-rate vs **win-rate impas**, profit factor, hasil per aset, **hasil per arah (long/short)**, **persentase waktu di tiap rezim**, distribusi level terisi, walk-forward per lipatan, Monte Carlo. `backtest_trades.csv` punya kolom `side`.
- `--compare-regime` mencetak per timeframe rezim: porsi waktu long/short/netral, equity, max drawdown, jumlah basket, win-rate, profit factor, net long vs net short, dan jumlah keluar bukan-TP.
- Bisa memakai CSV sendiri (`data/SIMBOL_5m.csv`, kolom `t,o,h,l,c,v,q`, `t` = ms).
- `--synthetic N` hanya untuk menguji alat dengan data acak; hasilnya bukan bukti apa pun. (Pada data acak strategi ini rugi karena biaya — wajar; edge harus datang dari rezim dan filter entry di pasar nyata.)

**Cara membaca:** bandingkan *win-rate sekarang* dengan *win-rate impas*. Jika win-rate < impas atau lipatan walk-forward banyak yang negatif, strategi ini tidak layak live dengan parameter tersebut. Saat membandingkan rezim, lihat **kualitas** (profit factor, max drawdown, jumlah SL), bukan hanya return, dan pastikan **setiap arah punya sampel yang cukup**; periode yang didominasi satu arah tidak menguji arah lainnya. Untuk optimasi, hanya percaya parameter yang untung di **TRAIN dan TEST**.

## 6. Parameter penting (semua bisa di `.env`)

| Parameter | Default | Arti |
|---|---|---|
| `MODAL`, `LEVERAGE` | 40, 10 | modal acuan & leverage |
| `MAX_SYMBOLS` | 2 | basket aktif bersamaan (long dan short dihitung bersama) |
| `RISK_PCT` | 0.05 | rugi maks per basket (% equity) |
| `GRANULARITY` | 5m | timeframe entry |
| **`REGIME_TF`** | 1h | timeframe rezim (1h / 4h; juga 15m / 30m untuk uji). Harus lebih besar dari `GRANULARITY` |
| **`REGIME_EMA_FAST` / `REGIME_EMA_SLOW`** | 50 / 200 | EMA rezim |
| **`REGIME_ADX_MIN`** | 22 | ADX HTF minimum agar dianggap tren kuat |
| **`REGIME_CONFIRM_BARS`** | 2 | rezim harus bertahan segini bar HTF berturut-turut |
| **`REGIME_CANDLE_LIMIT`** | 500 | jumlah candle HTF yang diambil (≥ EMA lambat + 100) |
| `GRID_ORDERS` / `GRID_MULT` | 3 / 1.5 | jumlah order (2–4) / pengali ukuran |
| `ENTRY_MODE` | hybrid | limit_far / limit_near / market / hybrid |
| `ENTRY_NEAR_OFFSET_ATR` / `ENTRY_POST_ONLY` | 0.03 / true | jarak limit tipis dari book / post-only |
| `ENTRY_CHASE_SEC` / `ENTRY_MAX_SLIP_BPS` | 60 / 8 | tunggu sebelum market / batas slippage |
| `ENTRY_STALE_ATR` | 0.6 | batas penyimpangan harga live vs sinyal |
| `GRID_SPACING_ATR` | 1.0 | jarak antar level |
| `TP_ATR_MULT` / `TP_MIN_NET_PCT` | 0.8 / 0.001 | jarak TP / laba bersih minimum |
| `SL_BUFFER_ATR` | 1.5 | SL di luar level terakhir |
| `RSI_MIN_SHORT` / **`RSI_MAX_LONG`** | 38 / 62 | batas RSI untuk short / long |
| `EXT_BELOW_EMA_ATR` / **`EXT_ABOVE_EMA_ATR`** | 1.0 / 1.0 | batas jarak harga dari EMA cepat untuk short / long |
| `PUMP_LOOKBACK` / `PUMP_ATR` | 12 / 4.0 | tolak setelah pump (short) atau dump (long) |
| `BULL_CONFIRM_BARS` | 6 | konfirmasi tren kuat melawan basket (berlaku untuk kedua arah) |
| `MAX_DD` / `DAILY_LOSS_LIMIT` | 0.20 / 0.08 | kill-switch / batas harian |
| `MIN_ATR_PCT` / `MAX_ATR_PCT` | 0.25% / 2% | rentang volatilitas (ATR TF entry) |
| `CONFIRM_LIVE` | no | gerbang pengaman live |

Catatan:
- `LEVERAGE` tinggi membuat guard likuidasi mengurangi jumlah order atau menolak simbol. Dengan modal kecil, simbol yang min-order-nya besar otomatis dilewati (terlihat di `--scan`).
- **Menyetel `MIN_ATR_PCT` dan `REGIME_TF`.** Pada TF entry 5m, ATR banyak simbol likuid bisa di bawah 0,25% sehingga banyak yang ditolak "ATR terlalu kecil". Melonggarkan ke sekitar 0,15–0,16% masih masuk akal, tetapi jangan lebih rendah: biaya pulang-pergi membuat TP minimum sekitar 0,17% dari harga rata-rata, dan SL yang terlalu rapat dimakan slippage + fee taker. Alternatifnya naikkan `GRANULARITY` ke 15m. Rasio `REGIME_TF` terhadap `GRANULARITY` yang lazim 3–6× (5m→15m/30m); 12× (5m→1h) aman tetapi lebih sering netral. Putuskan lewat `--compare-regime` pada data Anda, jangan dari satu sesi demo saja.

## 7. Troubleshooting

- **`--scan` selalu kosong:** lihat kolom alasan. Yang paling sering: `rezim HTF netral — tidak trade`, `ATR ... terlalu kecil`, `TF entry belum searah rezim`, RSI overbought/oversold, atau modal terlalu kecil untuk min-order. Pasar tanpa tren kuat memang tidak menghasilkan kandidat.
- **Hanya satu arah yang pernah muncul:** wajar bila pasar sedang tren satu arah. Arah sebaliknya baru teruji saat rezim berbalik; jangan menyimpulkan kualitas long/short dari periode searah.
- **`SL exchange gagal`:** bot beralih ke SL software dan mengirim alert Telegram. Periksa izin API key, hold mode (harus Hedge), dan pesan error; uji di demo untuk **kedua arah**.
- **`order hantu ... dibatalkan`:** order berawalan `bt` yang tidak dikenal basket dibatalkan otomatis.
- **`rezim HTF gagal dibaca` / `rezim HTF tidak tersedia`:** data candle HTF kurang atau terlambat. Entry baru ditahan untuk simbol itu; basket yang sudah berjalan tetap dikelola.
- **`HTTP 400 invalid signature`:** cek passphrase dan jam perangkat (sinkron NTP).
- **State rusak / ingin mulai bersih:** `--close-all` lalu `--reset`.
- **Posisi tanpa basket (state hilang):** posisi di simbol milik bot diadopsi (arah dibaca dari posisi) dan diberi TP/SL baru.

## 8. Yang belum terverifikasi (periksa saat demo)

1. Parameter `marginMode` pada place-order dan pembacaan field instrumen (`quantityMultiplier` dll.) — ditulis sesuai dokumentasi UTA v3.
2. Pemasangan SL lewat `place-strategy-order` (`tpslMode=full`) pada posisi nyata, **untuk posSide long dan short**.
3. Pengunduh data backtest (`history-candles`); jika gagal, pakai CSV sendiri.
4. `timeInForce=post_only` untuk order BUY maupun SELL, dan `GET /market/tickers?symbol=` untuk bid/ask. `--test-order` menguji post-only di kedua arah; bila ditolak, set `ENTRY_POST_ONLY=false`.
5. Perhitungan PnL dari `fills` (bot mencetak sumber `[fills]` atau `[estimasi]`); angka resmi tetap riwayat equity Bitget.
6. Candle HTF live diambil langsung dari exchange (`REGIME_CANDLE_LIMIT`), sedangkan backtest meresample dari candle TF-entry. Selisihnya seharusnya sangat kecil, tetapi bandingkan rezim di `--scan` dengan hasil backtest pada tanggal yang sama.
7. Ringkasan `--stats` belum memisahkan hasil per arah; pisahkan sendiri dari `bot_journal.jsonl` (field `side` pada event `basket_closed`).

## 9. Peringatan

Trading futures berisiko tinggi, termasuk kehilangan seluruh modal. Martingale rentan terhadap pergerakan satu arah yang berkelanjutan: **short terhadap pump, long terhadap dump**. Rezim HTF mengurangi peluang masuk melawan tren, tetapi rezim bisa berbalik setelah level terisi, dan posisi yang sudah terisi tetap berjalan sampai TP, SL, atau guard likuidasi. Batas risiko per basket, SL, dan kill-switch mengurangi — bukan meniadakan — risiko itu. Jangan menambah modal setelah rugi, jangan mengubah parameter saat ada posisi, dan jangan menonaktifkan pengaman. Bukan nasihat keuangan.

**Versi:** 5.0 · **Update:** 2026-12
