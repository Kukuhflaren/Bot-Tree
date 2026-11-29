#!/usr/bin/env python3
"""Lepas Paper/Phase 6 dari uji_demo_unified.py (jalankan sekali di folder Bot-Tree)."""
from __future__ import annotations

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
    '''"""Runner Demo Bitget murni (tanpa Paper / Phase 6).

Paper dan Demo punya state/journal terpisah — tidak digabung.
Tanpa --send-demo: preflight saja. Dengan --send-demo: order ke akun Demo.

Pakai:
  python uji_demo.py --once --send-demo --refresh
  python uji_demo_unified.py --days 14 --interval 300 --send-demo --refresh
"""''',
    t,
    count=1,
)

t = t.replace("import paper_phase6\n", "")
t = t.replace("import state as st\n", "")
t = t.replace(
    "import paper_journal\nimport paper_metrics\n",
    "import paper_journal  # util JSONL generik (journal Demo)\nimport paper_metrics  # util ringkasan event\n",
)

t = re.sub(
    r"PIPELINE_STEPS = \([\s\S]*?\)",
    """PIPELINE_STEPS = (
    ("cek_koneksi.py", []),
    ("penyaring.py", []),
    ("cek_risk_universe.py", []),
    ("cek_kelayakan.py", []),
    ("signal_engine.py", []),
)""",
    t,
    count=1,
)

t = re.sub(
    r"def demo_gate\(\) -> tuple\[bool, str\]:[\s\S]*?return True, \"gate demo lolos[^\"]*\"\n",
    '''def demo_gate() -> tuple[bool, str]:
    if not getattr(config, "DEMO_LOOP_EXECUTION_VERIFIED", False):
        return False, "DEMO_LOOP_EXECUTION_VERIFIED harus on setelah validasi manual Phase 7"
    accepted, reason = demo_phase7._demo_config_ok()
    if not accepted:
        return False, reason
    if config.MAX_OPEN_TOKENS < 1:
        return False, "MAX_OPEN_TOKENS harus minimal 1"
    return True, "gate demo lolos"
''',
    t,
    count=1,
)

t = t.replace(
    'description="Uji terpadu Demo: scanner + Paper/Phase 6 + Demo/Phase 7"',
    'description="Uji Demo Bitget murni (tanpa Paper/Phase 6)"',
)
t = re.sub(r' *parser\.add_argument\("--paper-journal".*\n', "", t)
t = re.sub(r" *paper_state = st\.muat\(\)\n", "", t)
t = re.sub(r" *st\.simpan\(paper_state\)\n", "", t)

pat_block = re.compile(
    r"            scanner_ok, output = run_command\(\n"
    r"                \"scanner\.py\",[\s\S]*?"
    r"            print\(\"=== PHASE 7 / DEMO ===\"\)\n",
)
if pat_block.search(t):
    t = pat_block.sub('            print("=== DEMO ===")\n', t, count=1)
else:
    t = re.sub(
        r"            scanner_ok, output = run_command\([\s\S]*?print\(\"=== PHASE 7 / DEMO ===\"\)\n",
        '            print("=== DEMO ===")\n',
        t,
        count=1,
    )

t = t.replace(
    "elif scanner_ok and refresh_ok and demo_state[\"pipeline_ready\"]:",
    "elif refresh_ok and demo_state[\"pipeline_ready\"]:",
)
t = t.replace(
    'print("Paper/Phase 6 tetap diaudit terpisah dari Demo/Phase 7.")',
    'print("Mode: Demo murni (Paper/Phase 6 tidak dijalankan).")',
)
t = re.sub(r' *print\(f"Paper journal: \{args\.paper_journal\}"\)\n', "", t)

lines = []
for line in t.splitlines(keepends=True):
    if any(x in line for x in ("paper_phase6", "paper_state", "args.paper_journal", "PHASE 6 / PAPER")):
        continue
    lines.append(line)
t = "".join(lines)

import ast
try:
    ast.parse(t)
except SyntaxError as exc:
    sys.exit(f"Hasil patch tidak valid Python: {exc}")

p.write_text(t, encoding="utf-8")
print("OK — uji_demo_unified.py sekarang Demo-murni (tanpa Paper/Phase 6).")
print("Jalankan: python uji_demo.py --once --send-demo --refresh")
