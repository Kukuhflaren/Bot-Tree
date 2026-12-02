"""
BITGET UTA v3 — DEMO TRADING CLIENT + FEE-AWARE HYBRID
======================================================
Mode:
  - DRY RUN (default): hitung sinyal & log, tidak kirim order
  - DEMO: kirim ke Bitget demo
  - LIVE: hanya bila mode='live' dan dry_run=False
"""
import base64, hashlib, hmac, json, time, os, re, sys

from decimal import Decimal, ROUND_CEILING
from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from datetime import datetime

import requests

import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

import optuna
import argparse
import ccxt
import math
import warnings

from dotemv import load_dotenv

load_dotenv()  # membaca file .env di folder yang sama
warnings.filterwarnings ('ignore')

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


# ══════════════════════════════════════════════════
# CONFIG — semua bisa diubah (os.getenv hanya untuk api_key, secret, passphrase)
# ═══════════════════════════════════════════════════
CFG = {
     _MODE = "demo"
          if _MODE not in ("demo", "live"):
              raise SystemExit("MODE harus demo, atau live.")

     _MODAL_DEMO_USDT = 40.0
     _MODAL_LIVE_USDT = 40.0
     modal_usdt = _MODAL_LIVE_USDT 
          if _MODE == "live" else _MODAL_DEMO_USDT

     _GRID_INV = ""

     _GRID_INVESTMENT_USDT = float(_GRID_INV) 
         if _GRID_INV else _MODAL_DEMO_USDT

    "base_url':'https://api.bitget.com",   
 
    # ---------------------------------------------- mode
    # Mode: demo (akun demo Bitget) | live (uang asli)
    "mode": _MODE,
    "candle_timeframe": "5m",
    "candle_limit": 300,
    "candle_granularity" : "15m",

    # Bitget credentials demo (set via env)
    "api_key": os.getenv("BITGET_DEMO_KEY", ""),
    "secret": os.getenv("BITGET_DEMO_SECRET", ""),
    "passphrase": os.getenv("BITGET_DEMO_PASS", ""),

		# Bitget credentials live (set via env)
    "api_key": os.getenv("BITGET_API_KEY", ""),
    "secret": os.getenv("BITGET_SECRET_KEY", ""),
    "passphrase": os.getenv("BITGET_PASSPHRASE", ""),

    "bitget_uta": True,

    # --------------------------------------------- demo
    "demo_api": True,
    "demo_confirm": "UJI_DEMO_SAYA_PAHAM",

    "demo_loop_execution_verified": True,

    "demo_maker_fee_bps": 6.0,
    "demo_taker_fee_bps": 6.0,
    "demo_min_net_bps": 15.0,
    "demo_max_spread_bps": 10.0,

    "demo_min_book_depth_multiple": 5.0,
    "demo_book_max_age_seconds": 3.0,
    "demo_book_future_tolerance_seconds": 2.0,

    "paper_fill_through_bps": 1.0,
    "paper_fill_participation_pct": 1.0,
    "paper_slippage_sl": True,
    "paper_slippage_limit_gap": True,

    # -------------------------------------- AI (opsional)
    "ai_enabled": False,
    
    "ai_provider": "gemini",
  
    "ai_keys": {
        "gemini": os.getenv("GEMINI_API_KEY", ""),
        "claude": os.getenv("ANTHROPIC_API_KEY", ""),
        "grok": os.getenv("XAI_API_KEY", ""),
        "gpt": os.getenv("OPENAI_API_KEY", ""),
    },

    "ai_model": "gemini-3.5-flash-lite",

    "ai_max_calls_per_day": 24,
    "ai_max_tokens_per_hari": 30000,

    # ------------------------------------ Modal & Risk
    "modal_demo_usdt": _MODAL_DEMO_USDT,

    "modal_live_usdt": _MODAL_LIVE_USDT,

    "modal_usdt": _MODAL_USDT,

    "leverage": 10.0,
    "risk_per_setup_pct": 2.5,

    # ---------------------- Strategi Trend Grid Sederhana
    "atr_period": 14,
    "adx_period": 14,
    "struct_pivot_w": 4,

    "adx_trend_min": 20.0,
    "adx_sideways_max": 20.0,

    "range_min_atr": 2.0,
    "extreme_body_atr": 2.5,

    "near_atr_mult": 3.0,
    "sl_buffer_atr": 0.4,

    "tp_fraction_per_level": 1.0,
    "fee_roundtrip_pct": 0.12,

    "rr_min": 1.0,
    "risk_atr_min": 1.0,
    "risk_atr_max": 2.5,

    # ═══ Trend module ═══
    "ema_fast": 9,
    "ema_slow": 21,
    "atr_stop_mult": 2.5,
    "trail_atr_mult": 3.0,
		"risk_per_trade_trend" : 0.008,

    # ═══ Regime thresholds (hysteresis) ═══
    "adx_trend": 25,
    "adx_range": 20,
    "atr_pctile_high": 0.85,
		"atr_pctile_restore" : 0.70,


    "sideways_enabled": True,
    "sideways_lookback": 60,
    "sideways_range_min_atr": 3.0,
    "sideways_min_swings": 2,
    "sideways_tp": "mid",

    # ═══ Grid module — WAJIB fee-aware ═══
    "grid_levels": 5,
    "grid_spacing_default": 0.012,
    "qty_per_grid_pct": 0.04,
    "max_inventory_pct": 0.40,
    'range_lookback': 200,
    'range_buffer_pct': 0.03,

    "grid_spacing_atr": 0.5,
    "grid_max_levels": 8,
    "grid_spacing_min": 0.008,        # 0.8%

    # ═══ Transition — EXIT instan, ENTER konfirmasi ═══
    "confirmation_bars": 3,
    "cooldown_bars": 6,

    # ------------------------------ Kompatibilitas lama
    "tp_percent": 0.25,
    "sl_points": 0.0,
    "tp_mode": "struktur",
    "tp_method": "sr",
    "tp_atr_percent": 100.0,
    "sl_method": "atr",
    "sl_atr_percent": 35.0,
    "score_min": 40.0,
    "near_sr_percent": 0.5,
    "near_mode": "atr",

    # ----------------------------------------- Pengaman
    # ═══ Kill switch ═══
    "kill_switch": False,
    'max_total_dd': 0.20,
    "daily_dd_limit" : 0.05,
    'bars_per_year': 24 * 365,

    "max_daily_loss_usdt": 2.0,
    "max_open_tokens": 10,

    "dry_run": false,

    "max_consecutive_losses": 3,



    "max_hold_hours": 7.0,

    "pending_ttl_minutes": 60.0,
    "pending_cancel_atr": 5.0,

    "demo_ghost_grace_seconds": 180.0,

    "demo_signal_try": 5,

    "demo_universe_only": True,

    "demo_min_notional_usdt": 10.0,
    "demo_notional_min_mult": 1.2,
    "demo_notional_cap_pct": 50.0,

    # -------------------------- Penyaring / universe
    "penyaring_vol_min_usdt": 1_000_000.0,
    "penyaring_top_volume": 100,
    "jumlah_per_sisi": 20,
    "ubah_maks_skor": 20.0,
    "ubah_ideal_skor": 4.0,

    "exclude_rwa": True,

    "watchlist_mode": "prefer",
    "watchlist_file": "watchlist.json",
    "token_blacklist": [],

    # ----------------- Grid State Machine (grid_runner.py)
    "grid_count": 100,
    "grid_range_pct": 2.0,
    "grid_range_atr": 0.0,
    "grid_range_break_pct": 0.3,
    "grid_investment_usdt": _GRID_INVESTMENT_USDT,
    "grid_loop_interval_sec": 30,

    # ---------------------- Grid: Loop A / Loop B / Loop C
    "grid_pos_mode": "hedge",
    "grid_break_atr": 0.5,
    "grid_flatten_on_break": True,
    "grid_max_consec_errors": 5,
    "grid_health_every": 2,
    "grid_session_interval_sec": 900,

    "grid_cooldown_min": 30.0,
    "grid_min_session_min": 30.0,
    "grid_atr_change_pct": 50.0,
}

cfg = CFG
config = CFG
HYBRID = CFG


class OrderPlanError(ValueError):
    """Raised when an order plan cannot be safely constructed within budget/limits."""

def validate_all(c: Dict[str, Any] = CFG) -> bool:
    """Validasi dasar konfigurasi sebelum runner berjalan."""
    if c.get("mode") not in ("demo", "live"):
        print("[config] ❌ mode harus 'demo' atau 'live'")
        return False
    if float(c.get("leverage", 0)) <= 0:
        print("[config] ❌ leverage harus > 0")
        return False
    if not (0 < float(c.get("max_total_dd", 0)) < 1):
        print("[config] ❌ max_total_dd harus di antara 0 dan 1")
        return False
    if not c.get("dry_run") and c.get("mode") == "demo":
        if not (c.get("api_key") and c.get("secret") and c.get("passphrase")):
            print("[config] ⚠ Kredensial demo (BITGET_DEMO_*) masih kosong")
    return True

# ════════════════════════════════════════════════════
# FALLBACK ENGINE / MODULE (jika modul eksternal tidak ada)
# ════════════════════════════════════════════════════
class Module(str, Enum):
    TREND = "trend"
    GRID = "grid"


class _FallbackTransitionManager:
    def __init__(self, c: Dict[str, Any]):
        self.cfg = c
        self.active: Optional[Module] = None
        self._confirm_count = 0
        self._pending_regime: Optional[str] = None
        self._cooldown = 0

    def restore(self, snapshot: Optional[Dict[str, Any]]) -> None:
        if not snapshot:
            return
        act = snapshot.get("active")
        self.active = Module(act) if act in ("trend", "grid") else None
        self._confirm_count = int(snapshot.get("_confirm_count", 0))
        self._pending_regime = snapshot.get("_pending_regime")
        self._cooldown = int(snapshot.get("_cooldown", 0))

    def snapshot(self) -> Dict[str, Any]:
        return {
            "active": self.active.value if self.active else None,
            "_confirm_count": self._confirm_count,
            "_pending_regime": self._pending_regime,
            "_cooldown": self._cooldown,
        }

    def update(self, bar_idx: int, regime: str) -> Tuple[str, Optional[Module]]:
        if self._cooldown > 0:
            self._cooldown -= 1
            return "HOLD", self.active

        target = Module.TREND if regime == "trend" else (Module.GRID if regime == "range" else None)
        if self.active is not None and target is not None and target != self.active:
            prev = self.active
            self.active = None
            self._cooldown = int(self.cfg.get("cooldown_bars", 0))
            self._confirm_count = 0
            self._pending_regime = None
            return "DEACTIVATE", prev

        if self.active is None and target is not None:
            if self._pending_regime == regime:
                self._confirm_count += 1
            else:
                self._pending_regime = regime
                self._confirm_count = 1
            if self._confirm_count >= int(self.cfg.get("confirmation_bars", 1)):
                self.active = target
                self._confirm_count = 0
                self._pending_regime = None
                return "ACTIVATE", self.active

        return "HOLD", self.active


class _FallbackKillSwitch:
    def __init__(self, peak_equity: float, c: Dict[str, Any]):
        self.peak_equity = float(peak_equity or c.get("initial_capital", 1000))
        self.max_dd = float(c.get("max_total_dd", 0.20))
        self.halted = False

    def restore(self, snap: Optional[Dict[str, Any]]) -> None:
        if not snap:
            return
        self.peak_equity = float(snap.get("peak_equity", self.peak_equity))
        self.halted = bool(snap.get("halted", False))

    def snapshot(self) -> Dict[str, Any]:
        return {"peak_equity": self.peak_equity, "halted": self.halted}

    def update(self, equity: float) -> bool:
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.peak_equity > 0:
            dd = (self.peak_equity - equity) / self.peak_equity
            if dd >= self.max_dd:
                self.halted = True
        return self.halted


def _fallback_classify_regimes(df: pd.DataFrame, c: Dict[str, Any]) -> pd.DataFrame:
    out = df.copy()
    high = out["high"]
    low = out["low"]
    close = out["close"]
    tr = pd.concat([
        high - low,
        (high - close.shift(1)).abs(),
        (low - close.shift(1)).abs(),
    ], axis=1).max(axis=1)
    atr_series = tr.rolling(int(c.get("atr_period", 14))).mean()
    out["atr_pct"] = (atr_series / close.replace(0, np.nan)) * 100.0
    ema_f = close.ewm(span=int(c.get("ema_fast", 9)), adjust=False).mean()
    ema_s = close.ewm(span=int(c.get("ema_slow", 21)), adjust=False).mean()
    spread_pct = ((ema_f - ema_s).abs() / close.replace(0, np.nan)) * 1000.0
    out["adx"] = spread_pct.clip(0, 60).fillna(15.0)
    out["regime"] = np.where(
        out["adx"] >= float(c.get("adx_trend", 25)),
        "trend",
        np.where(out["adx"] <= float(c.get("adx_range", 20)), "range", "transition"),
    )
    return out


