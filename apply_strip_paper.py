#!/usr/bin/env python3
"""Lepas Paper/Phase 6 dari uji_demo_unified.py (jalankan sekali di folder Bot-Tree)."""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

p = Path("uji_demo_unified.py")
if not p.exists():
    sys.exit("uji_demo_unified.py tidak ditemukan")

t = p.read_text(encoding="utf-8")
if "Runner Demo Bitget murni" in t and "paper_phase6" not in t and "tes_paper_partial" not in t:
    print("Sudah Demo-murni — tidak ada yang diubah.")
    raise SystemExit(0)

t = re.sub(
    r'^"""[\s\S]*?"""',
    '"""Runner Demo Bitget murni (tanpa Paper / Phase 6).\n\n'
    "Paper dan Demo punya state/journal terpisah — tidak digabung.\n"
    "Tanpa --send-demo: preflight saja. Dengan --send-demo: order ke akun Demo.\n\n"
    "Pakai:\n"
    "  python uji_demo.py --once --send-demo --refresh\n"
    '"""',
    t,
    count=1,
)

t = t.replace("import paper_phase6\n", "")
t = t.replace("import state as st\n", "")
t = t.replace(
    "import paper_journal\nimport paper_metrics\n",
    "import paper_journal  # util JSONL generik (journal Demo)\n"
    "import paper_metrics  # util ringkasan event\n",
)

_ps = t.find("PIPELINE_STEPS = (")
if _ps < 0:
    sys.exit("PIPELINE_STEPS tidak ditemukan")
_rest = t[_ps:]
_end_rel = None
depth = 0
for i, ch in enumerate(_rest):
    if ch == "(":
        depth += 1
    elif ch == ")":
        depth -= 1
        if depth == 0:
            _end_rel = i
            break
if _end_rel is None:
    sys.exit("penutup PIPELINE_STEPS tidak ditemukan")
new_ps = (
    "PIPELINE_STEPS = (\n"
    '    ("cek_koneksi.py", []),\n'
    '    ("penyaring.py", []),\n'
    '    ("cek_risk_universe.py", []),\n'
    '    ("cek_kelayakan.py", []),\n'
    '    ("signal_engine.py", []),\n'
    ")"
)
t = t[:_ps] + new_ps + t[_ps + _end_rel + 1 :]

t = re.sub(
    r"def demo_gate\(\) -> tuple\[bool, str\]:[\s\S]*?(?=\ndef )",
    "def demo_gate() -> tuple[bool, str]:\n"
    "    if not getattr(config, \"DEMO_LOOP_EXECUTION_VERIFIED\", False):\n"
    "        return False, \"DEMO_LOOP_EXECUTION_VERIFIED harus on setelah validasi manual Phase 7\"\n"
    "    accepted, reason = demo_phase7._demo_config_ok()\n"
    "    if not accepted:\n"
    "        return False, reason\n"
    "    if config.MAX_OPEN_TOKENS < 1:\n"
    "        return False, \"MAX_OPEN_TOKENS harus minimal 1\"\n"
    "    return True, \"gate demo lolos\"\n\n\n",
    t,
    count=1,
)

t = t.replace(
    'description="Uji terpadu Demo: scanner + Paper/Phase 6 + Demo/Phase 7"',
    'description="Uji Demo Bitget murni (tanpa Paper/Phase 6)"',
)
t = re.sub(r" *parser\.add_argument\(\"--paper-journal\".*\n", "", t)
t = re.sub(r" *paper_state = st\.muat\(\)\n", "", t)
t = re.sub(r" *st\.simpan\(paper_state\)\n", "", t)

m = re.search(
    r"            scanner_ok, output = run_command\(\n"
    r"                \"scanner\.py\",[\s\S]*?"
    r"            print\(\"=== PHASE 7 / DEMO ===\"\)\n",
    t,
)
if m:
    t = t[: m.start()] + '            print("=== DEMO ===")\n' + t[m.end() :]
else:
    m2 = re.search(
        r"            scanner_ok, output = run_command\([\s\S]*?print\(\"=== PHASE 7 / DEMO ===\"\)\n",
        t,
    )
    if m2:
        t = t[: m2.start()] + '            print("=== DEMO ===")\n' + t[m2.end() :]
    else:
        print("PERINGATAN: blok scanner/phase6 tidak ditemukan — periksa manual")

t = t.replace(
    'elif scanner_ok and refresh_ok and demo_state["pipeline_ready"]:',
    'elif refresh_ok and demo_state["pipeline_ready"]:',
)
t = t.replace(
    'print("Paper/Phase 6 tetap diaudit terpisah dari Demo/Phase 7.")',
    'print("Mode: Demo murni (Paper/Phase 6 tidak dijalankan).")',
)
t = re.sub(r' *print\(f"Paper journal: \{args\.paper_journal\}"\)\n', "", t)

lines = []
for line in t.splitlines(keepends=True):
    if any(
        x in line
        for x in (
            "paper_phase6",
            "paper_state",
            "args.paper_journal",
            "PHASE 6 / PAPER",
            "tes_paper_partial",
            "tes_paper_slippage",
        )
    ):
        continue
    lines.append(line)
t = "".join(lines)

try:
    ast.parse(t)
except SyntaxError as exc:
    sys.exit(f"Hasil patch tidak valid Python: {exc}")

p.write_text(t, encoding="utf-8")
print("OK — uji_demo_unified.py sekarang Demo-murni (tanpa Paper/Phase 6).")
print("Jalankan: python uji_demo.py --once --send-demo --refresh")
