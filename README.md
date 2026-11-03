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

## iTop 3.2.3
`app/services/sources.py` → `ItopSource` (placeholder). Cukup isi `fetch()` agar mengembalikan `WorkOrderRecord`; importer dan UI tidak berubah. Auth: pasang dependency di `include_router` pada `app/main.py`.

## Test
`.venv\Scripts\python.exe -m pytest`