try:
    from hybrid_engine import classify_regimes, TransitionManager, KillSwitch
except ImportError:
    classify_regimes = _fallback_classify_regimes
    TransitionManager = _FallbackTransitionManager
    KillSwitch = _FallbackKillSwitch

# ════════════════════════════════════════════════════
# DATA BITGET UTA v3 CLIENT
# ════════════════════════════════════════════════════
class BitgetClient:
    def __init__(self, c: Dict[str, Any] = CFG):
        self.cfg = c
        self.base = c["base_url"]
        self.demo = bool(c.get("demo", c.get("mode") == "demo"))

    def _sign(self, secret: str, text: str) -> str:
        return base64.b64encode(
            hmac.new(secret.encode(), text.encode(), hashlib.sha256).digest()
        ).decode()

    def _prehash(self, ts: str, method: str, path: str, query: str = "", body: str = "") -> str:
        return ts + method.upper() + path + ("?" + query if query else "") + body

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
    ) -> Any:
        query = "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        raw_body = json.dumps(body, separators=(",", ":")) if body else ""
        ts = str(int(time.time() * 1000))

        headers = {
            "ACCESS-KEY": self.cfg["api_key"],
            "ACCESS-SIGN": self._sign(
                self.cfg["secret"],
                self._prehash(ts, method, path, query, raw_body),
            ),
            "ACCESS-TIMESTAMP": ts,
            "ACCESS-PASSPHRASE": self.cfg["passphrase"],
            "Content-Type": "application/json",
        }
        if self.demo:
            headers["paptrading"] = "1"

        url = self.base + path + ("?" + query if query else "")
        r = requests.request(
            method, url, data=raw_body or None, headers=headers, timeout=15
        )
        try:
            reply = r.json()
        except ValueError:
            reply = {}
        if r.status_code == 200 and reply.get("code") == "00000":
            return reply.get("data")
        raise RuntimeError(f"HTTP {r.status_code} {reply.get('code')}: {reply.get('msg')}")

    # ─–––––––––––––––––––––––––– Market data ───
    def get_instruments(self, category: str = "USDT-FUTURES") -> Any:
        return self._request("GET", "/api/v3/market/instruments", {"category": category})

    def get_ticker(self, symbol: str, category: str = "USDT-FUTURES") -> Any:
        return self._request(
            "GET", "/api/v3/market/tickers", {"category": category, "symbol": symbol}
        )

    @staticmethod
    def exchange_publik() -> ccxt.bitget:
        ex = ccxt.bitget({
            "enableRateLimit": True,
            "timeout": 20000,
            "options": {"defaultType": "swap"},
        })
        ex.has["fetchCurrencies"] = False
        return ex

    @staticmethod
    def ambil_candle(ex: ccxt.bitget, simbol: str, tf: str = "5m", limit: int = 300) -> List[Dict[str, Any]]:
        """Mengembalikan list candle (dict: t, o, h, l, c, v)."""
        galat = []
        for params in ({}, {"uta": CFG["bitget_uta"]}):
            try:
                baris = ex.fetch_ohlcv(simbol, tf, None, limit, params)
                return [
                    dict(t=r[0], o=r[1], h=r[2], l=r[3], c=r[4], v=r[5])
                    for r in baris
                ]
            except Exception as e:
                galat.append(f"{type(e).__name__}: {e}")
        raise RuntimeError(" | ".join(galat))

    # ───–––––––––––––––––––––––– Account ───
    def get_settings(self) -> Any:
        return self._request("GET", "/api/v3/account/settings")

    def set_leverage(self, symbol: str, leverage: Optional[float] = None) -> Any:
        lev = leverage or self.cfg["leverage"]
        body = {"category": "USDT-FUTURES", "symbol": symbol, "leverage": str(lev)}
        return self._request("POST", "/api/v3/account/set-leverage", body=body)

    # ───––––––––––––––––––––––––– Trading ───
    def place_order(
        self,
        symbol: str,
        side: str,
        pos_side: str,
        order_type: str,
        qty: Any,
        price: Optional[Any] = None,
        time_in_force: str = "gtc",
        client_oid: Optional[str] = None,
        reduce_only: str = "no",
    ) -> Any:
        body: Dict[str, Any] = {
            "category": "USDT-FUTURES",
            "symbol": symbol,
            "orderType": order_type,
            "qty": str(qty),
            "side": side,
            "posSide": pos_side,
            "timeInForce": time_in_force,
            "reduceOnly": reduce_only,
        }
        if price is not None:
            body["price"] = str(price)
        if client_oid:
            body["clientOid"] = client_oid
        return self._request("POST", "/api/v3/trade/place-order", body=body)

    def cancel_order(
        self,
        symbol: str,
        order_id: Optional[str] = None,
        client_oid: Optional[str] = None,
    ) -> Any:
        body: Dict[str, Any] = {"category": "USDT-FUTURES", "symbol": symbol}
        if order_id:
            body["orderId"] = order_id
        if client_oid:
            body["clientOid"] = client_oid
        return self._request("POST", "/api/v3/trade/cancel-order", body=body)

    def unfilled_orders(self, symbol: str) -> Any:
        return self._request(
            "GET", "/api/v3/trade/unfilled-orders", {"category": "USDT-FUTURES", "symbol": symbol}
        )


