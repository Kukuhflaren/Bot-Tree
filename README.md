# Bot-Tree v4.1 — Short Martingale Grid (Bitget USDT-M Futures, UTA v3)

Bot trading otomatis dengan satu strategi: **grid martingale all-sell (short), 2–4 order per basket**.
Ada dua file: `Bot-Tree.py` (bot) dan `backtest_tree.py` (backtest multi-aset, memakai logika strategi yang sama persis).

> ⚠️ **Status jujur.** Logika alur sudah diuji dengan bursa tiruan (mock), tetapi **belum diuji di akun Bitget Anda dan belum dibuktikan untung di data pasar nyata**.
> Strategi martingale short punya bentuk hasil *menang kecil sering, kalah besar jarang*. Layak dipakai hanya jika **backtest data nyata** dan **demo** menunjukkan win-rate di atas titik impas (lihat bagian Backtest).
> Gunakan hanya uang yang siap hilang.

---

## 1. Cara kerja

```
Scan (tiap ~30 menit) → pilih simbol layak SHORT → pasang basket 2–4 SELL limit (naik bertingkat)
  level terisi → TP gabungan dari harga rata-rata + SL basket di luar level terakhir
  TP kena → selesai, cooldown singkat   |   SL kena → selesai, cooldown lebih lama
```

**Basket** (contoh 3 order, jarak 1 ATR, pengali ×1,5):

| Level | Harga | Ukuran |
|---|---|---|
| 1 | harga + 0,25 ATR | 1,0 × |
| 2 | level 1 + 1 ATR | 1,5 × |
| 3 | level 2 + 1 ATR | 2,25 × |
| SL | level 3 + 1,5 ATR | menutup seluruh posisi |

- **Ukuran dihitung dari batas risiko**: rugi maksimum bila SL kena = `RISK_PCT` × equity (default 5%), dibatasi lagi oleh margin (`USABLE_PCT`). Kerugian maksimum basket diketahui sebelum order dipasang dan dicetak di log.
- **TP gabungan** = harga rata-rata − max(`TP_ATR_MULT` × ATR, biaya + `TP_MIN_NET_PCT`). TP selalu menutup biaya + laba bersih minimum, dan dipasang ulang otomatis setiap level baru terisi.
- **SL basket** dipasang di exchange (`place-strategy-order`, tipe `tpsl`, mode `full`, trigger mark price). Ada **SL software cadangan** bila SL exchange gagal.
- **Break-even**: bila basket tertahan lebih dari `BE_AFTER_BARS` (default 36 bar = 3 jam), TP digeser ke titik impas + biaya, supaya tidak tersangkut lama.
- **Guard likuidasi**: bila SL lebih jauh dari 60% jarak ke likuidasi, jumlah order dikurangi atau simbol dilewati.

### Mode entry level-1 (`ENTRY_MODE`, default `hybrid`)

Hanya level-1 yang berubah; level 2..N selalu limit (maker).

| Mode | Perilaku | Fee level-1 |
|---|---|---|
| `limit_far` | limit jauh di atas harga (`GRID_FIRST_OFFSET_ATR`, perilaku lama) | maker |
| `limit_near` | limit post-only tipis di atas ask (`ENTRY_NEAR_OFFSET_ATR`) | maker |
| `market` | market langsung bila bid ≥ level-1 − `ENTRY_MAX_SLIP_BPS` | taker + slippage |
| `hybrid` | limit post-only tipis; bila belum terisi `ENTRY_CHASE_SEC` detik → batalkan & market (syarat slippage sama) | maker, sebagian taker |

- Fallback market **tidak** dikirim bila: spread > `MAX_SPREAD_BPS`, harga sudah lari turun melewati batas slippage (limit tetap menunggu pantulan), atau limit ternyata terisi saat dibatalkan (dicek lewat posisi — tidak ada double-fill). Bila market gagal, basket dibatalkan.
- Entry dilewati bila harga live menyimpang > `ENTRY_STALE_ATR` × ATR dari harga sinyal, atau spread melebar.
- Rugi maksimum basket sudah menghitung skenario terburuk (fee taker + slippage di level-1), dan TP minimum otomatis naik sesuai porsi posisi yang masuk via market.
- Backtest: `python backtest_tree.py --compare-entry` membandingkan semua mode pada sinyal yang sama. Porsi limit tipis yang terisi maker di mode hybrid adalah **asumsi** (`BT_MAKER_FILL_PROB`); ukur dari log demo (hitung entry maker vs baris `⚡ ... MARKET`) lalu isi nilainya.

## 2. Pengaman (versi baru)

