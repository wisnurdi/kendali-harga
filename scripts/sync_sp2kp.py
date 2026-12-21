"""
Sinkronisasi harian harga komoditas SP2KP Kemendag RI -> data/harga_harian.json

Cara pasang di repo GitHub:
  Simpan file ini sebagai: scripts/sync_sp2kp.py

Catatan penting:
  Dua endpoint di bawah ini dirujuk dari README.md repo SIGMA (ipds3516/sigma):
    - GET  https://api-sp2kp.kemendag.go.id/master/api/variant
    - POST https://api-sp2kp.kemendag.go.id/report/api/average-price/export-variant-daily-json

  Struktur JSON payload POST di bawah ini adalah CONTOH TEMPLATE.
  Sesuaikan nama field pada build_payload() dengan skema asli API SP2KP
  (bisa dicek di app/Services/Sp2kpService.php pada repo SIGMA atau
  melalui tab Network browser saat membuka situs SP2KP Kemendag).

  Jika GitHub Actions tetap diblokir WAF Kemendag ("Request Rejected"),
  jalankan skrip ini dari komputer lokal ber-IP Indonesia memakai
  Windows Task Scheduler (contoh: file sync_lokal.bat):
    cd /d C:\path\ke\repo\pantau-harga-jateng
    python scripts\sync_sp2kp.py
    git add data\harga_harian.json
    git commit -m "chore(data): update harga harian SP2KP"
    git push
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

URL_VARIANTS = "https://api-sp2kp.kemendag.go.id/master/api/variant"
URL_DAILY_EXPORT = "https://api-sp2kp.kemendag.go.id/report/api/average-price/export-variant-daily-json"
OUTPUT_PATH = Path("data/harga_harian.json")

# ID varian acuan dari het_bulog.json / SIGMA:
# 6 = Beras Medium, 7 = Beras Premium, 8 = Beras SPHP Bulog, 47 = Minyakita
PRIORITY_VARIANT_IDS = [6, 7, 8, 47]

# Kode provinsi Jawa Tengah pada sistem BPS/Kemendag umumnya "33"
DEFAULT_PROVINCE_CODE = "33"

# Ambang batas Early Warning System (mengikuti config/sigma.php)
EWS_WASPADA = 1.0
EWS_SIAGA = 3.0

GET_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://sp2kp.kemendag.go.id",
    "Referer": "https://sp2kp.kemendag.go.id/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
}

POST_HEADERS = {
    **GET_HEADERS,
    "Content-Type": "application/json",
}


def get_ews_status(pct_change: float) -> str:
    if pct_change >= EWS_SIAGA:
        return "siaga"
    if pct_change >= EWS_WASPADA:
        return "waspada"
    return "aman"


def parse_json_safely(resp: requests.Response, label: str):
    content_type = resp.headers.get("Content-Type", "-")
    try:
        return resp.json()
    except ValueError:
        snippet = (resp.text or "").strip()[:500]
        print(
            f"[DIAG] Respons '{label}' bukan JSON valid!\n"
            f"       HTTP Status  : {resp.status_code}\n"
            f"       Content-Type : {content_type}\n"
            f"       Isi (500 chr): {snippet or '<kosong>'}",
            file=sys.stderr,
        )
        raise


def fetch_variants(session: requests.Session) -> list:
    """Mengambil master daftar varian komoditas dari SP2KP."""
    resp = session.get(URL_VARIANTS, headers=GET_HEADERS, timeout=30)
    resp.raise_for_status()
    data = parse_json_safely(resp, "master/api/variant")
    # Antisipasi bungkus {"data": [...]} atau langsung list [...]
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        return data["data"]
    if isinstance(data, list):
        return data
    return []


def build_payload(start_date: str, end_date: str, variant_ids: list[int]) -> dict:
    """
    TEMPLATE payload POST untuk export-variant-daily-json.
    PENTING: Nama kunci di bawah ini perlu diverifikasi terhadap
    payload aktual yang diterima server api-sp2kp.kemendag.go.id.
    """
    return {
        "start_date": start_date,
        "end_date": end_date,
        "kode_provinsi": DEFAULT_PROVINCE_CODE,
        "variant_ids": variant_ids,
    }


def fetch_daily_prices(
    session: requests.Session,
    start_date: str,
    end_date: str,
    variant_ids: list[int],
) -> dict:
    payload = build_payload(start_date, end_date, variant_ids)
    resp = session.post(URL_DAILY_EXPORT, headers=POST_HEADERS, json=payload, timeout=45)
    if resp.status_code >= 400:
        print(
            f"[ERROR] HTTP {resp.status_code} dari endpoint export-variant-daily-json.\n"
            f"Respons server (potongan 500 karakter):\n{resp.text[:500]}\n"
            "Petunjuk: Periksa & sesuaikan nama field di fungsi build_payload().",
            file=sys.stderr,
        )
        resp.raise_for_status()
    return parse_json_safely(resp, "export-variant-daily-json")


def main() -> int:
    parser = argparse.ArgumentParser(description="Sinkronisasi harian harga SP2KP Kemendag")
    parser.add_argument("--days", type=int, default=7, help="Jumlah hari terakhir yang ditarik (default: 7)")
    parser.add_argument("--dry-run", action="store_true", help="Tampilkan ringkasan tanpa menulis file")
    args = parser.parse_args()

    # Gunakan zona waktu WIB (UTC+7)
    wib = timezone(timedelta(hours=7))
    today = datetime.now(wib).date()
    start_date = (today - timedelta(days=max(1, args.days - 1))).isoformat()
    end_date = today.isoformat()

    print(f"Memulai sinkronisasi SP2KP ({start_date} s.d. {end_date})...")

    session = requests.Session()
    try:
        variants = fetch_variants(session)
        print(f"Master varian diterima: {len(variants)} item.")
    except Exception as exc:
        print(f"[ERROR] Gagal mengambil master varian: {exc}", file=sys.stderr)
        return 1

    try:
        raw_prices = fetch_daily_prices(session, start_date, end_date, PRIORITY_VARIANT_IDS)
    except Exception as exc:
        print(f"[ERROR] Gagal mengambil harga harian: {exc}", file=sys.stderr)
        return 1

    result = {
        "meta": {
            "sumber": "SP2KP Kemendag RI",
            "kode_provinsi": DEFAULT_PROVINCE_CODE,
            "rentang_tanggal": [start_date, end_date],
            "updated_at": datetime.now(wib).isoformat(timespec="seconds"),
            "ambang_ews": {"waspada": EWS_WASPADA, "siaga": EWS_SIAGA},
        },
        "priority_variant_ids": PRIORITY_VARIANT_IDS,
        "master_variant_count": len(variants),
        "raw_response": raw_prices,
    }

    if args.dry_run:
        print("[DRY RUN] Data berhasil diambil. Ringkasan meta:")
        print(json.dumps(result["meta"], ensure_ascii=False, indent=2))
        return 0

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Berhasil menyimpan data ke {OUTPUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
