# Bot-Tree


---

## Arsitektur


### Tiga loop grid

---

### Aturan grid


---

## Struktur file
 
---

## Persyaratan

- Python 3.10+, `requirements.txt`: `ccxt`, `python-dotenv`, `pandas`, `requests`
- Akun Bitget **UTA Demo**, API key baca + trade (**tanpa** withdraw)
- Jangan commit `.env` atau API key

## Instalasi

### Termux (Android)

```bash
pkg update && pkg upgrade -y
pkg install python git nano python-cryptography -y
pip install requests pandas numpy matplotlib optuna.
git clone https://github.com/Kukuhflaren/Bot-Tree.git && cd Bot-Tree
python -m venv --system-site-packages venv
source venv/bin/activate
pip install --no-deps ccxt
pip install python-dotenv certifi requests aiohttp yarl typing_extensions pandas
cp env.example .env
nano .env
```

### Windows (CMD)

```bat
cd /d "path\to\Bot-Tree"
py -3.12 -m venv venv
call venv\Scripts\activate.bat
pip install -r requirements.txt
copy env.example .env
notepad .env
```

---

## Konfigurasi `.env`

Salin dari `env.example`. Parameter strategi hanya lewat `.env` (dibaca `config.py` dan `hybrid_config.py`).

Syarat agar order Demo boleh dikirim (`demo_phase7._demo_config_ok`):

```dotenv
MODE=demo
DRY_RUN=off
DEMO_API=on
DEMO_CONFIRM=UJI_DEMO_SAYA_PAHAM
BITGET_API_KEY=
BITGET_SECRET_KEY=
BITGET_PASSPHRASE=
BITGET_UTA=on
```

---

## Langkah menjalankan



### File runtime 

---

## Troubleshooting


---

## Pengujian dan batasan



## Menuju Live



## Arsip



## Peringatan

- Eksperimen, bukan nasihat keuangan.
- Demo bukan Live. Fee, funding, dan slippage bisa menghapus edge uji singkat.
- Jangan commit `.env` atau API key. Jangan aktifkan izin withdraw.
