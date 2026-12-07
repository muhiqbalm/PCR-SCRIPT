"""Skrip diagnosis koneksi, konfigurasi .env, dan validitas token POEditor API."""

import os
import socket
import sys

import requests
from dotenv import load_dotenv

from .config import FORMAT_TO_EXTENSION, POEDITOR_API_BASE_URL

PASS = "✅"
FAIL = "❌"
WARN = "⚠️ "


def hr() -> None:
    print("-" * 60)


def check_internet() -> bool:
    """Cek koneksi internet dasar."""
    print("\n[1] Cek Koneksi Internet")
    hr()
    try:
        socket.create_connection(("8.8.8.8", 53), timeout=5)
        print(f"{PASS} Koneksi internet tersedia.")
        return True
    except OSError:
        print(f"{FAIL} Tidak ada koneksi internet.")
        print("   → Pastikan perangkat terhubung ke internet.")
        return False


def check_poeditor_reachable() -> bool:
    """Cek apakah server POEditor API dapat dijangkau."""
    print("\n[2] Cek Keterjangkauan API POEditor")
    hr()
    try:
        r = requests.get("https://poeditor.com", timeout=10)
        print(f"{PASS} api.poeditor.com dapat dijangkau (HTTP {r.status_code}).")
        return True
    except requests.ConnectionError:
        print(f"{FAIL} Tidak dapat menjangkau poeditor.com.")
        print("   → Mungkin diblokir firewall/proxy. Coba dari jaringan lain.")
        return False
    except requests.Timeout:
        print(f"{WARN} Request ke poeditor.com timeout.")
        return False


def check_env_vars() -> tuple[bool, str, str]:
    """Periksa apakah variabel .env sudah terisi dengan benar."""
    print("\n[3] Cek Variabel .env")
    hr()
    token = os.getenv("POEDITOR_API_TOKEN", "")
    project_id = os.getenv("POEDITOR_PROJECT_ID", "")
    export_type = os.getenv("POEDITOR_EXPORT_TYPE", "key_value_json")

    placeholders = {"your_api_token_here", "YOUR_API_TOKEN", "", "none", "null"}
    all_ok = True

    if token.lower() in placeholders:
        print(f"{FAIL} POEDITOR_API_TOKEN: kosong atau masih placeholder!")
        print("   → Isi dengan token dari https://poeditor.com/account/api")
        all_ok = False
    elif len(token) < 20:
        print(f"{WARN} POEDITOR_API_TOKEN: terlalu pendek ({len(token)} karakter). Mungkin salah.")
        all_ok = False
    else:
        masked = token[:4] + "*" * (len(token) - 8) + token[-4:]
        print(f"{PASS} POEDITOR_API_TOKEN: terisi ({masked})")

    if project_id.lower() in {"your_project_id_here", "your_project_id", "", "0", "none"}:
        print(f"{WARN} POEDITOR_PROJECT_ID: belum diisi (opsional di mode menu, wajib untuk --download/--merge).")
    elif not project_id.isdigit():
        print(f"{WARN} POEDITOR_PROJECT_ID: '{project_id}' bukan angka. Project ID biasanya berupa angka.")
        all_ok = False
    else:
        print(f"{PASS} POEDITOR_PROJECT_ID: {project_id}")

    if export_type.lower() not in FORMAT_TO_EXTENSION:
        print(f"{FAIL} POEDITOR_EXPORT_TYPE: '{export_type}' tidak valid.")
        print(f"   → Pilihan: {', '.join(sorted(FORMAT_TO_EXTENSION.keys()))}")
        all_ok = False
    else:
        print(f"{PASS} POEDITOR_EXPORT_TYPE: {export_type}")

    return all_ok, token, project_id


