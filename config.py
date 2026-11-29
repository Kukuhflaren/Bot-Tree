"""Pusat pengaturan Bot-Tree. SEMUA pengaturan trading dibaca dari file .env.

Cara mengubah pengaturan: edit .env saja (tidak perlu menyentuh kode).
Nilai di bawah ini hanya DEFAULT bila sebuah key tidak ada di .env.
Rahasia (API key, passphrase, token) juga hanya dari .env, tidak pernah ada di kode.

Lihat nilai aktif:  python config.py
"""
import os
import sys

from dotenv import load_dotenv

load_dotenv()  # membaca file .env di folder yang sama


def _siapkan_konsol() -> None:
    """Windows memakai cp1252 saat stdout di-pipe. UTF-8 mencegah UnicodeEncodeError pada log."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            continue


_siapkan_konsol()


# ---------------------------------------------------------------- helper
def _f(nama, default):
    """Baca angka desimal. Kosong/hilang -> default. Bukan angka -> berhenti dengan pesan jelas."""
    v = os.getenv(nama, "").strip()
    if v == "":
        return float(default)
    try:
        return float(v)
    except ValueError:
        raise SystemExit(f"Nilai {nama} di .env bukan angka: {v!r}")


def _i(nama, default):
    """Baca bilangan bulat (menerima '3' maupun '3.0')."""
    return int(_f(nama, default))


def _s(nama, default=""):
    return os.getenv(nama, default).strip()


def _onoff(nama, default="off"):
    return _s(nama, default).lower() == "on"


# ---------------------------------------------------------------- mode
# Mode: paper (simulasi lokal) | demo (akun demo Bitget) | live (uang asli)
MODE = _s("MODE", "paper").lower()
if MODE not in ("paper", "demo", "live"):
    raise SystemExit("MODE di .env harus paper, demo, atau live.")
if MODE == "live" and os.getenv("LIVE_CONFIRM", "") != "SAYA_PAHAM_RISIKONYA":
    raise SystemExit("MODE=live butuh LIVE_CONFIRM=SAYA_PAHAM_RISIKONYA di .env.")

CANDLE_TIMEFRAME = _s("CANDLE_TIMEFRAME", "5m").lower()
if CANDLE_TIMEFRAME not in ("5m", "15m", "30m"):
    raise SystemExit("CANDLE_TIMEFRAME di .env harus 5m, 15m, atau 30m.")

CANDLE_LIMIT = _i("CANDLE_LIMIT", 300)          # jumlah candle yang diambil per token

# ---------------------------------------------------------------- demo / paper
DEMO_API = _onoff("DEMO_API")
DEMO_CONFIRM = _s("DEMO_CONFIRM")
DEMO_LOOP_EXECUTION_VERIFIED = _onoff("DEMO_LOOP_EXECUTION_VERIFIED")
DEMO_MAKER_FEE_BPS = _f("DEMO_MAKER_FEE_BPS", 6)
DEMO_TAKER_FEE_BPS = _f("DEMO_TAKER_FEE_BPS", 6)
DEMO_MIN_NET_BPS = _f("DEMO_MIN_NET_BPS", 15)
DEMO_MAX_SPREAD_BPS = _f("DEMO_MAX_SPREAD_BPS", 10)
DEMO_MIN_BOOK_DEPTH_MULTIPLE = _f("DEMO_MIN_BOOK_DEPTH_MULTIPLE", 5)
DEMO_MAX_HOLD_HOURS = _f("DEMO_MAX_HOLD_HOURS", 5)
DEMO_BOOK_MAX_AGE_SECONDS = _f("DEMO_BOOK_MAX_AGE_SECONDS", 3)
PAPER_FILL_THROUGH_BPS = _f("PAPER_FILL_THROUGH_BPS", 1)          # typo os.get.env diperbaiki
PAPER_FILL_PARTICIPATION_PCT = _f("PAPER_FILL_PARTICIPATION_PCT", 1)
PAPER_SLIPPAGE_SL = _onoff("PAPER_SLIPPAGE_SL", "on")              # SL paper memakai ekstrem candle (realistis saat gap)
PAPER_SLIPPAGE_LIMIT_GAP = _onoff("PAPER_SLIPPAGE_LIMIT_GAP", "on")  # limit yang ditembus gap terisi di harga open

# ---------------------------------------------------------------- Bitget
BITGET_API_KEY = os.getenv("BITGET_API_KEY", "")
BITGET_SECRET_KEY = os.getenv("BITGET_SECRET_KEY", "")
BITGET_PASSPHRASE = os.getenv("BITGET_PASSPHRASE", "")
BITGET_UTA = _s("BITGET_UTA", "on").lower() != "off"

# ---------------------------------------------------------------- AI (opsional)
AI_PROVIDER = _s("AI_PROVIDER", "gemini").lower()
AI_ENABLED = _onoff("USE_AI")
AI_KEYS = {
    "gemini": os.getenv("GEMINI_API_KEY", ""),
    "claude": os.getenv("ANTHROPIC_API_KEY", ""),
    "grok": os.getenv("XAI_API_KEY", ""),
    "gpt": os.getenv("OPENAI_API_KEY", ""),
}
AI_MODEL = _s("AI_MODEL")
AI_MODEL_CARI = _s("AI_MODEL_CARI")
AI_MAX_CALLS_PER_DAY = _i("AI_MAX_CALLS_PER_DAY", 24)
AI_MAX_TOKENS_PER_HARI = _i("AI_MAX_TOKENS_PER_HARI", 30000)

# ---------------------------------------------------------------- Modal & Risk
MODAL_DEMO_USDT = _f("MODAL_DEMO_USDT", 40)
MODAL_LIVE_USDT = _f("MODAL_LIVE_USDT", 40)
MODAL_USDT = MODAL_LIVE_USDT if MODE == "live" else MODAL_DEMO_USDT
LEVERAGE = _f("LEVERAGE", 4)
RISK_PER_SETUP_PCT = _f("RISK_PER_SETUP_PCT", 2.5)

# ---------------------------------------------------------------- Strategi Trend Grid Sederhana
# Indikator
EMA_FAST = _i("EMA_FAST", 9)
EMA_SLOW = _i("EMA_SLOW", 21)
ATR_PERIOD = _i("ATR_PERIOD", 14)
ADX_PERIOD = _i("ADX_PERIOD", 14)
STRUCT_PIVOT_W = _i("STRUCT_PIVOT_W", 4)          # jendela pivot (candle kiri/kanan) untuk puncak & lembah

# Klasifikasi tren
ADX_TREND_MIN = _f("ADX_TREND_MIN", 20)           # ADX >= ini + struktur + EMA searah = tren
ADX_SIDEWAYS_MAX = _f("ADX_SIDEWAYS_MAX", 20)     # ADX < ini + tidak ada tren = sideways
RANGE_MIN_ATR = _f("RANGE_MIN_ATR", 2.0)          # lebar range (HH-HL) minimal untuk grid tren
EXTREME_BODY_ATR = _f("EXTREME_BODY_ATR", 2.5)    # body candle > ini x ATR = ekstrem

# Sideways (mode netral): trade di dalam range, sisi mengikuti posisi harga terhadap tengah range
SIDEWAYS_ENABLED = _onoff("SIDEWAYS_ENABLED", "on")
SIDEWAYS_LOOKBACK = _i("SIDEWAYS_LOOKBACK", 60)       # candle yang dipakai menentukan range
SIDEWAYS_RANGE_MIN_ATR = _f("SIDEWAYS_RANGE_MIN_ATR", 3.0)  # range sideways harus cukup lebar
SIDEWAYS_MIN_SWINGS = _i("SIDEWAYS_MIN_SWINGS", 2)    # minimal puncak & lembah yang menyentuh batas range
SIDEWAYS_TP = _s("SIDEWAYS_TP", "mid").lower()        # mid = tengah range | batas = sisi range berlawanan
if SIDEWAYS_TP not in ("mid", "batas"):
    raise SystemExit("SIDEWAYS_TP di .env harus mid atau batas.")

# Grid: deret aritmatika otomatis, jarak antar level = GRID_SPACING_ATR x ATR
GRID_SPACING_ATR = _f("GRID_SPACING_ATR", 0.5)
GRID_MAX_LEVELS = _i("GRID_MAX_LEVELS", 8)        # batas pengaman jumlah level (jumlah asli otomatis dari ATR)
NEAR_ATR_MULT = _f("NEAR_ATR_MULT", 3.0)          # level grid hanya sejauh ini x ATR dari harga
SL_BUFFER_ATR = _f("SL_BUFFER_ATR", 0.4)          # SL di luar HL/HH sejauh ini x ATR
TP_FRACTION_PER_LEVEL = _f("TP_FRACTION_PER_LEVEL", 1.0)  # 1.0 = satu TP utama menutup seluruh posisi

# Fee & syarat RR (setelah fee)
FEE_ROUNDTRIP_PCT = _f("FEE_ROUNDTRIP_PCT", 0.12)
RR_MIN = _f("RR_MIN", 1.0)
RISK_ATR_MIN = _f("RISK_ATR_MIN", 1.0)            # risk = (entry-SL)/ATR, disarankan 1.0 - 2.5
RISK_ATR_MAX = _f("RISK_ATR_MAX", 2.5)

# ---------------------------------------------------------------- Kompatibilitas lama
TP_PERCENT = _f("TP_PERCENT", 0.25)
SL_POINTS = _f("SL_POINTS", 0)
TP_MODE = _s("TP_MODE", "struktur").lower()
if TP_MODE not in ("sr_lawan", "struktur", "persen"):
    raise SystemExit("TP_MODE di .env harus sr_lawan, struktur, atau persen.")
TP_METHOD = _s("TP_METHOD", "sr").lower()
if TP_METHOD not in ("sr", "atr"):
    raise SystemExit("TP_METHOD di .env harus sr atau atr.")
TP_ATR_PERCENT = _f("TP_ATR_PERCENT", 100)
SL_METHOD = _s("SL_METHOD", "atr").lower()
if SL_METHOD not in ("sr", "atr"):
    raise SystemExit("SL_METHOD di .env harus sr atau atr.")
SL_ATR_PERCENT = _f("SL_ATR_PERCENT", 35)
SCORE_MIN = _f("SCORE_MIN", 35)
NEAR_SR_PERCENT = _f("NEAR_SR_PERCENT", 0.5)
NEAR_MODE = _s("NEAR_MODE", "atr").lower()
if NEAR_MODE not in ("atr", "persen"):
    raise SystemExit("NEAR_MODE di .env harus atr atau persen.")

# ---------------------------------------------------------------- Pengaman
MAX_DAILY_LOSS_USDT = _f("MAX_DAILY_LOSS_USDT", 2)
MAX_OPEN_TOKENS = _i("MAX_OPEN_TOKENS", 1)
DRY_RUN = _s("DRY_RUN", "on").lower() != "off"
MAX_CONSECUTIVE_LOSSES = _i("MAX_CONSECUTIVE_LOSSES", 3)
KILL_SWITCH = _onoff("KILL_SWITCH")
MAX_HOLD_HOURS = _f("MAX_HOLD_HOURS", 5)         # posisi yang SUDAH terisi ditutup paksa setelah ini (jam)
PENDING_TTL_MINUTES = _f("PENDING_TTL_MINUTES", 60)       # limit yang BELUM terisi dibatalkan setelah ini (menit)
PENDING_CANCEL_ATR = _f("PENDING_CANCEL_ATR", 5.0)        # limit dibatalkan bila harga menjauh sejauh ini x ATR dari level terdekat (otomatis >= NEAR_ATR_MULT + 1)
DEMO_GHOST_GRACE_SECONDS = _f("DEMO_GHOST_GRACE_SECONDS", 180)  # entri Demo tanpa bukti di exchange dibersihkan setelah ini (detik)
DEMO_SIGNAL_TRY = _i("DEMO_SIGNAL_TRY", 5)                # jumlah sinyal teratas (yang ada di market Demo) yang dicoba per siklus
DEMO_UNIVERSE_ONLY = _onoff("DEMO_UNIVERSE_ONLY", "on")   # MODE=demo: universe hanya token yang ada di market Demo Bitget
DEMO_BUMP_TO_MIN_NOTIONAL = _onoff("DEMO_BUMP_TO_MIN_NOTIONAL", "on")  # naikkan order ke minimum bursa (bila margin masih di bawah batas)
DEMO_MAX_MARGIN_PCT = _f("DEMO_MAX_MARGIN_PCT", 10)       # batas margin per order Demo, persen modal (pengaman saat dinaikkan ke minimum)

# ---------------------------------------------------------------- Penyaring / universe
PENYARING_VOL_MIN_USDT = _f("PENYARING_VOL_MIN_USDT", 1_000_000)
PENYARING_TOP_VOLUME = _i("PENYARING_TOP_VOLUME", 100)
JUMLAH_PER_SISI = _i("JUMLAH_PER_SISI", 20)
UBAH_MAKS_SKOR = _f("UBAH_MAKS_SKOR", 20)
UBAH_IDEAL_SKOR = _f("UBAH_IDEAL_SKOR", 4)
EXCLUDE_RWA = _s("EXCLUDE_RWA", "on").lower() != "off"
WATCHLIST_MODE = _s("WATCHLIST_MODE", "prefer").lower()
if WATCHLIST_MODE not in ("off", "prefer", "only"):
    raise SystemExit("WATCHLIST_MODE di .env harus off, prefer, atau only.")
WATCHLIST_FILE = _s("WATCHLIST_FILE", "watchlist.json")

_raw_bl = os.getenv("TOKEN_BLACKLIST", "")
TOKEN_BLACKLIST = [x.strip().upper() for x in _raw_bl.split(",") if x.strip()]


# ---------------------------------------------------------------- ringkasan: python config.py
_RAHASIA = ("BITGET_API_KEY", "BITGET_SECRET_KEY", "BITGET_PASSPHRASE")


def ringkasan() -> None:
    """Cetak pengaturan aktif. Rahasia hanya ditampilkan terisi / kosong."""
    print(f"Mode={MODE} | Timeframe={CANDLE_TIMEFRAME} | DRY_RUN={DRY_RUN}")
    print(f"Grid: jarak={GRID_SPACING_ATR}xATR (otomatis, maks {GRID_MAX_LEVELS} level, dalam {NEAR_ATR_MULT}xATR dari harga)")
    print(f"SL={SL_BUFFER_ATR}xATR | RR net min={RR_MIN} | risk ATR [{RISK_ATR_MIN}, {RISK_ATR_MAX}] | fee={FEE_ROUNDTRIP_PCT}%")
    print(f"Tren: ADX>={ADX_TREND_MIN}, EMA {EMA_FAST}/{EMA_SLOW} | Sideways: {'ON' if SIDEWAYS_ENABLED else 'OFF'} "
          f"(ADX<{ADX_SIDEWAYS_MAX}, range>={SIDEWAYS_RANGE_MIN_ATR}xATR, TP={SIDEWAYS_TP})")
    print(f"Modal={MODAL_USDT} USDT | leverage={LEVERAGE}x | risk/setup={RISK_PER_SETUP_PCT}% | hold maks={MAX_HOLD_HOURS} jam | "
          f"limit pending kedaluwarsa={PENDING_TTL_MINUTES:g} menit")
    for nama in _RAHASIA:
        print(f"  {nama}: {'terisi' if os.getenv(nama) else 'KOSONG'}")
    dari_env = [k for k in ("CANDLE_TIMEFRAME", "GRID_SPACING_ATR", "SL_BUFFER_ATR", "RR_MIN", "SIDEWAYS_ENABLED") if os.getenv(k) is None]
    if dari_env:
        print("  Key penting belum ada di .env (memakai default kode):", ", ".join(dari_env))


if __name__ == "__main__":
    ringkasan()
