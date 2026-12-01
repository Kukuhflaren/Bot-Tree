#!/usr/bin/env python3
"""Pindahkan file paper/phase6/tes/duplikat ke archive/ (tidak dihapus).

  python rapihkan_repo.py
"""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent

MOVES = {
    "archive/paper": [
        "paper.py", "paper_phase6.py", "paper_trades.jsonl",
        "tes_paper_partial.py", "tes_paper_slippage.py", "tes_phase6.py",
        "uji_paper_demo.py", "scanner.py",
    ],
    "archive/tests": [
        "tes_bitget_orders.py", "tes_cek_kelayakan.py", "tes_demo_order_ukuran.py",
        "tes_demo_phase7.py", "tes_ghost_order.py", "tes_indikator.py",
        "tes_penyaring_lokal.py", "tes_reset_demo_data.py", "tes_strategi_sederhana.py",
        "tes_tp_sl_metode.py", "tes_uji_demo_unified.py",
    ],
    "archive/docs": [
        "PHASE6.md", "PHASE7.md", "PHASE_ROADMAP.md", "FASE_A.md", "FASE_STATUS.md",
        "PATCH_DEMO_FIX.md", "DEMO_ONLY.md",
    ],
    "archive/duplikat": [
        "uji-demo_unified.py", "uji_demo_unified.py.part1", "assemble_uji.sh",
        "phase7_config.py", "apply_demo_fix.py", "apply_strip_paper.py",
        "loop_otomatis.sh", "loop_otomatis.sh.save",
    ],
}


def main() -> None:
    moved = 0
    for rel_dir, names in MOVES.items():
        dest_dir = ROOT / rel_dir
        dest_dir.mkdir(parents=True, exist_ok=True)
        for name in names:
            src = ROOT / name
            if not src.exists():
                continue
            dest = dest_dir / name
            if dest.exists():
                print(f"  skip (sudah di arsip): {name}")
                continue
            shutil.move(str(src), str(dest))
            print(f"  {name} -> {rel_dir}/")
            moved += 1
    note = ROOT / "archive" / "README.md"
    note.write_text(
        "# Archive\n\n"
        "File paper/Phase6/tes/duplikat dipindah ke sini agar root fokus Demo.\n"
        "Tidak dihapus. Util paper_journal.py / paper_metrics.py tetap di root "
        "(journal Demo).\n",
        encoding="utf-8",
    )
    print(f"Selesai. {moved} file dipindah ke archive/.")
    print("Inti: config, indikator, signal_engine, penyaring, risk, bitget_orders,")
    print("  demo_phase7, uji_demo, uji_demo_unified, bersihkan_ghost_demo.")


if __name__ == "__main__":
    main()
