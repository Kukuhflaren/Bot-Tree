# Archive

File yang sudah **tidak dipakai jalur aktif**. Tidak dihapus: riwayat git utuh, bisa dipulihkan dengan
`git mv archive/<path> .` (untuk skrip yang dipulihkan, pastikan impor modulnya masih ada).

| Folder | Isi |
|--------|-----|
| `scripts/` | runner scalping/Trend-Grid lama (`uji_demo.py`, `uji_demo_unified.py`, `demo_journal.py`, `demo_metrics.py`), `grid_runner.py` lama, `signal_engine.py`, util ghost/reset/cek |
| `ai/` | penilai AI lama |
| `dashboard/` | dashboard lama |
| `paper/` | simulasi Paper lokal |
| `duplikat/` | patch dan salinan lama (`apply_v3_order_fix`, `apply_strip_paper`, dst.) |
| `data_samples/` | contoh data lama: `state_paper_lama.json`, `demo_backups/`, `signal.json`, `daftar_40.json` |
| `docs/` | catatan fase lama, `Website/` (halaman "Sinyal & Bot Grid Scalping") |
| `logs/` | rekaman sesi terminal lama |

Jalur aktif ada di root: `hybrid_runner.py` dan `grid_manager.py`. Lihat `README.md` di root.
