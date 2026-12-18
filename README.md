# Performance Dashboard

Dashboard monitoring work order per CR (FSD → TSD → RDD → Development → SIT → UAT → Deployment; PIR = siap ditutup).

## Menjalankan
```
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Buka http://localhost:8000 (dari HP: http://<IP-laptop>:8000 di jaringan yang sama). Lalu klik **Upload Work Order** dan pilih file .xlsx.

## Aturan penting
- Phase ditentukan dari nama WO (`app/services/phases.py`) dan ditampilkan dalam urutan FSD → TSD → RDD → Development/QA Preparation → QA Execution → QC → SIT → UAT → Deployment. Development dan QA Preparation ditampilkan dalam satu kolom; QA Preparation dapat berjalan bersama Development, sedangkan QA Execution dan QC mengikuti urutan fase. Variasi nama re-development, development ke-2, dan fixing dikelompokkan ke Development; User Guide dll masuk "Lainnya" dan tidak menentukan phase aktif.
- Phase aktif = phase pertama di cycle yang masih punya WO open. Semua WO closed → PIR.
- Merge saat upload ulang (kunci: ticket + nama WO): tanggal/agent/deskripsi ikut Excel; notes & % progress dari aplikasi tidak ditimpa; WO yang sudah closed di aplikasi tidak dibuka lagi.
- Merah = WO open dengan End date lewat dari hari ini.

## Integrasi iTop 3.2.x (REST API)
1. Salin `.env.example` menjadi `.env`, isi `ITOP_URL`, `ITOP_USER`, `ITOP_PASSWORD` (atau `ITOP_TOKEN`).
2. Jalankan diagnosa: `.venv\Scripts\python.exe scripts\itop_check.py` — tes login dan cetak satu object contoh dengan semua field aslinya.
3. Samakan `ITOP_CLASS` dan `ITOP_FIELD_MAP` dengan nama field yang tampil di langkah 2.
4. Restart aplikasi; tombol **Sync dari iTop** muncul di header. Hasil sync memakai aturan merge yang sama dengan upload Excel.

Problem Open/Resolved/Closed juga disimpan sebagai snapshot saat tombol sync dipakai. Tabel Incident dan Request di halaman Incident & Request Monitoring menampilkan kolom **Problem** (ref Problem induk dari `parent_problem_id` iTop, "—" bila tidak ada); klik ref untuk membuka popup info Problem (General Information, Dates, Contacts, Relations, More Information, dan 2 log terakhir). Info ini disimpan saat Sync iTop di snapshot terpisah (`linked_problem_snapshots`) sehingga Problem milik agent di luar tim atau yang belum punya agent tetap tampil. Detail Problem dibaca dari snapshot tersebut. Popup detail tiket Incident/Request memakai layout iTop (General Information, More Information, Qualification, Contacts, Dates, Relations, Resolution, SLA report, Private/Public log); field tambahannya (origin, impact, urgency, team iTop, service, last update, parent, SLA TTO, request type/approver) disimpan di kolom `extra` snapshot tiket. Bila iTop menolak salah satu field tambahan, sync tiket tetap jalan dengan field inti dan UI menampilkan peringatan. Export Excel memakai template `data/templates/problem_list_template.xlsx`; kolom Product mengikuti mapping Team pada workbook subordinate.

Auth aplikasi: pasang dependency di `include_router` pada `app/main.py`.

## Project Timeline (project di luar CR)
Menu **Project Timeline** (`#/projects`) untuk merencanakan project/task yang tidak ada di daftar CR iTop. Data dikelola langsung di aplikasi (tabel `projects`, `project_tasks`, `task_dependencies`, `task_replans`) dan tidak ikut Sync iTop.
- WBS 2 level: Group → Task, plus Milestone. Tanggal & % group/project dihitung dari task (progress dibobot durasi hari kerja Sen–Jum).
- Plan date bisa diubah kapan saja lewat grid, dialog, atau drag bar di Gantt. Semua perubahan tercatat di *Riwayat perubahan rencana*.
- Dependency FS/SS/FF/SF + lag (hari kerja). Task yang punya predecessor dijadwalkan ASAP: ikut maju bila predecessor lebih cepat, ikut mundur bila terlambat. Menggeser task tersebut secara manual disimpan sebagai perubahan lag. Dependency yang membentuk siklus ditolak.
- **Baseline**: setelah diset, setiap perubahan plan date wajib diberi alasan; kolom Δ BL = selisih tanggal selesai vs baseline (hari kerja).
- PIC diketik bebas. Bentrok dicek terhadap WO open, tiket Incident/Request aktif, dan task project lain milik nama yang sama (tanpa beda huruf besar/kecil dan prefix `EXT `). Task project yang belum selesai, dari semua project, tampil di **Workload Agent** sebagai bar PRJ.
- Logika penjadwalan: `app/services/scheduling.py`; CRUD & rollup: `app/services/projects.py`; UI: `static/projects.js` + `static/projects.css`. Rencana & prototipe: `docs/`.

## Test
`.venv\Scripts\python.exe -m pytest`
