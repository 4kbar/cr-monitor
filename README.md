# Change Request Management

Dashboard monitoring work order per CR (FSD → TSD → RDD → Development → SIT → UAT → Deployment; PIR = siap ditutup).

## Menjalankan
```
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Buka http://localhost:8000 (dari HP: http://<IP-laptop>:8000 di jaringan yang sama). Lalu klik **Upload Work Order** dan pilih file .xlsx.

## Aturan penting
- Phase ditentukan dari nama WO (`app/services/phases.py`). QA berjalan paralel dengan Development (ditandai ∥); QC setelah Development sebelum SIT/UAT. User Guide dll masuk "Lainnya" dan tidak menentukan phase aktif.
- Phase aktif = phase pertama di cycle yang masih punya WO open. Semua WO closed → PIR.
- Merge saat upload ulang (kunci: ticket + nama WO): tanggal/agent/deskripsi ikut Excel; notes & % progress dari aplikasi tidak ditimpa; WO yang sudah closed di aplikasi tidak dibuka lagi.
- Merah = WO open dengan End date lewat dari hari ini.

## Integrasi iTop 3.2.x (REST API)
1. Salin `.env.example` menjadi `.env`, isi `ITOP_URL`, `ITOP_USER`, `ITOP_PASSWORD` (atau `ITOP_TOKEN`).
2. Jalankan diagnosa: `.venv\Scripts\python.exe scripts\itop_check.py` — tes login dan cetak satu object contoh dengan semua field aslinya.
3. Samakan `ITOP_CLASS` dan `ITOP_FIELD_MAP` dengan nama field yang tampil di langkah 2.
4. Restart aplikasi; tombol **Sync dari iTop** muncul di header. Hasil sync memakai aturan merge yang sama dengan upload Excel.

Auth aplikasi: pasang dependency di `include_router` pada `app/main.py`.

## Test
`.venv\Scripts\python.exe -m pytest`
