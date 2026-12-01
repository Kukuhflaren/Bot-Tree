"""Tes offline: ghost order pada runner Demo (uji_demo_unified)."""
import json
import tempfile
from datetime import datetime, timedelta, timezone

import ccxt

import config
import uji_demo_unified as u


class BursaKosong:
    """Bitget Demo tanpa order dan tanpa posisi."""
    def __init__(self, open_orders=None, closed_orders=None, positions=None):
        self._open = open_orders or []
        self._closed = closed_orders or []
        self._pos = positions or []

    def fetch_positions(self, *a, **k):
        return self._pos

    def fetch_open_orders(self, *a, **k):
        return self._open

    def fetch_closed_orders(self, *a, **k):
        return self._closed


def _item(umur_detik, **extra):
    waktu = datetime.now(timezone.utc) - timedelta(seconds=umur_detik)
    item = {
        "timestamp": waktu.isoformat(), "symbol": "CL/USDT:USDT", "direction": "SHORT",
        "entry": 83.281, "sl": 84.308, "tp": 81.786, "notional": 5.8,
        "client_oid": "bt-ghost-1", "order_observed": False, "submission_uncertain": True,
    }
    item.update(extra)
    return item


def _jalankan(bursa, item):
    jurnal = tempfile.mktemp(suffix=".jsonl")
    state = {"active": {"bt-ghost-1": item}}
    u.reconcile_demo_state(bursa, state, jurnal)
    return state, jurnal


def tes_ghost_tua_dibersihkan():
    state, jurnal = _jalankan(BursaKosong(), _item(config.DEMO_GHOST_GRACE_SECONDS + 60))
    assert state["active"] == {}, "ghost tanpa bukti di exchange harus dihapus"
    assert "ghost_cleared" in open(jurnal).read()
    print("  [OK] ghost order (tidak ada di Bitget, lewat masa tunggu) dibersihkan otomatis + dijurnal")


def tes_ghost_baru_masih_ditahan():
    state, _ = _jalankan(BursaKosong(), _item(5))
    assert "bt-ghost-1" in state["active"] and state["active"]["bt-ghost-1"]["submission_uncertain"] is True
    print("  [OK] entri baru (masih dalam masa tunggu) tidak dihapus terburu-buru")


def tes_order_ada_di_exchange_tidak_dihapus():
    ada = {"id": "123", "clientOrderId": "bt-ghost-1", "status": "open", "info": {}}
    state, _ = _jalankan(BursaKosong(open_orders=[ada]), _item(9999))
    assert "bt-ghost-1" in state["active"] and state["active"]["bt-ghost-1"]["order_observed"] is True
    selesai = {"id": "123", "clientOrderId": "bt-ghost-1", "status": "canceled", "filled": 0, "timestamp": 1, "info": {}}
    state, _ = _jalankan(BursaKosong(closed_orders=[selesai]), _item(9999))
    assert "bt-ghost-1" in state["active"], "ada jejak order selesai: jalur normal yang menangani, bukan ghost"
    print("  [OK] order yang ada jejaknya di Bitget tidak pernah dihapus sebagai ghost")


def tes_submit_pasti_vs_tidak_pasti():
    assert u._penolakan_pasti(ccxt.InsufficientFunds("saldo kurang")) is True
    assert u._penolakan_pasti(ccxt.BadSymbol("PONS")) is True
    assert u._penolakan_pasti(ccxt.InvalidOrder("min notional")) is True
    assert u._penolakan_pasti(ccxt.RequestTimeout("timeout")) is False
    assert u._penolakan_pasti(ccxt.ExchangeNotAvailable("down")) is False
    assert u._penolakan_pasti(RuntimeError("respons tanpa id")) is False
    print("  [OK] penolakan pasti (hapus entri) dibedakan dari error jaringan (tahan & rekonsiliasi)")


if __name__ == "__main__":
    print("Tes ghost order Demo")
    tes_ghost_tua_dibersihkan()
    tes_ghost_baru_masih_ditahan()
    tes_order_ada_di_exchange_tidak_dihapus()
    tes_submit_pasti_vs_tidak_pasti()
    print("Semua tes ghost order lolos")