def check_api_token(token: str) -> list[dict]:
    """Cek apakah token valid dengan memanggil /projects/list."""
    print("\n[4] Cek Validitas API Token (POST /projects/list)")
    hr()
    try:
        r = requests.post(
            f"{POEDITOR_API_BASE_URL}/projects/list",
            data={"api_token": token},
            timeout=15,
        )
        r.raise_for_status()
        body = r.json()
        status = body.get("response", {}).get("status")
        message = body.get("response", {}).get("message", "")

        if status != "success":
            print(f"{FAIL} Token ditolak oleh API POEditor: {message}")
            print("   → Buat token baru di: https://poeditor.com/account/api")
            return []

        projects = body.get("result", {}).get("projects", [])
        print(f"{PASS} Token valid. Ditemukan {len(projects)} project di akun ini:")
        for p in projects:
            print(f"   • ID: {p.get('id'):<10} | Nama: {p.get('name')}")
        return projects

    except requests.HTTPError as e:
        print(f"{FAIL} HTTP error saat verifikasi token: {e}")
        return []
    except (requests.ConnectionError, requests.Timeout) as e:
        print(f"{FAIL} Koneksi gagal saat verifikasi token: {e}")
        return []


def check_project_access(token: str, project_id: str, projects: list[dict]) -> bool:
    """Verifikasi bahwa project ID tersedia di akun token ini."""
    print(f"\n[5] Cek Akses ke Project ID: {project_id or '(belum disetel)'}")
    hr()
    if not projects:
        print(f"{WARN} Daftar project kosong — tidak bisa memverifikasi Project ID.")
        return False

    if not project_id:
        print(f"{PASS} POEDITOR_PROJECT_ID kosong — Anda tetap bisa memilih project lewat menu interaktif.")
        return True

    matched = [p for p in projects if str(p.get("id")) == project_id]
    if not matched:
        available_ids = [str(p.get("id")) for p in projects]
        print(f"{FAIL} Project ID '{project_id}' TIDAK ADA di akun ini.")
        print(f"   ID yang tersedia: {', '.join(available_ids)}")
        print("   → Pastikan POEDITOR_PROJECT_ID di .env menggunakan salah satu ID di atas.")
        return False

    project_name = matched[0].get("name", "Unknown")
    print(f"{PASS} Project '{project_name}' (ID: {project_id}) dapat diakses.")

    try:
        r = requests.post(
            f"{POEDITOR_API_BASE_URL}/languages/list",
            data={"api_token": token, "id": project_id},
            timeout=15,
        )
        r.raise_for_status()
        langs = r.json().get("result", {}).get("languages", [])
        if langs:
            print(f"{PASS} Project memiliki {len(langs)} bahasa:")
            for lang in langs:
                pct = lang.get("percentage", 0)
                print(f"   • [{lang.get('code')}] {lang.get('name')} — {pct:.1f}% diterjemahkan")
        else:
            print(f"{WARN} Project tidak memiliki bahasa terdaftar.")
            print("   → Tambahkan bahasa di Dashboard POEditor terlebih dahulu.")
    except Exception as e:
        print(f"{WARN} Gagal mengambil daftar bahasa: {e}")

    return True


def main() -> None:
    load_dotenv()
    print("=" * 60)
    print("  POEditor API — Diagnosis & Troubleshooting")
    print("=" * 60)

    if not check_internet():
        sys.exit(1)
    if not check_poeditor_reachable():
        sys.exit(1)

    env_ok, token, project_id = check_env_vars()
    if not env_ok:
        print(f"\n{FAIL} Perbaiki file .env terlebih dahulu, lalu jalankan ulang skrip ini.")
        sys.exit(1)

    projects = check_api_token(token)
    if not projects:
        sys.exit(1)

    ok = check_project_access(token, project_id, projects)

    print("\n" + "=" * 60)
    if ok:
        print(f"{PASS} Semua pengecekan berhasil! Anda bisa menjalankan:")
        print("   python main.py")
    else:
        print(f"{FAIL} Ada masalah yang perlu diperbaiki. Ikuti panduan di atas.")
    print("=" * 60)