Masalah lama: bot menutup posisi hanya karena struktur tren berubah kecil. Sekarang **tren dan gejolak tidak pernah menutup posisi**.

| Kondisi | Aksi |
|---|---|
| Tren naik **kuat** terkonfirmasi 6 bar berturut-turut (EMA, ADX, +DI/−DI) | batalkan order **yang belum terisi**, tahan entry baru. Posisi tetap dengan TP/SL |
| Gejolak (candle ≥ 5×ATR dan ≥ 1,5%) | sama seperti di atas, jeda 12 bar |
| Harga tembus SL basket | exchange menutup (SL software jika perlu) |
| Jarak ke likuidasi < 4% | tutup posisi |
| 3 basket beruntun keluar bukan di TP | entry baru dijeda 48 bar |
| Rugi harian ≥ 8% | entry baru dihentikan sampai besok (`DAILY_ACTION=close` untuk tutup semua) |
| Drawdown dari puncak ≥ 20% | kill-switch: tutup semua + berhenti |

Indikator **hanya memakai candle yang sudah tutup** (tidak repaint) dan kausal (tanpa look-ahead). Order milik bot ditandai `clientOid` berawalan `bt`; order/posisi manual tidak disentuh (`--close-all` hanya menutup milik bot kecuali pakai `--everything`).

## 3. Instalasi

```bash
git clone https://github.com/Kukuhflaren/Bot-Tree.git && cd Bot-Tree
python3 -m venv venv && source venv/bin/activate     # Windows: venv\Scripts\activate
pip install requests
cp env.example .env && nano .env
```
Termux: `pkg install python git` lalu langkah di atas. Hanya `requests` yang dibutuhkan (tanpa numpy/pandas).

**Pengaturan Bitget:** pakai **Hold Mode = Hedge**. API key perlu izin *UTA trade (read & write)*, **tanpa izin withdraw**. Untuk live, batasi key ke IP server Anda.

## 4. Urutan wajib sebelum live

```bash
python Bot-Tree.py --test                  # koneksi, hold mode, contoh ukuran basket
python Bot-Tree.py --test-order ETHUSDT    # pasang+batalkan 1 order jauh → uji format order (demo dulu)
python Bot-Tree.py --scan                  # lihat alasan tiap kandidat lolos/gagal
python Bot-Tree.py --once --dry-run        # 1 siklus, hanya mencetak rencana
python Bot-Tree.py --loop --demo           # jalan di Bitget Demo — minimal 1–2 minggu
python Bot-Tree.py --stats                 # ringkasan hasil dari journal
```
Perhatikan saat demo, terutama basket pertama yang terisi: log `🛡 SL basket ... dipasang` harus muncul. Bila muncul `SL exchange gagal`, **jangan lanjut live** sebelum penyebabnya jelas.

**Live:** set `MODE=live`, `CONFIRM_LIVE=yes`, isi kunci live, lalu `python Bot-Tree.py --loop --live`. Mulai dengan modal kecil (5–10% dari rencana).

Perintah lain: `--status`, `--pause`, `--resume`, `--close-all [--demo|--live] [--everything]`, `--reset`, `--test-telegram`.

Menghentikan bot (Ctrl+C): order entry yang belum terisi ditarik; posisi yang sudah terisi tetap dijaga TP + SL di exchange. `FLATTEN_ON_SHUTDOWN=true` untuk menutup semuanya.

## 5. Backtest multi-aset

```bash
python backtest_tree.py --download --symbols auto:15 --days 60     # unduh top-15 volume → data/*.csv
python backtest_tree.py --data-dir data                            # jalankan (1 portofolio, banyak aset)
python backtest_tree.py --optimize 60                              # cari parameter, train 60% / test 40%
python backtest_tree.py --set grid_orders=4 --set tp_atr_mult=1.0  # coba parameter lain
```
- Satu portofolio: equity, jumlah slot, batas harian, dan kill-switch dibagi semua aset.
- Fill konservatif: SL dianggap lebih dulu bila SL & TP di bar yang sama; TP baru aktif bar setelah level terisi; TP harus ditembus, bukan sekadar disentuh. Funding rate **tidak** disimulasikan.
- Laporan: equity, max drawdown, win-rate vs **win-rate impas**, profit factor, hasil per aset, distribusi level terisi, walk-forward per lipatan, Monte Carlo.
- Bisa memakai CSV sendiri (`data/SIMBOL_5m.csv`, kolom `t,o,h,l,c,v,q`, `t` = ms).
- `--synthetic N` hanya untuk menguji alat dengan data acak; hasilnya bukan bukti apa pun. (Pada data acak strategi ini rugi karena biaya — wajar; edge harus datang dari filter entry di pasar nyata.)