def _decimal(value: Any, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except Exception as exc:
        raise OrderPlanError(f"{label} must be a valid number") from exc
    if not result.is_finite():
        raise OrderPlanError(f"{label} must be finite")
    return result


def market_min_notional(market: dict[str, Any], price: float) -> Decimal | None:
    """Estimate one order's min notional using CCXT market limits."""
    px = _decimal(price, "price")
    if px <= 0:
        raise OrderPlanError("price must be greater than zero")
    limits = market.get("limits") or {}
    cost_min = (limits.get("cost") or {}).get("min")
    amount_min = (limits.get("amount") or {}).get("min")
    contract_size = _decimal(market.get("contractSize") or 1, "contractSize")
    candidates: list[Decimal] = []
    if cost_min is not None:
        candidates.append(_decimal(cost_min, "minimum cost"))
    if amount_min is not None:
        candidates.append(_decimal(amount_min, "minimum amount") * px * contract_size)
    return max(candidates) if candidates else None


def is_swap_future_market(market: dict[str, Any] | None) -> tuple[bool, str]:
    """True hanya untuk kontrak futures/swap (USDT-M), bukan spot/margin."""
    if not market:
        return False, "market kosong"
    if market.get("active") is False:
        return False, "market nonaktif"
    mtype = str(market.get("type") or "").lower()
    if mtype in ("spot", "margin", "option"):
        return False, f"type={mtype} (bukan future/swap)"
    if mtype in ("swap", "future", "futures", "contract"):
        return True, mtype or "swap"
    if market.get("swap") is True or market.get("future") is True:
        return True, "swap" if market.get("swap") else "future"
    if market.get("spot") is True:
        return False, "spot"
    return False, f"type tidak dikenali ({mtype or 'kosong'})"


def resolve_symbol_market(
    exchange: Any, symbol: str
) -> tuple[str | None, dict[str, Any] | None, str]:
    """Cari market di exchange.markets; coba normalisasi simbol Bitget swap."""
    markets = getattr(exchange, "markets", None) or {}
    if not markets:
        return None, None, "exchange.markets belum di-load"
    candidates = [symbol]
    sym = str(symbol or "").strip()
    upper = sym.upper()
    if upper and upper not in candidates:
        candidates.append(upper)
    base = upper.replace(":USDT", "").replace("/USDT", "").replace("USDT", "")
    if base:
        candidates.extend([f"{base}/USDT:USDT", f"{base}/USDT"])
    seen: set[str] = set()
    for key in candidates:
        if not key or key in seen:
            continue
        seen.add(key)
        m = markets.get(key)
        if m:
            return key, m, "ok"
    return None, None, f"{symbol} tidak ada di exchange.markets"


def _ceil_to_step(quantity: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        raise OrderPlanError("market amount precision must be positive")
    return (quantity / step).to_integral_value(rounding=ROUND_CEILING) * step


def plan_grid_orders(
    exchange: Any,
    symbol: str,
    levels: list[dict[str, Any]],
    total_notional_usdt: float,
    *,
    max_notional_usdt: float | None = None,
    sl: float,
    direction: str,
) -> list[dict[str, Any]]:
    """Return a sized per-level plan or raise; never silently exceed budget."""
    if direction not in ("LONG", "SHORT"):
        raise OrderPlanError("direction must be LONG or SHORT")
    if not levels:
        raise OrderPlanError("at least one valid entry level is required")
    budget = _decimal(total_notional_usdt, "total_notional_usdt")
    hard_cap = _decimal(
        max_notional_usdt if max_notional_usdt is not None else total_notional_usdt,
        "max_notional_usdt",
    )
    stop = _decimal(sl, "sl")
    if budget <= 0 or hard_cap <= 0 or budget > hard_cap:
        raise OrderPlanError("notional budget must be positive and within max_notional_usdt")
    if stop <= 0:
        raise OrderPlanError("SL must be positive")

    market = exchange.market(symbol)
    min_n = market_min_notional(market, float(levels[0]["harga"]))
    if min_n is None:
        raise OrderPlanError(f"minimum order size unknown for {symbol}; refusing to guess")
    if min_n <= 0:
        raise OrderPlanError("market minimum notional is invalid")

    retained = list(levels)
    while retained and budget / len(retained) < min_n:
        retained.pop()
    if not retained:
        raise OrderPlanError(
            f"budget {budget} USDT cannot meet minimum {min_n} USDT for even one level"
        )

    each_notional = budget / len(retained)
    contract_size = _decimal(market.get("contractSize") or 1, "contractSize")
    result: list[dict[str, Any]] = []
    estimated_total = Decimal("0")
    for level in retained:
        entry = _decimal(level.get("harga"), "entry price")
        tp = _decimal(level.get("tp"), "take profit")
        if entry <= 0 or tp <= 0:
            raise OrderPlanError("entry and TP must be positive")
        if direction == "LONG" and not (stop < entry < tp):
            raise OrderPlanError("LONG levels require SL < entry < TP")
        if direction == "SHORT" and not (tp < entry < stop):
            raise OrderPlanError("SHORT levels require TP < entry < SL")

        raw_contracts = each_notional / (entry * contract_size)
        amount_text = exchange.amount_to_precision(symbol, float(raw_contracts))
        contracts = _decimal(amount_text, "rounded order amount")
        actual_notional = contracts * entry * contract_size
        if contracts <= 0 or actual_notional < min_n:
            raise OrderPlanError(f"rounded amount for {level.get('titik')} is below exchange minimum")
        estimated_total += actual_notional
        result.append({
            "level": str(level.get("titik", "entry")),
            "symbol": symbol,
            "direction": direction,
            "side": "buy" if direction == "LONG" else "sell",
            "order_type": "limit",
            "price": float(entry),
            "amount_contracts": float(contracts),
            "estimated_notional_usdt": float(actual_notional),
            "sl": float(stop),
            "tp": float(tp),
            "reduce_only": False,
            "exchange_managed_tpsl_required": True,
        })

    if estimated_total > hard_cap:
        raise OrderPlanError(
            f"rounded plan {estimated_total} USDT exceeds hard cap {hard_cap} USDT"
        )
    return result


def assert_submission_disabled() -> None:
    """Fail closed until the UTA v3 adapter is verified against Demo."""
    raise RuntimeError(
        "Exchange submission is intentionally disabled: verify Bitget UTA v3 "
        "order fields, TP/SL attachment, partial-fill behavior and demo headers first."
    )


# ═══════════════════════════════════════════════════
# FEE-AWARE CALCULATOR — ini inti "tidak rugi karena fee"
# ══════════════════════════════════════════════════

def _levels_depth(levels: list, contract_size: float) -> float:
    total = 0.0
    for level in levels:
        if len(level) < 2:
            continue
        price, amount = float(level[0]), float(level[1])
        if price <= 0 or amount < 0:
            raise ValueError("Invalid order-book level")
        total += price * amount * contract_size
    return total


def _vwap(levels: list, notional: float, contract_size: float) -> float:
    remaining = notional
    quote_total = 0.0
    contracts_total = 0.0
    for level in levels:
        price, amount = float(level[0]), float(level[1])
        if price <= 0 or amount < 0:
            raise ValueError("Invalid order-book level")
        level_quote = price * amount * contract_size
        used_quote = min(remaining, level_quote)
        used_contracts = used_quote / (price * contract_size)
        quote_total += used_contracts * contract_size * price
        contracts_total += used_contracts * contract_size
        remaining -= used_quote
        if remaining <= max(notional * 1e-12, 1e-12):
            break
    if remaining > max(notional * 1e-9, 1e-9) or contracts_total <= 0:
        raise ValueError("Order book does not have enough depth for the requested notional")
    return quote_total / contracts_total

def order_book_metrics(
    book: dict[str, Any],
    notional_usdt: float,
    contract_size: float,
    now_ms: int,
    max_age_seconds: float,
    min_depth_multiple: float,
    future_tolerance_seconds: float = 0.0,
) -> dict[str, float]:
    bids, asks = book.get("bids"), book.get("asks")
    timestamp = book.get("timestamp")
    if not bids or not asks or timestamp is None:
        raise ValueError("Fresh order-book timestamp and both sides are required")
    timestamp = float(timestamp)
    if not math.isfinite(timestamp) or now_ms - timestamp < -max(0.0, future_tolerance_seconds) * 1000:
        raise ValueError("Invalid or future order-book timestamp")
    if (now_ms - timestamp) / 1000 > max_age_seconds:
        raise ValueError("Order book is stale")
    if notional_usdt <= 0 or contract_size <= 0:
        raise ValueError("Notional and contract size must be positive")

    best_bid = max(float(level[0]) for level in bids)
    best_ask = min(float(level[0]) for level in asks)
    if best_bid <= 0 or best_ask <= best_bid:
        raise ValueError("Order book is crossed or has invalid prices")
    mid = (best_bid + best_ask) / 2
    spread_bps = (best_ask - best_bid) / mid * 10_000
    bid_depth = _levels_depth(bids, contract_size)
    ask_depth = _levels_depth(asks, contract_size)
    required_depth = notional_usdt * min_depth_multiple
    if bid_depth < required_depth or ask_depth < required_depth:
        raise ValueError("Order-book depth is below the configured minimum")

    buy_vwap = _vwap(sorted(asks, key=lambda row: float(row[0])), notional_usdt, contract_size)
    sell_vwap = _vwap(sorted(bids, key=lambda row: float(row[0]), reverse=True), notional_usdt, contract_size)
    round_trip_cost_bps = max(0.0, (buy_vwap - sell_vwap) / mid * 10_000)
    return {
        "best_bid": best_bid,
        "best_ask": best_ask,
        "mid": mid,
        "spread_bps": spread_bps,
        "bid_depth_usdt": bid_depth,
        "ask_depth_usdt": ask_depth,
        "buy_vwap": buy_vwap,
        "sell_vwap": sell_vwap,
        "estimated_round_trip_book_cost_bps": round_trip_cost_bps,
    }

def estimated_net_bps(
    direction: str,
    entry: float,
    take_profit: float,
    entry_fee_bps: float,
    exit_fee_bps: float,
    book_cost_bps: float,
    funding_cost_bps: float,
) -> tuple[float, float]:
    if entry <= 0 or take_profit <= 0:
        raise ValueError("Entry and take-profit prices must be positive")
    direction = direction.upper()
    if direction not in ("LONG", "SHORT"):
        raise ValueError("Direction must be LONG or SHORT")
    gross_bps = (take_profit / entry - 1) * 10_000
    if direction == "SHORT":
        gross_bps = -gross_bps
    costs = (entry_fee_bps, exit_fee_bps, book_cost_bps, funding_cost_bps)
    if any(not math.isfinite(value) or value < 0 for value in costs):
        raise ValueError("Execution costs must be finite and non-negative")
    return gross_bps, gross_bps - sum(costs)


# --------------------------------------------------- biaya grid / hybrid (fee-aware)
def roundtrip_cost_pct(entry_is_maker, exit_is_maker, cfg=CFG):
    """Total cost round-trip dalam persen dari notional."""
    entry_fee = cfg['maker_bps'] if entry_is_maker else cfg['taker_bps']
    exit_fee  = cfg['maker_bps'] if exit_is_maker  else cfg['taker_bps']
    slip = cfg['slippage_bps']
    return (entry_fee + exit_fee + slip * 2) / 10_000


def min_grid_spacing(cfg=CFG, safety_mult=2.0):
    """
    Grid spacing minimal agar setiap cycle profit setelah fee.
    Grid: entry maker, exit maker (limit post-only).
    """
    base = roundtrip_cost_pct(True, True, cfg)
    return base * safety_mult   # 2x sebagai buffer


def breakeven_price(entry_px, side, cfg=CFG, entry_maker=False):
    """Harga minimal agar exit tidak rugi fee."""
    cost = roundtrip_cost_pct(entry_maker, False, cfg)  # exit taker
    if side == 'long':
        return entry_px * (1 + cost)
    return entry_px * (1 - cost)

# Validasi konfigurasi
def validate_fee_awareness():
"""Pastikan grid_spacing > 2× roundtrip fee. Jika tidak, setiap cycle pasti rugi fee."""
   
    print("[fee-check] WARN: trade_costs.py tidak ditemukan, "
          "pakai asumsi maker 2bps + taker 6bps + slip 3bps")
   
    def fee_roundtrip_pct():
        return (2 + 6 + 3 * 2) / 10_000

    base = fee_roundtrip_pct()
    min_spacing = base * 2.0
    actual = HYBRID['grid_spacing']

    print(f"[fee-check] roundtrip cost = {base:.4%}")
    print(f"[fee-check] min spacing    = {min_spacing:.4%} (2×)")
    print(f"[fee-check] actual spacing = {actual:.4%}")

    ok = actual >= min_spacing
    print(f"[fee-check] status = {'✅ OK' if ok else '❌ TERLALU RAPAT — cycle pasti rugi fee'}")
    return ok

    min_ok = fee_roundtrip_pct() * 2
    ok = HYBRID['grid_spacing_default'] >= min_ok
    print(f'[fee-check] spacing={HYBRID["grid_spacing_default"]:.2%} '
          f'min={min_ok:.2%} → {"OK" if ok else "TERLALU RAPAT"}')
    return ok

def validate_grid_config(cfg=CFG):
    min_sp = min_grid_spacing(cfg)
    actual = cfg['grid_spacing']
    ok = actual >= min_sp
    print(f'  Grid spacing actual : {actual:.4%}')
    print(f'  Minimum fee-aware   : {min_sp:.4%}')
    print(f'  Status              : {"✅ OK" if ok else "❌ TERLALU RAPAT — cycle akan rugi fee"}')
    return ok

def validate_all():
    """Panggil semua validasi sebelum runner start."""
    ok_fee = validate_fee_awareness()
    ok_dd = 0 < HYBRID['max_total_dd'] <= 0.5
    ok_conf = 1 <= HYBRID['confirmation_bars'] <= 20
    ok_spacing = 0.001 <= HYBRID['grid_spacing'] <= 0.10

    print(f"[validate] max_total_dd={HYBRID['max_total_dd']:.1%} → {'OK' if ok_dd else 'FAIL'}")
    print(f"[validate] confirmation_bars={HYBRID['confirmation_bars']} → {'OK' if ok_conf else 'FAIL'}")
    print(f"[validate] grid_spacing={HYBRID['grid_spacing']:.2%} → {'OK' if ok_spacing else 'FAIL'}")

    return ok_fee and ok_dd and ok_conf and ok_spacing

# ════════════════════════════════════════════════════
# Fee-Aware Objective
# ════════════════════════════════════════════════════
def objective(trial):
    cfg = CFG.copy()

    # Ruang pencarian — TAPI fee constraint diterapkan
    cfg['grid_spacing'] = trial.suggest_float('grid_spacing', 0.005, 0.03)
    cfg['adx_trend']    = trial.suggest_int('adx_trend', 18, 35)
    cfg['adx_range']    = trial.suggest_int('adx_range', 12, 22)
    cfg['atr_stop_mult']= trial.suggest_float('atr_stop_mult', 1.5, 4.0)
    cfg['trail_atr_mult']= trial.suggest_float('trail_atr_mult', 2.0, 5.0)
    cfg['confirmation_bars'] = trial.suggest_int('confirmation_bars', 2, 8)
    cfg['cooldown_bars']     = trial.suggest_int('cooldown_bars', 3, 15)
    cfg['risk_per_trade']    = trial.suggest_float('risk_per_trade', 0.003, 0.02)

    # CONSTRAINT: grid spacing harus > 2x round-trip fee
    if cfg['grid_spacing'] < min_grid_spacing(cfg, safety_mult=1.5):
        return -999   # reject

    curve, trades, _ = backtest(df_opt, cfg)
    m = metrics(curve, trades, cfg)

    # Constraint DD
    if m['max_dd'] < -cfg['max_total_dd']:
        return -999

    # Objective: Sharpe setelah fee, dengan penalti turnover berlebih
    return m['sharpe']


# Jalankan
# study = optuna.create_study(direction='maximize')
# study.optimize(objective, n_trials=200)
# best = study.best_params

# ════════════════════════════════════════════════════
# INDIKATOR
# ════════════════════════════════════════════════════
def add_indicators(df, cfg=CFG):
    df = df.copy()
    tr = np.maximum(df['high'] - df['low'],
           np.maximum((df['high'] - df['close'].shift()).abs(),
                      (df['low'] - df['close'].shift()).abs()))
    df['atr'] = tr.rolling(14).mean()
    df['atr_pct'] = df['atr'].rolling(100).rank(pct=True)

    up, down = df['high'].diff(), -df['low'].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0), index=df.index)
    atr14 = df['atr'].replace(0, np.nan)
    plus_di = 100 * plus_dm.ewm(alpha=1/14).mean() / atr14
    minus_di = 100 * minus_dm.ewm(alpha=1/14).mean() / atr14
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    df['adx'] = dx.ewm(alpha=1/14).mean()

    df['ema_fast'] = df['close'].ewm(span=cfg['ema_fast']).mean()
    df['ema_slow'] = df['close'].ewm(span=cfg['ema_slow']).mean()
    N = cfg['range_lookback']
    df['range_high'] = df['high'].rolling(N).max()
    df['range_low']  = df['low'].rolling(N).min()
    return df
# ---------------------- indikator dasar EMA, RSI,ATR,Pivot,Swing,ADX,Claster
def ema(nilai, n):
    k = 2 / (n + 1)
    e = nilai[0]
    hasil = []
    for x in nilai:
        e = x * k + e * (1 - k)
        hasil.append(e)
    return hasil

