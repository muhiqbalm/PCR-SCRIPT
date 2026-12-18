# POEditor Localization Manager

Skrip Python untuk terhubung dengan platform [POEditor](https://poeditor.com) melalui **POEditor API v2**: mengunduh language pack per bahasa maupun mengekstrak dan menggabungkan localization menjadi satu file JSON terstruktur.

---

## Struktur Project

```text
.
├── main.py                      # Entry point utama (python main.py)
├── poeditor_downloader.py       # Wrapper kompatibilitas CLI & import lama
├── poeditor_check.py            # Wrapper diagnosis koneksi & token POEditor
├── requirements.txt             # Dependensi Python
├── .env.example                 # Template konfigurasi environment
├── .gitignore                   # Aturan file yang diabaikan Git
├── src/
│   └── poeditor_sync/
│       ├── __init__.py          # Ekspor API publik
│       ├── config.py            # Konfigurasi .env & konstanta format
│       ├── client.py            # Client HTTP POEditor API v2
│       ├── extractor.py         # Unduh, ekstrak, dan gabung JSON localization
│       ├── oracle_db.py         # Koneksi & insert language pack BLOB ke Oracle DB
│       ├── cli.py               # Menu interaktif & parser argumen CLI
│       └── check.py             # Utilitas troubleshooting API & environment
├── tests/
│   ├── __init__.py
│   └── test_poeditor_sync.py    # Unit test
├── logs/                        # File log otomatis (poeditor_download.log)
└── language_packs/              # Direktori output hasil unduhan/ekstraksi
```

---

## Prasyarat & Instalasi

1. **Python 3.10+**
2. Buat virtual environment & install dependensi:
   ```bash
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Salin `.env.example` menjadi `.env` dan isi kredensial Anda:
   ```bash
   copy .env.example .env
   ```
   Isi minimal:
   ```dotenv
   POEDITOR_API_TOKEN=token_api_poeditor_anda
   POEDITOR_PROJECT_ID=        # Opsional jika memilih project dari menu
   POEDITOR_EXPORT_TYPE=key_value_json
   POEDITOR_OUTPUT_DIR=language_packs

   # Konfigurasi Oracle DB (jika ingin insert ke CONTENT.LANGUAGE_CONTENT_DATA)
   ORACLE_HOST=localhost
   ORACLE_PORT=1521
   ORACLE_SERVICE_NAME=ORCLPDB1
   ORACLE_USER=user_oracle_anda
   ORACLE_PASSWORD=password_oracle_anda
   ORACLE_CREATED_BY=SYSTEM
   ORACLE_UPDATED_BY=SYSTEM
   ```

4. *(Opsional)* Uji koneksi & token sebelum menjalankan program:
   ```bash
   python poeditor_check.py
   ```

---

## Cara Menjalankan

### 1. Mode Menu Interaktif (Default)

```bash
python main.py
```
*(atau `python poeditor_downloader.py`)*

Menu yang tersedia:
1. **Extract & gabung localization ke satu JSON (1 project)** — pilih project yang tersedia di akun POEditor, pilih bahasa, (opsional) petakan kode bahasa (default `id:id-ID,en:en-ID,en-us:en-ID`), pantau progress bar unduhan, lalu simpan ke `language_packs/<nama_project>.json` dengan format:
   ```json
   {
     "id-ID": {
       "hello": "Halo"
     },
     "en-ID": {
       "hello": "Hello"
     }
   }
   ```
2. **Extract & gabung localization dari 2 project ke satu JSON** — pilih 2 project POEditor berbeda, pilih bahasa dari masing-masing project, lalu gabungkan hasilnya menjadi satu file JSON (`language_packs/<Project1>_<Project2>.json`).
3. **Insert file JSON Maverick dari `language_packs/` ke Oracle DB** — khusus untuk file project **Maverick** (misal `Maverick_R5.json`, `Maverick_R6.json`), lihat preview (`LANGUAGE_VERSION` terakhir → baru, `APPLICATION_DATA.LANGUAGE_PACK_VERSION`, jumlah key per bahasa, ukuran BLOB, `VERSION=1`, `CREATED_BY`/`UPDATED_BY`), lalu konfirmasi sebelum `INSERT` ke `CONTENT.LANGUAGE_CONTENT_DATA` dan `UPDATE` `LANGUAGE_PACK_VERSION` di `CONTENT.APPLICATION_DATA` dalam satu transaksi.
4. **Test koneksi ke Oracle DB** — uji koneksi ke server Oracle DB, cek session user/database, dan verifikasi akses ke tabel `LANGUAGE_CONTENT_DATA` serta `APPLICATION_DATA`.
5. **Lihat daftar project & bahasa** — cek semua project dan persentase terjemahan.
6. **Keluar** — menutup program.

### 2. Mode CLI Langsung (Non-Interaktif / CI-CD)

- Unduh per bahasa (memakai `POEDITOR_PROJECT_ID` di `.env`):
  ```bash
  python main.py --download
  ```
- Langsung extract & gabung ke satu file JSON:
  ```bash
  python main.py --merge --output-file language_packs/localization.json
  ```
  Tambahkan `--lang-map id:id-ID,en:en-ID` jika kode di POEditor perlu dipetakan ke format target.
- Uji koneksi ke Oracle DB langsung tanpa menu:
  ```bash
  python main.py --test-db
  ```
- Insert file JSON langsung ke Oracle DB (dengan preview & konfirmasi):
  ```bash
  python main.py --insert-db language_packs/Maverick_R6.json
  ```

### 3. Dipanggil dari Kode Python

```python
from pathlib import Path
from poeditor_sync import POEditorClient, POEditorConfig, extract_and_merge_localizations

config = POEditorConfig()
client = POEditorClient(config)
merged = extract_and_merge_localizations(
    config=config,
    client=client,
    language_mapping={"id": "id-ID", "en": "en-ID"},
    output_file=Path("language_packs/localization.json"),
)
```

---

## Menjalankan Unit Test

```bash
python -m unittest discover -s tests -v
```