**Cara membaca:** bandingkan *win-rate sekarang* dengan *win-rate impas*. Jika win-rate < impas atau lipatan walk-forward banyak yang negatif, strategi ini tidak layak live dengan parameter tersebut. Untuk optimasi, hanya percaya parameter yang untung di **TRAIN dan TEST**.

## 6. Parameter penting (semua bisa di `.env`)

| Parameter | Default | Arti |
|---|---|---|
| `MODAL`, `LEVERAGE` | 40, 10 | modal acuan & leverage |
| `MAX_SYMBOLS` | 2 | basket aktif bersamaan |
| `RISK_PCT` | 0.05 | rugi maks per basket (% equity) |
| `GRID_ORDERS` / `GRID_MULT` | 3 / 1.5 | jumlah order (2–4) / pengali ukuran |
| `ENTRY_MODE` | hybrid | limit_far / limit_near / market / hybrid |
| `ENTRY_NEAR_OFFSET_ATR` / `ENTRY_POST_ONLY` | 0.03 / true | jarak limit tipis / post-only |
| `ENTRY_CHASE_SEC` / `ENTRY_MAX_SLIP_BPS` | 60 / 8 | tunggu sebelum market / batas slippage |
| `ENTRY_STALE_ATR` | 0.6 | batas penyimpangan harga live vs sinyal |
| `GRID_SPACING_ATR` | 1.0 | jarak antar level |
| `TP_ATR_MULT` / `TP_MIN_NET_PCT` | 0.8 / 0.001 | jarak TP / laba bersih minimum |
| `SL_BUFFER_ATR` | 1.5 | SL di luar level terakhir |
| `BULL_CONFIRM_BARS` | 6 | konfirmasi tren naik kuat |
| `MAX_DD` / `DAILY_LOSS_LIMIT` | 0.20 / 0.08 | kill-switch / batas harian |
| `MIN_ATR_PCT` / `MAX_ATR_PCT` | 0.25% / 2% | rentang volatilitas (ATR 5m) |
| `CONFIRM_LIVE` | no | gerbang pengaman live |

Catatan: `LEVERAGE` tinggi membuat guard likuidasi mengurangi jumlah order atau menolak simbol. Dengan modal kecil, simbol yang min-order-nya besar otomatis dilewati (terlihat di `--scan`).

## 7. Troubleshooting

- **`--scan` selalu kosong:** lihat kolom alasan. Sering karena ATR di luar rentang, tren naik kuat, atau modal terlalu kecil untuk min-order. Pasar sedang naik kuat = memang tidak ada yang layak short.
- **`SL exchange gagal`:** bot beralih ke SL software dan mengirim alert Telegram. Periksa izin API key, hold mode, dan pesan error; uji di demo.
- **`order hantu ... dibatalkan`:** order berawalan `bt` yang tidak dikenal basket dibatalkan otomatis.
- **`HTTP 400 invalid signature`:** cek passphrase dan jam perangkat (sinkron NTP).
- **State rusak / ingin mulai bersih:** `--close-all` lalu `--reset`.
- **Posisi tanpa basket (state hilang):** posisi di simbol milik bot diadopsi dan diberi TP/SL baru.

## 8. Yang belum terverifikasi (periksa saat demo)

1. Parameter `marginMode` pada place-order dan pembacaan field instrumen (`quantityMultiplier` dll.) — ditulis sesuai dokumentasi UTA v3, belum dicoba di akun Anda.
2. Pemasangan SL lewat `place-strategy-order` (`tpslMode=full`) pada posisi nyata.
3. Pengunduh data backtest (`history-candles`); jika gagal, pakai CSV sendiri.
4. Parameter `timeInForce=post_only` pada place-order dan `GET /market/tickers?symbol=` untuk bid/ask. `--test-order` kini ikut menguji post-only; bila ditolak, set `ENTRY_POST_ONLY=false`.
5. Perhitungan PnL dari `fills` (bot mencetak sumber `[fills]` atau `[estimasi]`); angka resmi tetap riwayat equity Bitget.

## 9. Peringatan

Trading futures berisiko tinggi, termasuk kehilangan seluruh modal. Martingale short rentan terhadap pump berkelanjutan; batas risiko per basket, SL, dan kill-switch mengurangi — bukan meniadakan — risiko itu. Jangan menambah modal setelah rugi, jangan mengubah parameter saat ada posisi, dan jangan menonaktifkan pengaman. Bukan nasihat keuangan.

**Versi:** 4.1 · **Update:** 2026-12