def rsi_seri(closes, n=14):
    rs = [None] * len(closes)
    g = l = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        if i <= n:
            g += max(d, 0) / n
            l += max(-d, 0) / n
        else:
            g = (g * (n - 1) + max(d, 0)) / n
            l = (l * (n - 1) + max(-d, 0)) / n
        if i >= n:
            rs[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    return rs

def atr(c, n=14):
    tr = []
    for i in range(1, len(c)):
        tr.append(max(
            c[i]["h"] - c[i]["l"],
            abs(c[i]["h"] - c[i - 1]["c"]),
            abs(c[i]["l"] - c[i - 1]["c"]),
        ))
    if len(tr) < n:
        return sum(tr) / len(tr) if tr else 0.0
    return sum(tr[-n:]) / n


def pivot(c, w=3):
    """Daftar nilai puncak dan lembah (tanpa indeks). Dipertahankan untuk kompatibilitas."""
    ph, pl = [], []
    for i in range(w, len(c) - w):
        H = L = True
        for j in range(1, w + 1):
            if c[i]["h"] <= c[i - j]["h"] or c[i]["h"] <= c[i + j]["h"]:
                H = False
            if c[i]["l"] >= c[i - j]["l"] or c[i]["l"] >= c[i + j]["l"]:
                L = False
        if H:
            ph.append(c[i]["h"])
        if L:
            pl.append(c[i]["l"])
    return ph, pl

TREN_W = int(cfg.get("struct_pivot_w", 4))

def swing(c, w=TREN_W):
    """Puncak dan lembah beserta indeks: ([(idx, harga)], [(idx, harga)])."""
    ph, pl = [], []
    for i in range(w, len(c) - w):
        H = L = True
        for j in range(1, w + 1):
            if c[i]["h"] < c[i - j]["h"] or c[i]["h"] <= c[i + j]["h"]:
                H = False
            if c[i]["l"] > c[i - j]["l"] or c[i]["l"] >= c[i + j]["l"]:
                L = False
        if H:
            ph.append((i, c[i]["h"]))
        if L:
            pl.append((i, c[i]["l"]))
    return ph, pl

def adx(c, n=14):
    """Average Directional Index (Wilder). Nilai ADX terakhir (0-100)."""
    if len(c) < n + 2:
        return 0.0
    plus_dm, minus_dm, tr_list = [], [], []
    for i in range(1, len(c)):
        up = c[i]["h"] - c[i - 1]["h"]
        down = c[i - 1]["l"] - c[i]["l"]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr_list.append(max(
            c[i]["h"] - c[i]["l"],
            abs(c[i]["h"] - c[i - 1]["c"]),
            abs(c[i]["l"] - c[i - 1]["c"]),
        ))

    def wilder_smooth(data, period):
        if len(data) < period:
            return []
        out = [sum(data[:period])]
        for i in range(period, len(data)):
            out.append(out[-1] - (out[-1] / period) + data[i])
        return out

    atr_s = wilder_smooth(tr_list, n)
    plus_s = wilder_smooth(plus_dm, n)
    minus_s = wilder_smooth(minus_dm, n)
    if not atr_s or not plus_s or not minus_s:
        return 0.0

    dx = []
    for a, p, m in zip(atr_s, plus_s, minus_s):
        if a <= 0:
            dx.append(0.0)
            continue
        plus_di = 100.0 * p / a
        minus_di = 100.0 * m / a
        denom = plus_di + minus_di
        dx.append(0.0 if denom == 0 else 100.0 * abs(plus_di - minus_di) / denom)

    if len(dx) < n:
        return sum(dx) / len(dx) if dx else 0.0
    adx_val = sum(dx[:n]) / n
    for i in range(n, len(dx)):
        adx_val = ((adx_val * (n - 1)) + dx[i]) / n
    return adx_val

def klaster(level, toleransi):
    hasil, grup = [], []
    for x in sorted(level):
        if grup and x - grup[-1] > toleransi:
            hasil.append(sum(grup) / len(grup))
            grup = []
        grup.append(x)
    if grup:
        hasil.append(sum(grup) / len(grup))
    return hasil

# ------------------------------------- klasifikasi tren
def klasifikasi_tren(c):
    """arah: 1=bullish, -1=bearish, 0=bukan tren (sideways atau campur)."""
    kosong = {
        "arah": 0, "label": "campur", "adx": 0.0, "struktur": 0, "ema_bias": 0,
        "puncak": [], "lembah": [], "alasan": "data kurang",
    }
    if len(c) < 40:
        return kosong

    cl = [x["c"] for x in c]
    e_cepat = ema(cl, int(cfg["ema_fast"]))
    e_lambat = ema(cl, int(cfg["ema_slow"]))
    adx_val = adx(c, int(cfg["adx_period"]))
    adx_min = float(cfg["adx_trend_min"])
    adx_side = float(cfg["adx_sideways_max"])

    ph, pl = swing(c, TREN_W)
    struktur = 0
    if len(ph) >= 2 and len(pl) >= 2:
        if ph[-1][1] > ph[-2][1] and pl[-1][1] > pl[-2][1]:
            struktur = 1   # HH + HL
        elif ph[-1][1] < ph[-2][1] and pl[-1][1] < pl[-2][1]:
            struktur = -1  # LH + LL
    ema_bias = 1 if e_cepat[-1] > e_lambat[-1] else (-1 if e_cepat[-1] < e_lambat[-1] else 0)

    arah, alasan = 0, []
    if struktur == 0:
        alasan.append("struktur campur")
    if struktur != 0 and ema_bias != struktur:
        alasan.append("EMA berlawanan struktur")
    if adx_val < adx_min:
        alasan.append(f"ADX {adx_val:.1f} < {adx_min:g}")
    if struktur != 0 and ema_bias == struktur and adx_val >= adx_min:
        arah = struktur

    if arah > 0:
        label = "bullish"
    elif arah < 0:
        label = "bearish"
    elif adx_val < adx_side:
        label = "sideways"
    else:
        label = "campur"

    return {
        "arah": arah, "label": label, "adx": adx_val,
        "struktur": struktur, "ema_bias": ema_bias,
        "puncak": ph[-2:], "lembah": pl[-2:],
        "alasan": ", ".join(alasan) or "ok",
    }

# ------------------------------- HL / HH dan grid
def batas_range(c, arah, ph, pl):
    """(HL, HH) untuk arah tren. HL = dasar grid, HH = puncak grid."""
    if arah > 0:
        i_hl, hl = pl[-1]
        hh = max(ph[-1][1], max(x["h"] for x in c[i_hl:]))
        return hl, hh
    i_hh, hh = ph[-1]
    hl = min(pl[-1][1], min(x["l"] for x in c[i_hh:]))
    return hl, hh

def batas_range_sideways(c, ph, pl):
    """(HL, HH) range sideways dari swing dalam sideways_lookback candle terakhir."""
    awal = max(0, len(c) - int(cfg["sideways_lookback"]))
    ph_w = [p for i, p in ph if i >= awal]
    pl_w = [p for i, p in pl if i >= awal]
    n_min = int(cfg["sideways_min_swings"])
    if len(ph_w) < n_min or len(pl_w) < n_min:
        return None
    return min(pl_w), max(ph_w)

# ----------------------------------------- analisis utama
def analisis(c, arah=None, near_pct=None, score_min=None, near_mode=None,
             near_atr_mult=None, c30=None):
    """Analisis satu token menggunakan parameter dari CFG."""
    score_min = float(cfg["score_min"] if score_min is None else score_min)
    tren = klasifikasi_tren(c)
    arah_det = tren["arah"]
    label = tren["label"]
    harga = c[-1]["c"] if c else 0.0
    atr_val = atr(c, int(cfg["atr_period"])) if c else 0.0
    adx_val = tren["adx"]
    ts = c[-1]["t"] if c else None

    ph = pl = []
    if len(c) >= 40:
        ph, pl = swing(c, TREN_W)

    mode, arah_trade = "skip", 0
    hl = hh = mid = None
    grid = []
    range_min = float(cfg["range_min_atr"])

    if arah_det != 0 and ph and pl:
        mode, arah_trade = "tren", arah_det
        hl, hh = batas_range(c, arah_det, ph, pl)
        mid = (hl + hh) / 2
        grid = bangun_grid(arah_det, harga, hl, hh, atr_val)
    elif label == "sideways" and bool(CFG["sideways_enabled"]) and ph and pl:
        batas = batas_range_sideways(c, ph, pl)
        range_min = float(cfg["sideways_range_min_atr"])
        if batas is not None:
            hl, hh = batas
            mid = (hl + hh) / 2
            if hl < harga < hh:
                mode = "netral"
                arah_trade = 1 if harga < mid else -1
                if arah_trade > 0:
                    grid = bangun_grid(1, harga, hl, hh, atr_val, batas_atas=mid)
                else:
                    grid = bangun_grid(-1, harga, hl, hh, atr_val, batas_bawah=mid)

    range_atr = ((hh - hl) / atr_val) if (hh is not None and atr_val > 0) else 0.0

    ekstrem = False
    if c and atr_val > 0:
        body = abs(c[-1]["c"] - c[-1]["o"])
        ekstrem = body > float(cfg["extreme_body_atr"]) * atr_val

    if mode == "tren":
        cocok_petunjuk = arah in (None, 0) or arah == arah_det
        adx_ok = adx_val >= float(cfg["adx_trend_min"])
    elif mode == "netral":
        cocok_petunjuk = True
        adx_ok = adx_val < float(cfg["adx_sideways_max"])
    else:
        cocok_petunjuk, adx_ok = False, False

    jarak_atr = None
    if grid and atr_val > 0:
        jarak_atr = min(abs(harga - h) for _, h in grid) / atr_val

    syarat = [
        mode in ("tren", "netral") and cocok_petunjuk,
        adx_ok,
        range_atr >= range_min,
        False,
        bool(grid),
    ]

    near_max = max(float(cfg["near_atr_mult"]), 0.1)
    s_tren = 30 if syarat[0] else 0
    s_adx = (15 + min(10.0, max(0.0, adx_val - float(cfg["adx_trend_min"])))) if (syarat[1] and mode == "tren") else (15 if syarat[1] else 0)
    s_dekat = 20 * max(0.0, 1 - jarak_atr / near_max) if (grid and jarak_atr is not None) else 0
    s_range = 15 if syarat[2] else 0
    s_tenang = 0 if ekstrem else 10
    rincian = [
        (n, round(v, 1))
        for n, v in (
            ("tren", s_tren),
            ("adx", s_adx),
            ("dekat_grid", s_dekat),
            ("range", s_range),
            ("tanpa_ekstrem", s_tenang),
        )
    ]
    mentah = int(round(s_tren + s_adx + s_dekat + s_range + s_tenang))
    syarat[3] = mentah >= score_min
    layak = all(syarat) and not ekstrem

    if not grid:
        zona = "tanpa_grid"
    elif jarak_atr is not None and jarak_atr <= 1.0:
        zona = "dekat_grid"
    else:
        zona = "dalam_jangkauan"

    cl = [x["c"] for x in c]
    rsi_all = rsi_seri(cl) if len(cl) > 15 else []
    rsi_val = rsi_all[-1] if rsi_all else None

    return {
        "arah": arah_det,
        "mode": mode,
        "arah_trade": arah_trade,
        "label": label,
        "harga": harga,
        "atr": atr_val,
        "adx": adx_val,
        "HL": hl,
        "HH": hh,
        "mid": mid,
        "range_atr": range_atr,
        "grid": grid,
        "syarat": syarat,
        "layak": layak,
        "ekstrem": ekstrem,
        "mentah": mentah,
        "skor": mentah,
        "zona": zona,
        "rincian": rincian,
        "rsi": rsi_val,
        "candle_timestamp": ts,
        "jarak_atr": jarak_atr,
        "jarak_sr": (min(abs(harga - h) for _, h in grid) / harga * 100) if (grid and harga) else 0.0,
        "dasar": [
            tren["struktur"] != 0,
            tren["ema_bias"] != 0 and tren["ema_bias"] == tren["struktur"],
            adx_val >= float(CFG["adx_trend_min"]),
        ],
        "layak_persen": bool(layak),
        "layak_atr": bool(layak),
        "tren_info": {
            "tren": tren["struktur"],
            "puncak": [p for _, p in tren["puncak"]],
            "lembah": [p for _, p in tren["lembah"]],
        },
        "alasan_tren": tren["alasan"],
    }


# ═════════════════════════════════════════════════
# Grid Builder
# ═════════════════════════════════════════════════

def bangun_grid(arah, harga, hl, hh, atr_val, batas_atas=None, batas_bawah=None):

    """Grid deret aritmatika otomatis: jarak = grid_spacing_atr x ATR."""

    if arah == 0 or atr_val <= 0 or hh <= hl:
        return []
    jarak = float(cfg["grid_spacing_atr"]) * atr_val
    if jarak <= 0:
        return []
    near = float(cfg["near_atr_mult"]) * atr_val
    maks = int(cfg["grid_max_levels"])

    level, k = [], 0
    if arah > 0:
        atas = min(hh, harga, batas_atas if batas_atas is not None else hh)
        while True:
            h = hl + (k + 0.5) * jarak
            if h >= atas:
                break
            if harga - h <= near:
                level.append(h)
            k += 1
            if k > 10_000:
                break
        level.sort(reverse=True)
        prefix = "S"
    else:
        bawah = max(hl, harga, batas_bawah if batas_bawah is not None else hl)
        while True:
            h = hh - (k + 0.5) * jarak
            if h <= bawah:
                break
            if h - harga <= near:
                level.append(h)
            k += 1
            if k > 10_000:
                break
        level.sort()
        prefix = "R"
    level = level[:maks]
    return [(f"{prefix}{i + 1}", h) for i, h in enumerate(level)]

# ═════════════════════════════════════════════════
# POSITION SIZING
# ═════════════════════════════════════════════════
@dataclass
class TrendSignal:
    action: str        # 'long' | 'short' | 'exit' | 'hold'
    qty: float
    stop: float
    reason: str

def detect_trend_entry(df, i, regime, equity, cfg):
    """Entry saat cross EMA di regime TREND."""

    row, prev = df.iloc[i], df.iloc[i-1]
    if regime == 'TREND_UP':
        cross = (row['ema_fast'] > row['ema_slow']
                 and prev['ema_fast'] <= prev['ema_slow'])
        if cross:
            qty = hitung_sizing(equity, row['close'],
                                cfg['atr_stop_mult'] * row['atr'],
                                risk_pct=cfg['risk_per_trade_trend'])
            return TrendSignal('long', qty,
                               row['close'] - cfg['atr_stop_mult'] * row['atr'],
                               'ema_cross_up')
    elif regime == 'TREND_DOWN':
        cross = (row['ema_fast'] < row['ema_slow']
                 and prev['ema_fast'] >= prev['ema_slow'])
        if cross:
            qty = hitung_sizing(equity, row['close'],
                                cfg['atr_stop_mult'] * row['atr'],
                                risk_pct=cfg['risk_per_trade_trend'])
            return TrendSignal('short', qty,
                               row['close'] + cfg['atr_stop_mult'] * row['atr'],
                               'ema_cross_down')
    return TrendSignal('hold', 0, 0, '')

def update_trailing_stop(signal, pos, price, atr, cfg):
    """Update stop ATR-trailing setiap bar."""

    if pos == 'long':
        return max(signal.stop, price - cfg['trail_atr_mult'] * atr)
    if pos == 'short':
        return min(signal.stop, price + cfg['trail_atr_mult'] * atr)
    return signal.stop

def size_trend(equity, price, atr):
    if atr <= 0 or price <= 0:
        return 0.0
    risk = equity * cfg['risk_per_trade']
    stop_dist = cfg['atr_stop_mult'] * atr
    qty = risk / stop_dist
    return min(qty, equity * cfg['max_leverage'] / price)

def size_grid_slot(equity):
    return equity * cfg['qty_per_grid_pct']


def margin_per_setup(modal_usdt: float | None = None) -> float:
    """Margin (USDT) yang dialokasikan untuk satu setup = risk_per_setup_pct% dari modal."""

    modal = cfg.modal_usdt if modal_usdt is None else modal_usdt
    return max(0.0, modal * (cfg.risk_per_setup_pct / 100.0))


def notional_per_setup(modal_usdt: float | None = None) -> float:
    """Notional ≈ margin × leverage (ukuran eksposur di pasar)."""

    return margin_per_setup(modal_usdt) * cfg.leverage


def hard_cap_notional(modal_usdt: float | None = None) -> float:
    """Batas atas notional = demo_notional_cap_pct% dari (modal × leverage)."""

    modal = cfg.modal_usdt if modal_usdt is None else modal_usdt
    pct = float(getattr(cfg, "demo_notional_cap_pct", 50) or 50)
    pct = max(1.0, min(100.0, pct))
    return max(0.0, modal * CFG.leverage * (pct / 100.0))


def adjust_notional_for_exchange_min(
    requested_notional: float,
    min_notional: float | None,
    *,
    modal_usdt: float | None = None,
    min_mult: float | None = None,
) -> dict[str, Any]:
    """Naikkan notional agar memenuhi minimum bursa, tanpa melebihi hard cap.

    adjusted = max(requested, min_notional × min_mult)
    jika adjusted > hard_cap → ok=False (jangan kirim order).
    """
    mult = float(min_mult if min_mult is not None else getattr(CFG, "demo_notional_min_mult", 1.2))
    mult = max(1.0, mult)
    req = max(0.0, float(requested_notional))
    cap = hard_cap_notional(modal_usdt)
    min_n = float(min_notional) if min_notional is not None else 0.0
    bot_floor = float(getattr(CFG, "demo_min_notional_usdt", 10) or 0)
    min_n = max(min_n, bot_floor)  # minimum bot (default 10 USDT) atau min bursa, ambil yang lebih besar
    target = req
    bumped = False
    if min_n > 0:
        need = min_n * mult
        if target < need:
            target = need
            bumped = True
    ok = target > 0 and target <= cap + 1e-9
    return {
        "ok": ok,
        "requested": round(req, 6),
        "min_notional": round(min_n, 6),
        "min_mult": mult,
        "adjusted": round(target, 6),
        "bumped": bumped,
        "hard_cap": round(cap, 6),
        "reason": (
            "ok"
            if ok
            else (
                f"notional {target:.4f} USDT melebihi hard cap {cap:.4f} USDT "
                f"(demo_notional_cap_pct / naikkan modal atau risk)"
                if target > cap
                else "notional tidak valid"
            )
        ),
    }


def ringkasan_size(modal_usdt: float | None = None) -> dict[str, float]:
    modal = cfg.modal_usdt if modal_usdt is None else modal_usdt
    margin = margin_per_setup(modal)
    notional = margin * cfg.leverage
    return {
        "modal_usdt": modal,
        "risk_pct": cfg.risk_per_setup_pct,
        "margin_usdt": round(margin, 4),
        "leverage": cfg.leverage,
        "notional_usdt": round(notional, 4),
        "hard_cap_notional": round(hard_cap_notional(modal), 4),
    }

def boleh_order_baru(state: dict[str, Any] | None = None) -> tuple[bool, str]:
    """Cek pengaman sebelum membuka posisi baru.

    state opsional, bentuk minimal:
      {
        "open_tokens": ["BTC", ...],          # token yang masih terbuka
        "daily_pnl_usdt": -0.5,               # PnL hari ini (negatif = rugi)
        "consecutive_losses": 2,
      }
    """
    state = state or {}

    if cfg.kill_switch:
        return False, "kill_switch aktif"

    if cfg.dry_run is False and cfg._MODE == "live":
        # Pengingat: live + dry_run off tetap harus lolos cek di bawah
        pass

    open_tokens = state.get("open_tokens") or []
    if len(open_tokens) >= cfg.max_open_tokens:
        return False, f"Sudah {len(open_tokens)} token terbuka (maks {cfg.max_open_tokens})"

    daily = float(state.get("daily_pnl_usdt") or 0.0)
    if daily <= -abs(cfg.max_daily_loss_usdt):
        return False, f"Rugi harian {daily:.2f} USDT menyentuh batas -{cfg.max_daily_loss_usdt}"

    consec = int(state.get("consecutive_losses") or 0)
    if consec >= cfg.max_consecutive_losses:
        return False, f"Rugi beruntun {consec} (maks {cfg.max_consecutive_losses})"

    return True, "ok"


def validasi_geometri_risk(risk_atr: float | None, rr: float | None) -> tuple[bool, str]:
    """Cek risk_atr dan RR satu titik grid."""

    if rr is None or rr < config.RR_MIN:
        return False, f"RR {rr} < min {cfg.rr_min}"
    if risk_atr is None:
        return False, "risk_atr tidak tersedia"
    if risk_atr < cfg.risk_atr_min:
        return False, f"risk_atr {risk_atr:.2f} < min {cfg.risk_atr_min}"
    if risk_atr > config.RISK_ATR_MAX:
        return False, f"risk_atr {risk_atr:.2f} > max {cfg.risk_atr_max}"
    return True, "ok"

class BitgetClient:
    def __init__(self, c: Dict[str, Any] = CFG):
        self.cfg = c
        self.base = c["base_url"]
        self.demo = bool(c.get("demo", c.get("mode") == "demo"))

    def _sign(self, secret: str, text: str) -> str:
        return base64.b64encode(
            hmac.new(secret.encode(), text.encode(), hashlib.sha256).digest()
        ).decode()

    def _prehash(self, ts: str, method: str, path: str, query: str = "", body: str = "") -> str:
        return ts + method.upper() + path + ("?" + query if query else "") + body

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
    ) -> Any:
        query = "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        raw_body = json.dumps(body, separators=(",", ":")) if body else ""
        ts = str(int(time.time() * 1000))

        headers = {
            "ACCESS-KEY": self.cfg["api_key"],
            "ACCESS-SIGN": self._sign(
                self.cfg["secret"],
                self._prehash(ts, method, path, query, raw_body),
            ),
            "ACCESS-TIMESTAMP": ts,
            "ACCESS-PASSPHRASE": self.cfg["passphrase"],
            "Content-Type": "application/json",
        }
        if self.demo:
            headers["paptrading"] = "1"

        url = self.base + path + ("?" + query if query else "")
        r = requests.request(
            method, url, data=raw_body or None, headers=headers, timeout=15
        )
        try:
            reply = r.json()
        except ValueError:
            reply = {}
        if r.status_code == 200 and reply.get("code") == "00000":
            return reply.get("data")
        raise RuntimeError(f"HTTP {r.status_code} {reply.get('code')}: {reply.get('msg')}")

    # ─–––––––––––––––––––––––––– Market data ───
    def get_instruments(self, category: str = "USDT-FUTURES") -> Any:
        return self._request("GET", "/api/v3/market/instruments", {"category": category})

    def get_ticker(self, symbol: str, category: str = "USDT-FUTURES") -> Any:
        return self._request(
            "GET", "/api/v3/market/tickers", {"category": category, "symbol": symbol}
        )

    @staticmethod
    def exchange_publik() -> ccxt.bitget:
        ex = ccxt.bitget({
            "enableRateLimit": True,
            "timeout": 20000,
            "options": {"defaultType": "swap"},
        })
        ex.has["fetchCurrencies"] = False
        return ex

    @staticmethod
    def ambil_candle(ex: ccxt.bitget, simbol: str, tf: str = "5m", limit: int = 300) -> List[Dict[str, Any]]:
        """Mengembalikan list candle (dict: t, o, h, l, c, v)."""
        galat = []
        for params in ({}, {"uta": CFG["bitget_uta"]}):
            try:
                baris = ex.fetch_ohlcv(simbol, tf, None, limit, params)
                return [
                    dict(t=r[0], o=r[1], h=r[2], l=r[3], c=r[4], v=r[5])
                    for r in baris
                ]
            except Exception as e:
                galat.append(f"{type(e).__name__}: {e}")
        raise RuntimeError(" | ".join(galat))

    # ───–––––––––––––––––––––––– Account ───
    def get_settings(self) -> Any:
        return self._request("GET", "/api/v3/account/settings")

    def set_leverage(self, symbol: str, leverage: Optional[float] = None) -> Any:
        lev = leverage or self.cfg["leverage"]
        body = {"category": "USDT-FUTURES", "symbol": symbol, "leverage": str(lev)}
        return self._request("POST", "/api/v3/account/set-leverage", body=body)

    # ───––––––––––––––––––––––––– Trading ───
    def place_order(
        self,
        symbol: str,
        side: str,
        pos_side: str,
        order_type: str,
        qty: Any,
        price: Optional[Any] = None,
        time_in_force: str = "gtc",
        client_oid: Optional[str] = None,
        reduce_only: str = "no",
    ) -> Any:
        body: Dict[str, Any] = {
            "category": "USDT-FUTURES",
            "symbol": symbol,
            "orderType": order_type,
            "qty": str(qty),
            "side": side,
            "posSide": pos_side,
            "timeInForce": time_in_force,
            "reduceOnly": reduce_only,
        }
        if price is not None:
            body["price"] = str(price)
        if client_oid:
            body["clientOid"] = client_oid
        return self._request("POST", "/api/v3/trade/place-order", body=body)

    def cancel_order(
        self,
        symbol: str,
        order_id: Optional[str] = None,
        client_oid: Optional[str] = None,
    ) -> Any:
        body: Dict[str, Any] = {"category": "USDT-FUTURES", "symbol": symbol}
        if order_id:
            body["orderId"] = order_id
        if client_oid:
            body["clientOid"] = client_oid
        return self._request("POST", "/api/v3/trade/cancel-order", body=body)

    def unfilled_orders(self, symbol: str) -> Any:
        return self._request(
            "GET", "/api/v3/trade/unfilled-orders", {"category": "USDT-FUTURES", "symbol": symbol}
        )


def _decimal(value: Any, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except Exception as exc:
        raise OrderPlanError(f"{label} must be a valid number") from exc
    if not result.is_finite():
        raise OrderPlanError(f"{label} must be finite")
    return result


def market_min_notional(market: dict[str, Any], price: float) -> Decimal | None:
    """Estimate one order's min notional using CCXT market limits."""
    px = _decimal(price, "price")
    if px <= 0:
        raise OrderPlanError("price must be greater than zero")
    limits = market.get("limits") or {}
    cost_min = (limits.get("cost") or {}).get("min")
    amount_min = (limits.get("amount") or {}).get("min")
    contract_size = _decimal(market.get("contractSize") or 1, "contractSize")
    candidates: list[Decimal] = []
    if cost_min is not None:
        candidates.append(_decimal(cost_min, "minimum cost"))
    if amount_min is not None:
        candidates.append(_decimal(amount_min, "minimum amount") * px * contract_size)
    return max(candidates) if candidates else None


def is_swap_future_market(market: dict[str, Any] | None) -> tuple[bool, str]:
    """True hanya untuk kontrak futures/swap (USDT-M), bukan spot/margin."""
    if not market:
        return False, "market kosong"
    if market.get("active") is False:
        return False, "market nonaktif"
    mtype = str(market.get("type") or "").lower()
    if mtype in ("spot", "margin", "option"):
        return False, f"type={mtype} (bukan future/swap)"
    if mtype in ("swap", "future", "futures", "contract"):
        return True, mtype or "swap"
    if market.get("swap") is True or market.get("future") is True:
        return True, "swap" if market.get("swap") else "future"
    if market.get("spot") is True:
        return False, "spot"
    return False, f"type tidak dikenali ({mtype or 'kosong'})"


def resolve_symbol_market(
    exchange: Any, symbol: str
) -> tuple[str | None, dict[str, Any] | None, str]:
    """Cari market di exchange.markets; coba normalisasi simbol Bitget swap."""
    markets = getattr(exchange, "markets", None) or {}
    if not markets:
        return None, None, "exchange.markets belum di-load"
    candidates = [symbol]
    sym = str(symbol or "").strip()
    upper = sym.upper()
    if upper and upper not in candidates:
        candidates.append(upper)
    base = upper.replace(":USDT", "").replace("/USDT", "").replace("USDT", "")
    if base:
        candidates.extend([f"{base}/USDT:USDT", f"{base}/USDT"])
    seen: set[str] = set()
    for key in candidates:
        if not key or key in seen:
            continue
        seen.add(key)
        m = markets.get(key)
        if m:
            return key, m, "ok"
    return None, None, f"{symbol} tidak ada di exchange.markets"


def _ceil_to_step(quantity: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        raise OrderPlanError("market amount precision must be positive")
    return (quantity / step).to_integral_value(rounding=ROUND_CEILING) * step


def plan_grid_orders(
    exchange: Any,
    symbol: str,
    levels: list[dict[str, Any]],
    total_notional_usdt: float,
    *,
    max_notional_usdt: float | None = None,
    sl: float,
    direction: str,
) -> list[dict[str, Any]]:
    """Return a sized per-level plan or raise; never silently exceed budget."""
    if direction not in ("LONG", "SHORT"):
        raise OrderPlanError("direction must be LONG or SHORT")
    if not levels:
        raise OrderPlanError("at least one valid entry level is required")
    budget = _decimal(total_notional_usdt, "total_notional_usdt")
    hard_cap = _decimal(
        max_notional_usdt if max_notional_usdt is not None else total_notional_usdt,
        "max_notional_usdt",
    )
    stop = _decimal(sl, "sl")
    if budget <= 0 or hard_cap <= 0 or budget > hard_cap:
        raise OrderPlanError("notional budget must be positive and within max_notional_usdt")
    if stop <= 0:
        raise OrderPlanError("SL must be positive")

    market = exchange.market(symbol)
    min_n = market_min_notional(market, float(levels[0]["harga"]))
    if min_n is None:
        raise OrderPlanError(f"minimum order size unknown for {symbol}; refusing to guess")
    if min_n <= 0:
        raise OrderPlanError("market minimum notional is invalid")

    retained = list(levels)
    while retained and budget / len(retained) < min_n:
        retained.pop()
    if not retained:
        raise OrderPlanError(
            f"budget {budget} USDT cannot meet minimum {min_n} USDT for even one level"
        )

    each_notional = budget / len(retained)
    contract_size = _decimal(market.get("contractSize") or 1, "contractSize")
    result: list[dict[str, Any]] = []
    estimated_total = Decimal("0")
    for level in retained:
        entry = _decimal(level.get("harga"), "entry price")
        tp = _decimal(level.get("tp"), "take profit")
        if entry <= 0 or tp <= 0:
            raise OrderPlanError("entry and TP must be positive")
        if direction == "LONG" and not (stop < entry < tp):
            raise OrderPlanError("LONG levels require SL < entry < TP")
        if direction == "SHORT" and not (tp < entry < stop):
            raise OrderPlanError("SHORT levels require TP < entry < SL")

        raw_contracts = each_notional / (entry * contract_size)
        amount_text = exchange.amount_to_precision(symbol, float(raw_contracts))
        contracts = _decimal(amount_text, "rounded order amount")
        actual_notional = contracts * entry * contract_size
        if contracts <= 0 or actual_notional < min_n:
            raise OrderPlanError(f"rounded amount for {level.get('titik')} is below exchange minimum")
        estimated_total += actual_notional
        result.append({
            "level": str(level.get("titik", "entry")),
            "symbol": symbol,
            "direction": direction,
            "side": "buy" if direction == "LONG" else "sell",
            "order_type": "limit",
            "price": float(entry),
            "amount_contracts": float(contracts),
            "estimated_notional_usdt": float(actual_notional),
            "sl": float(stop),
            "tp": float(tp),
            "reduce_only": False,
            "exchange_managed_tpsl_required": True,
        })

    if estimated_total > hard_cap:
        raise OrderPlanError(
            f"rounded plan {estimated_total} USDT exceeds hard cap {hard_cap} USDT"
        )
    return result


def assert_submission_disabled() -> None:
    """Fail closed until the UTA v3 adapter is verified against Demo."""
    raise RuntimeError(
        "Exchange submission is intentionally disabled: verify Bitget UTA v3 "
        "order fields, TP/SL attachment, partial-fill behavior and demo headers first."
    )

# ═══════════════════════════════════════════════════════════
# UNIFIED BACKTEST ENGINE
# ═══════════════════════════════════════════════════════════

class Regime(Enum):
    TREND_UP = 'TREND_UP'
    TREND_DOWN = 'TREND_DOWN'
    RANGE = 'RANGE'
    HIGH_VOL = 'HIGH_VOL'

class Module(Enum):
    TREND = 'TREND'
    GRID = 'GRID'
    FLAT = 'FLAT'

def classify_regimes(df):
    """
    State machine dengan hysteresis.
    - TREND→RANGE butuh ADX < 20
    - RANGE→TREND butuh ADX > 25
    - HIGH_VOL override semuanya
    """
    regimes = ['RANGE'] * len(df)
    current = 'RANGE'
    for i in range(1, len(df)):
        adx = df['adx'].iloc[i]
        atr_pct = df['atr_pct'].iloc[i]
        ef, es = df['ema_fast'].iloc[i], df['ema_slow'].iloc[i]

        if pd.isna(adx) or pd.isna(atr_pct):
            regimes[i] = current
            continue

        if current != 'HIGH_VOL' and atr_pct > CFG['atr_pctile_high']:
            current = 'HIGH_VOL'
        elif current == 'HIGH_VOL':
            if atr_pct < CFG['atr_pctile_restore']:
                current = 'RANGE'
        elif current == 'RANGE':
            if adx > CFG['adx_trend']:
                current = 'TREND_UP' if ef > es else 'TREND_DOWN'
        else:  # TREND_UP/DOWN
            if adx < CFG['adx_range']:
                current = 'RANGE'
            elif current == 'TREND_UP' and ef < es:
                current = 'TREND_DOWN'
            elif current == 'TREND_DOWN' and ef > es:
                current = 'TREND_UP'
        regimes[i] = current
    df['regime'] = regimes
    return df

# ═══════════════════════════════════════════════════════════
# TRANSITION MANAGER (jantung hybrid ini)
# ═══════════════════════════════════════════════════════════
class TransitionManager:
    """
Aturan asimetris:
      - DEACTIVATE: instan (no confirmation) — safety
      - ACTIVATE: butuh confirmation_bars + cooldown_bars — anti-whipsaw

    Aturan:
    - EXIT: segera (no confirmation) saat regime berubah
      → Grid dilikuidasi INSTAN saat trend muncul (anti-crash)
      → Trend exit saat regime tidak valid lagi
    - ENTER: butuh `confirmation_bars` berturut + cooldown
      → Mencegah whipsaw & re-entry cepat
    """
    def __init__(self, cfg):
        self.cfg = cfg
        self.active = Module.FLAT
        self.pending_regime = None
        self.pending_count = 0
        self.last_switch_bar = -999
        self.transition_log = []

    def _required_module(self, regime):
        if regime in ('TREND_UP', 'TREND_DOWN'):
            return Module.TREND
        if regime == 'RANGE':
            return Module.GRID
        return Module.FLAT  # HIGH_VOL

    def update(self, bar_idx: int, regime: str) -> Tuple[str, Optional[Module]]:
        """
        Return: (action, module)
          action = 'DEACTIVATE' | 'ACTIVATE' | 'HOLD'
          module = module yang aktif/sebelumnya (untuk DEACTIVATE) atau
                   module baru (untuk ACTIVATE), None untuk HOLD
        """
        required = self._required_module(regime)

        # Track pending
        if regime != self.pending_regime:
            self.pending_regime = regime
            self.pending_count = 1
        else:
            self.pending_count += 1

        # ── EXIT INSTAN ──
        if self.active != Module.FLAT and self.active != required:
            prev = self.active
            self.active = Module.FLAT
            self.last_switch_bar = bar_idx
            self.transition_log.append({
                'bar': bar_idx, 'from': prev.value,
                'to': 'FLAT', 'regime': regime, 'reason': 'regime_change'
            })
            return 'DEACTIVATE', prev

        # ── ACTIVATE dengan konfirmasi ──
        if self.active == Module.FLAT and required != Module.FLAT:
            if self.pending_count < self.cfg['confirmation_bars']:
                return 'HOLD', None
            if bar_idx - self.last_switch_bar < self.cfg['cooldown_bars']:
                return 'HOLD', None
            self.active = required
            self.last_switch_bar = bar_idx
            self.transition_log.append({
                'bar': bar_idx, 'from': 'FLAT',
                'to': required.value, 'regime': regime, 'reason': 'confirmed'
            })
            return 'ACTIVATE', required

        return 'HOLD', None

    def snapshot(self):
        """Untuk persist ke JSON."""
        return {
            'active': self.active.value,
            'pending_regime': self.pending_regime,
            'pending_count': self.pending_count,
            'last_switch_bar': self.last_switch_bar,
            'transition_log': self.transition_log[-50:],  # keep last 50
        }

    def restore(self, snap):
        """Restore dari JSON."""
        if not snap:
            return
        try:
            self.active = Module(snap.get('active', 'FLAT'))
            self.pending_regime = snap.get('pending_regime')
            self.pending_count = snap.get('pending_count', 0)
            self.last_switch_bar = snap.get('last_switch_bar', -999)
            self.transition_log = snap.get('transition_log', [])
        except (ValueError, KeyError) as e:
            print(f"[transition] WARN: restore gagal ({e}), start fresh")

def backtest(df, cfg=CFG):
    """Grid dengan limit order fill simulation.
    - BUY terisi jika bar_low <= level (dan level belum terisi)
    - SELL terisi jika bar_high >= level dan ada posisi BUY di level bawahnya
    - Regime filter: hanya trade saat regime == 'RANGE'
    """

    fee_maker = cfg['maker_bps'] / 10_000
    fee_taker = cfg['taker_bps'] / 10_000
    slip      = cfg['slippage_bps'] / 10_000

    cash = cfg['initial_capital']
    peak = cash
    halted = False

    trend_pos = trend_entry = trend_stop = 0.0
    grid_pos = {}   # level -> qty
    grid_buys, grid_sells = [], []

    pnl_trend = pnl_grid = pnl_transition = 0.0
    trades = []
    curve = []
    cur_module, pending_reg, pending_cnt, last_switch = None, None, 0, -999

    def unreal(px):
        u = 0.0
        if trend_pos > 0: u += (px - trend_entry) * trend_pos
        elif trend_pos < 0: u += (trend_entry - px) * abs(trend_pos)
        for lvl, q in grid_pos.items(): u += (px - lvl) * q
        return u

    for i in range(cfg['range_lookback'], len(df)):
        row = df.iloc[i]; px = row['close']; atr = row['atr']
        regime = row['regime']
        if pd.isna(atr) or atr <= 0:
            curve.append({'ts': row['ts'], 'eq': cash, 'module': 'WARMUP'})
            continue

        eq_now = cash + unreal(px)
        peak = max(peak, eq_now)
        dd = (eq_now - peak) / peak

        if not halted and dd < -cfg['max_total_dd']:
            halted = True
            # force close all
            if trend_pos != 0:
                pnl = ((px - trend_entry) * trend_pos if trend_pos > 0
                       else (trend_entry - px) * abs(trend_pos))
                f = abs(trend_pos) * px * fee_taker
                cash += pnl - f; pnl_transition += pnl - f
                trend_pos = 0
            for lvl, q in list(grid_pos.items()):
                pnl = (px - lvl) * q
                f = q * px * fee_taker
                cash += pnl - f; pnl_transition += pnl - f
                del grid_pos[lvl]
            grid_buys, grid_sells = [], []

        if halted:
            curve.append({'ts': row['ts'], 'eq': cash, 'module': 'HALTED'})
            continue

def backtest_hybrid(df, enable_trend=True, enable_grid=True):
    tm = TransitionManager()

    fee, slip = CFG['fee_bps']/10_000, CFG['slippage_bps']/10_000
    cash = CFG['initial_capital']

    trend_pos = 0.0
    trend_entry = 0.0
    trend_stop = 0.0
    grid_pos = {}          # level -> qty
    grid_buys = []
    grid_sells = []

    pnl_trend = pnl_grid = pnl_transition = 0.0
    trades = []
    curve = []
    halted = False
    peak = CFG['initial_capital']

    def unrealized(price):
        u = 0.0
        if trend_pos > 0:
            u += (price - trend_entry) * trend_pos
        elif trend_pos < 0:
            u += (trend_entry - price) * abs(trend_pos)
        for lvl, qty in grid_pos.items():
            u += (price - lvl) * qty
        return u

    def close_trend(price, reason):
        nonlocal cash, trend_pos, pnl_trend, pnl_transition
        if trend_pos == 0: return
        pnl = ((price - trend_entry) * trend_pos if trend_pos > 0
               else (trend_entry - price) * abs(trend_pos))
        ex_fee = abs(trend_pos) * price * fee
        cash += pnl - ex_fee
        bucket = pnl_transition if reason == 'regime_change' else pnl_trend
        if reason == 'regime_change':
            pnl_transition += pnl - ex_fee
        else:
            pnl_trend += pnl - ex_fee
        trades.append({'ts': None, 'module': 'TREND',
                       'side': 'LONG' if trend_pos > 0 else 'SHORT',
                       'pnl': pnl - ex_fee, 'reason': reason})
        trend_pos = 0

    def close_grid(price, reason):
        nonlocal cash, pnl_grid, pnl_transition
        for lvl, qty in list(grid_pos.items()):
            pnl = (price - lvl) * qty
            ex_fee = qty * price * fee
            cash += pnl - ex_fee
            if reason == 'regime_change':
                pnl_transition += pnl - ex_fee
            else:
                pnl_grid += pnl - ex_fee
            trades.append({'ts': None, 'module': 'GRID', 'side': 'LONG',
                           'pnl': pnl - ex_fee, 'reason': reason})
        grid_pos.clear()

    for i in range(CFG['warmup'], len(df)):
        row = df.iloc[i]
        price, atr = row['close'], row['atr']
        regime = row['regime']

        if pd.isna(atr) or atr <= 0:
            curve.append({'ts': row['ts'], 'equity': cash,
                          'regime': regime, 'module': 'WARMUP',
                          'pnl_trend': pnl_trend, 'pnl_grid': pnl_grid,
                          'pnl_transition': pnl_transition})
            continue

        equity = cash + unrealized(price)
        peak = max(peak, equity)
        dd = (equity - peak) / peak

        # ── KILL SWITCH ──
        if not halted and dd < -CFG['max_total_dd']:
            halted = True
            close_trend(price, 'regime_change')
            close_grid(price, 'regime_change')

        if halted:
            curve.append({'ts': row['ts'], 'equity': cash,
                          'regime': regime, 'module': 'HALTED',
                          'pnl_trend': pnl_trend, 'pnl_grid': pnl_grid,
                          'pnl_transition': pnl_transition})
            continue

        # ── TRANSITION ──
        action = tm.update(i, regime)

        if action == 'DEACTIVATE':
            # GRID: flatten INSTAN (anti-crash)
            if enable_grid and grid_pos:
                close_grid(price, 'regime_change')
                grid_buys, grid_sells = [], []
            # TREND: exit posisi
            if enable_trend and trend_pos != 0:
                close_trend(price, 'regime_change')

        active = tm.current

# ═══════════════════════════════════════════════
# TREND MODULE
# ═══════════════════════════════════════════════
 """
trend_module.py — Trend logic terpisah dari grid.
Single responsibility: deteksi entry/exit trend, trailing stop.
TIDAK menangani order — order tetap via bitget_orders.py.
"""

@dataclass
class TrendSignal:
    action: str          # 'long' | 'short' | 'exit' | 'hold'
    qty: float
    stop: float
    reason: str


def _sizing(equity, price, stop_distance, risk_pct, max_leverage=5):
    """
    Fee-aware sizing. stop_distance = jarak ke stop (dalam harga, bukan %).
    Return qty (dalam unit aset).
    """
    if stop_distance <= 0 or price <= 0 or equity <= 0:
        return 0.0
    risk_dollars = equity * risk_pct
    qty = risk_dollars / stop_distance
    # Cap leverage
    max_qty = equity * max_leverage / price
    return min(qty, max_qty)


def detect_trend_entry(df, regime, equity, cfg, max_leverage=5) -> TrendSignal:
    """
    Deteksi entry trend pada bar terakhir.
    Asumsi df punya kolom: ema_fast, ema_slow, atr, close.
    """
    if len(df) < 3:
        return TrendSignal('hold', 0, 0, 'insufficient_bars')

    row = df.iloc[-1]
    prev = df.iloc[-2]

    if pd.isna(row.get('atr')) or row['atr'] <= 0:
        return TrendSignal('hold', 0, 0, 'atr_invalid')

    stop_distance = cfg['atr_stop_mult'] * row['atr']

    if regime == 'TREND_UP':
        cross_up = (row['ema_fast'] > row['ema_slow']
                    and prev['ema_fast'] <= prev['ema_slow'])
        if cross_up:
            qty = _sizing(equity, row['close'], stop_distance,
                          cfg['risk_per_trade_trend'], max_leverage)
            stop = row['close'] - stop_distance
            return TrendSignal('long', qty, stop, 'ema_cross_up')

    elif regime == 'TREND_DOWN':
        cross_dn = (row['ema_fast'] < row['ema_slow']
                    and prev['ema_fast'] >= prev['ema_slow'])
        if cross_dn:
            qty = _sizing(equity, row['close'], stop_distance,
                          cfg['risk_per_trade_trend'], max_leverage)
            stop = row['close'] + stop_distance
            return TrendSignal('short', qty, stop, 'ema_cross_down')

    return TrendSignal('hold', 0, 0, '')


def check_trend_exit(position_side, entry_price, current_stop, row, regime, cfg):
    """
    Cek apakah posisi trend harus exit.
    position_side: 'long' | 'short'
    Return: (should_exit, reason, exit_price_if_stop)
    """
    if position_side == 'long':
        if row['low'] <= current_stop:
            return True, 'trailing_stop', current_stop
        if regime == 'TREND_DOWN':
            return True, 'regime_flip', None
    elif position_side == 'short':
        if row['high'] >= current_stop:
            return True, 'trailing_stop', current_stop
        if regime == 'TREND_UP':
            return True, 'regime_flip', None
    return False, '', None


def update_trailing_stop(position_side, current_stop, row, cfg):
    """Update stop ATR-trailing setiap bar."""
    if row.get('atr') is None or pd.isna(row['atr']):
        return current_stop

    if position_side == 'long':
        new_stop = row['close'] - cfg['trail_atr_mult'] * row['atr']
        return max(current_stop, new_stop)
    if position_side == 'short':
        new_stop = row['close'] + cfg['trail_atr_mult'] * row['atr']
        return min(current_stop, new_stop)
    return current_stop

        # ═══════════════════════════════════════════════
        # GRID MODULE
        # ═══════════════════════════════════════════════
        elif cur_module == 'GRID':
            if not grid_buys and not grid_sells:
                sp, n = cfg['grid_spacing'], cfg['grid_levels']
                lo = row['range_low'] * (1 - cfg['range_buffer_pct'])
                hi = row['range_high'] * (1 + cfg['range_buffer_pct'])
                gb = sorted([px*(1-sp)**k for k in range(1, n+1) if px*(1-sp)**k >= lo],
                            reverse=True)
                gs = sorted([px*(1+sp)**k for k in range(1, n+1) if px*(1+sp)**k <= hi])
                grid_buys = [l for l in gb if l < px]
                grid_sells = [l for l in gs if l > px]

            # –––––––– BUY fill (limit maker)
            for lvl in grid_buys:
                if lvl in grid_pos: continue
                if row['low'] <= lvl:
                    slot = eq_now * cfg['qty_per_grid_pct']
                    inv = sum(l*q for l,q in grid_pos.items())
                    if inv + slot > eq_now * cfg['max_inventory_pct']: continue
                    qty = slot / lvl
                    cash -= qty * lvl * fee_maker
                    grid_pos[lvl] = qty

            # –––––––––– SELL fill (limit maker)
            for lvl in list(grid_pos.keys()):
                target = lvl * (1 + cfg['grid_spacing'])
                if row['high'] >= target:
                    qty = grid_pos[lvl]
                    pnl = (target - lvl) * qty
                    f = qty * target * fee_maker
                    cash += pnl - f; pnl_grid += pnl - f
                    trades.append({'module': 'GRID', 'pnl': pnl - f, 'reason': 'cycle'})
                    del grid_pos[lvl]
     
        # ── Mark to market ──
        eq_now = cash + unrealized(price)
        curve.append({
            'ts': row['ts'], 'equity': eq_now, 'regime': regime,
            'module': active or 'FLAT',
            'pnl_trend': pnl_trend, 'pnl_grid': pnl_grid,
            'pnl_transition': pnl_transition,
        })

    return pd.DataFrame(curve), trades, {
        'pnl_trend': pnl_trend, 
        'pnl_grid': pnl_grid, 
        'pnl_transition': pnl_transition
 

tm = TransitionManager


# Setiap bar/interval:
df = classify_regimes(df, tm)
regime = df['regime'].iloc[-1]
action, module = tm.update(bar_idx, regime)

if action == 'DEACTIVATE':
    # GRID: cancel semua open order + flatten (pakai fungsi yang sudah ada)
    # TREND: kirim market close
    eksekusi_deactivate(module_lama, harga_sekarang)

elif action == 'ACTIVATE':
    if module == Module.GRID:
        proposal = grid_engine.buat_proposal(df, tm) 
    elif module == Module.TREND:
        sig = trend_module.detect_trend_entry(df, -1, regime, equity, tm)
        if sig.action != 'hold':
            kirim_trend_order(sig) 

# ═══════════════════════════════════════════════════════════
# KILL SWITCH
# ═══════════════════════════════════════════════════════════
@dataclass
class KillSwitchState:
    halted: bool = False
    reason: str = ''
    halted_at: float = 0.0
    peak_equity: float = 0.0


class KillSwitch:
    def __init__(self, initial_equity, cfg):
        self.cfg = cfg
        self.state = KillSwitchState(peak_equity=initial_equity)

    def update(self, equity):
        if equity > self.state.peak_equity:
            self.state.peak_equity = equity

        if self.state.peak_equity <= 0:
            return

        dd = (equity - self.state.peak_equity) / self.state.peak_equity

        if not self.state.halted and dd < -self.cfg['max_total_dd']:
            import time
            self.state.halted = True
            self.state.reason = f'max_dd_breach ({dd:.2%})'
            self.state.halted_at = time.time()
            print(f"🚨 KILL SWITCH: {self.state.reason}")
            return True

        return False

    def is_halted(self):
        return self.state.halted

    def snapshot(self):
        return {
            'halted': self.state.halted,
            'reason': self.state.reason,
            'halted_at': self.state.halted_at,
            'peak_equity': self.state.peak_equity,
        }

    def restore(self, snap):
        if not snap:
            return
        self.state.halted = snap.get('halted', False)
        self.state.reason = snap.get('reason', '')
        self.state.halted_at = snap.get('halted_at', 0.0)
        self.state.peak_equity = snap.get('peak_equity', self.state.peak_equity)

# ════════════════════════════════════════════════════
# METRICS (grid-specific)
# ════════════════════════════════════════════════════
def metrics(curve, trades, cfg=CFG):
    eq = curve['eq'].values
    ret = np.diff(eq) / eq[:-1]
    bpy = cfg['bars_per_year']

    init = cfg['initial_capital']

    total = eq[-1]/init - 1
    years = len(ret)/bpy
    cagr = (eq[-1]/init)**(1/years)-1 if years > 0 else 0
    sharpe = ret.mean()/(ret.std()+1e-9)*np.sqrt(bpy)

    peak = np.maximum.accumulate(eq)
    mdd = ((eq-peak)/peak).min()

    # –––––––– Grid-specific metrics
    buys = [f for f in fills if f.side == 'BUY']
    sells = [f for f in fills if f.side == 'SELL']
    wins = [t for t in trades if t['pnl'] > 0]
    losses = [t for t in trades if t['pnl'] <= 0]

    gw = sum(t['pnl'] for t in wins); gl = abs(sum(t['pnl'] for t in losses))
    return {
        'total_return': total, 'cagr': cagr, 'sharpe': sharpe, 'max_dd': mdd,
        'num_trades': len(trades),
        'win_rate': len(wins)/len(trades) if trades else 0,
        'profit_factor': gw/gl if gl > 0 else float('inf'),
        'avg_trade': np.mean([t['pnl'] for t in trades]) if trades else 0,
    
    # –––––––––– Utilisasi inventory
    max_inventory = curve['open_positions'].max()
    time_in_market = (curve['open_positions'] > 0).mean()

    return {
        'total_return': total_return,
        'cagr': cagr,
        'sharpe': sharpe,
        'max_dd': max_dd,
        'total_buys': len(buys),
        'total_sells': len(sells),
        'cycles_completed': len(cycle_pnls),
        'winning_cycles': len([p for p in cycle_pnls if p > 0]),
        'avg_profit_per_cycle': avg_profit_per_cycle,
        'profit_per_cycle_pct': profit_per_cycle_pct,
        'max_inventory_levels': int(max_inventory),
        'time_in_market': time_in_market,
    }

# ═══════════════════════════════════════════════════
# Demo Trading Execution Loop
# ════════════════════════════════════════════════════
def run_demo_loop(symbols, interval_sec=60):
    """
    Loop demo: fetch candles → sinyal → place order ke Bitget demo.
    paptrading:1 otomatis di header.
    """
    client = BitgetClient()
    print('Account settings:', client.get_settings())

    for sym in symbols:
        client.set_leverage(sym)   # leverage dari CFG
        print(f'  Leverage {sym} = {CFG["leverage"]}x')

    while True:
        for sym in symbols:
            candles = client.get_candles(sym, granularity='1H', limit=300)
            df = pd.DataFrame(candles, columns=['ts','open','high','low','close','vol','quote'])
            df['ts'] = pd.to_datetime(df['ts'].astype(float), unit='ms')
            for c in ['open','high','low','close']:
                df[c] = df[c].astype(float)

            df = add_indicators(df)
            df = classify_regimes(df)
            row = df.iloc[-1]
            regime = row['regime']

            # Sizing fee-aware
            ticker = client.get_ticker(sym)
            last_px = float(ticker[0]['lastPrice'])

            if regime in ('TREND_UP', 'TREND_DOWN'):
                side = 'buy' if regime == 'TREND_UP' else 'sell'
                pos_side = 'long' if regime == 'TREND_UP' else 'short'
                atr = row['atr']
                if pd.notna(atr) and atr > 0:
                    risk = CFG['initial_capital'] * CFG['risk_per_trade']
                    qty = risk / (CFG['atr_stop_mult'] * atr)
                    qty = min(qty, CFG['initial_capital'] * CFG['leverage'] / last_px)

                    # round ke precision
                    spec = [x for x in client.get_instruments()
                            if x['symbol'] == sym][0]
                    prec = int(spec['quantityPrecision'])
                    qty = float(Decimal(str(qty)).quantize(
                        Decimal(1).scaleb(-prec), rounding=ROUND_DOWN))

                    if qty * last_px >= float(spec['minOrderAmount']):
                        client.place_order(
                            sym, side, pos_side, 'market', qty,
                            client_oid=f'trend_{int(time.time())}')

            elif regime == 'RANGE':

                # grid limit orders (maker)
                sp = CFG['grid_spacing']
                for k in range(1, CFG['grid_levels']+1):
                    buy_px = last_px * (1 - sp)**k
                    sell_px = last_px * (1 + sp)**k
                    # ... place limit post-only orders
                    # (dipotong untuk ringkas — sama seperti backtest logic)

        time.sleep(interval_sec)

# ════════════════════════════════════════════════════
# VISUAL REPORT
# ════════════════════════════════════════════════════
def plot_hybrid(df, curve, trades, attribution, save='hybrid_report.png'):
    fig = plt.figure(figsize=(16, 14))
    gs = fig.add_gridspec(4, 1, height_ratios=[2.5, 1.2, 1, 1.2])

    ax1 = fig.add_subplot(gs[0])
    cur = curve.reset_index(drop=True)
    price_df = df[df['ts'].isin(cur['ts'])].reset_index(drop=True)
    ax1.plot(price_df['ts'], price_df['close'], color='black', lw=0.8)
    for i in range(len(cur) - 1):
        r = cur['regime'].iloc[i]
        color = {'TREND_UP': 'green', 'TREND_DOWN': 'green',
                 'RANGE': 'orange', 'HIGH_VOL': 'red'}.get(r, 'gray')
        ax1.axvspan(cur['ts'].iloc[i], cur['ts'].iloc[i+1],
                    color=color, alpha=0.06)
    ax1.set_ylabel("Price ($)")
    ax1.set_title("Price + Regime (hijau=TREND, oranye=RANGE, merah=HIGH_VOL)",
                  fontsize=11, fontweight='bold')
    ax1.grid(alpha=0.3)

    ax2 = fig.add_subplot(gs[1])
    ax2.plot(curve['ts'], curve['equity'], color='#1f77b4', lw=1.3)
    ax2.axhline(CFG['initial_capital'], color='gray', ls='--', alpha=0.6)
    ax2.fill_between(curve['ts'], CFG['initial_capital'], curve['equity'],
                     where=curve['equity'] >= CFG['initial_capital'],
                     color='green', alpha=0.12)
    ax2.fill_between(curve['ts'], CFG['initial_capital'], curve['equity'],
                     where=curve['equity'] < CFG['initial_capital'],
                     color='red', alpha=0.12)
    ax2.set_ylabel("Equity ($)")
    ax2.grid(alpha=0.3)

    ax3 = fig.add_subplot(gs[2])
    eq = curve['equity'].values
    dd = (eq - np.maximum.accumulate(eq)) / np.maximum.accumulate(eq) * 100
    ax3.fill_between(curve['ts'], dd, 0, color='#d62728', alpha=0.4)
    ax3.set_ylabel("Drawdown (%)")
    ax3.grid(alpha=0.3)

    ax4 = fig.add_subplot(gs[3])
    ax4.plot(curve['ts'], curve['pnl_trend'], label='Trend PnL',
             color='green', lw=1.5)
    ax4.plot(curve['ts'], curve['pnl_grid'], label='Grid PnL',
             color='orange', lw=1.5)
    ax4.plot(curve['ts'], curve['pnl_transition'],
             label='Transition (exit cost)', color='red', lw=1.2, ls='--')
    ax4.axhline(0, color='gray', lw=0.5)
    ax4.set_ylabel("Cumulative PnL ($)")
    ax4.set_xlabel("Time")
    ax4.legend(loc='upper left', fontsize=9)
    ax4.grid(alpha=0.3)

    plt.tight_layout()
    plt.savefig(save, dpi=110, bbox_inches='tight')
    plt.close()
    print(f"  → Saved: {save}")


# ════════════════════════════════════════════════════
# MAIN + PERBANDINGAN "TANPA FILTER"
# ════════════════════════════════════════════════════
def main():
    print("=" * 70)
    print(" HYBRID GRID + TREND BOT")
    print("=" * 70)

    print("\n[1/5] Loading data...")
    df = load_data()

    print("[2/5] Indicators + regime state machine...")
    df = add_indicators(df)
    df = classify_regimes(df)
    rc = df['regime'].value_counts()
    print(f"  Regime distribution:")
    for r in ['TREND_UP', 'TREND_DOWN', 'RANGE', 'HIGH_VOL']:
        n = rc.get(r, 0)
        print(f"    {r:12s}: {n:>6d} ({n/len(df):5.1%})")

    print("\n[3/5] Backtest HYBRID (trend + grid)...")
    curve_h, trades_h, attrib_h = backtest_hybrid(df, True, True)
    m_h = metrics(curve_h, trades_h)

    print("[4/5] Backtest TREND-ONLY...")
    curve_t, trades_t, attrib_t = backtest_hybrid(df, True, False)
    m_t = metrics(curve_t, trades_t)

    print("[5/5] Backtest GRID-ONLY...")
    curve_g, trades_g, attrib_g = backtest_hybrid(df, False, True)
    m_g = metrics(curve_g, trades_g)

    # Comparison table
    print("\n" + "═" * 70)
    print(" PERBANDINGAN MODE")
    print("═" * 70)
    print(f"  {'Metric':<20s} {'HYBRID':>14s} {'TREND':>14s} {'GRID':>14s}")
    print("  " + "─" * 64)
    for k in ['total_return', 'sharpe', 'max_dd', 'num_trades',
              'win_rate', 'profit_factor', 'time_in_market']:
        vals = [m_h[k], m_t[k], m_g[k]]
        if k in ('total_return', 'max_dd', 'win_rate', 'time_in_market'):
            row = "  " + f"{k:<20s}" + "".join(f"{v:>14.2%}" for v in vals)
        else:
            row = "  " + f"{k:<20s}" + "".join(f"{v:>14.3f}" for v in vals)
        print(row)

    print("\n" + "─" * 70)
    print(" ATTRIBUTION HYBRID")
    print("─" * 70)
    print(f"  Trend PnL      : ${attrib_h['pnl_trend']:>10,.2f}")
    print(f"  Grid PnL       : ${attrib_h['pnl_grid']:>10,.2f}")
    print(f"  Transition cost: ${attrib_h['pnl_transition']:>10,.2f}")
    total_attr = sum(attrib_h.values())
    print(f"  Net            : ${total_attr:>10,.2f}")

    plot_hybrid(df, curve_h, trades_h, attrib_h)

    # Overlay comparison
    plt.figure(figsize=(14, 6))
    plt.plot(curve_h['ts'], curve_h['equity'], label='HYBRID', lw=1.8, color='#1f77b4')
    plt.plot(curve_t['ts'], curve_t['equity'], label='TREND-only', lw=1.2, color='green', alpha=0.7)
    plt.plot(curve_g['ts'], curve_g['equity'], label='GRID-only', lw=1.2, color='orange', alpha=0.7)
    plt.axhline(CFG['initial_capital'], color='gray', ls='--', alpha=0.5)
    plt.title("Equity Curve: Hybrid vs Single-Strategy", fontsize=12, fontweight='bold')
    plt.ylabel("Equity ($)")
    plt.legend()
    plt.grid(alpha=0.3)
    plt.tight_layout()
    plt.savefig('comparison.png', dpi=110, bbox_inches='tight')
    plt.close()
    print("\n  → Saved: comparison.png")

    return df, (curve_h, m_h, attrib_h), (curve_t, m_t), (curve_g, m_g)

# ═══════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════
def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--once", action="store_true", help="Satu iterasi lalu keluar")
    parser.add_argument("--loop", action="store_true", help="Loop terus")
    parser.add_argument("--demo", action="store_true", help="Kirim order ke demo (paptrading:1)")
    parser.add_argument("--dry-run", action="store_true", help="Tidak kirim order (default)")
    parser.add_argument("--interval", type=int, default=None, help="Interval detik")
    args = parser.parse_args()

    if not args.once and not args.loop:
        parser.error("Pilih --once atau --loop")

    if args.demo:
        CFG["dry_run"] = False
        CFG["demo"] = True
    if args.dry_run:
        CFG["dry_run"] = True
    if args.interval:
        CFG["poll_interval_sec"] = args.interval

    print("=" * 60)
    print(" HYBRID GRID + TREND RUNNER (BITGET UTA v3)")
    print("=" * 60)
    print(f"  Symbol   : {args.symbol}")
    print(f"  Mode     : {CFG['mode']}")
    print(f"  Dry run  : {CFG['dry_run']}")
    print(f"  Demo     : {CFG['demo']}")
    print(f"  Interval : {CFG['poll_interval_sec']}s")
    print(f"  Max DD   : {CFG['max_total_dd']:.1%}")
    print("=" * 60)

    if not validate_all(CFG):
        print("\n❌ Validasi gagal — fix config dulu")
        sys.exit(1)

    client = _load_bitget_client(CFG)
    state = load_state()

    if args.once:
        run_once(client, args.symbol, state, CFG)
        print("\n✅ Selesai (--once)")
    else:
        print(f"\n🔁 Loop mode, interval {CFG['poll_interval_sec']}s. Ctrl+C stop.")
        try:
            while True:
                try:
                    state = run_once(client, args.symbol, state, CFG)
                except Exception as e:
                    print(f"  ❌ Error iterasi: {e}")
                time.sleep(CFG["poll_interval_sec"])
        except KeyboardInterrupt:
            print("\n⏹  Dihentikan. State tersimpan di hybrid_state.json")


if __name__ == '__main__':
    print("Hybrid Config Validation")
    print("=" * 50)
    ok = validate_all()
    print("=" * 50)
    print("RESULT:", "✅ READY" if ok else "❌ FIX CONFIG DULU")
    results = main()
