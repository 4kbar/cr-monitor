# Spesifikasi: Ekspor Excel Workload Agent — V1

Status: implementasi selesai, menunggu tinjauan pengguna.

## Tujuan

Tambahkan panel ekspor pada halaman Workload Agent agar operator dapat
mengunduh daftar Incident, Request, dan Work Order untuk rentang tanggal yang
dipilih. File Excel memiliki satu sheet untuk tiap jenis data. Baris hanya
boleh berisi agent yang tercatat pada workbook
`data/Subordinate MDS Support Team.xlsm`.

## Asumsi dan Keputusan yang Dikonfirmasi

1. Rentang tanggal bersifat inklusif dan diterapkan pada kolom
   `Start date` setiap jenis record: field `start_date` iTop untuk Incident dan
   Request, serta `WorkOrder.start_date` untuk Work Order.
2. Baris tanpa `start_date` tidak masuk ke ekspor yang difilter.
3. Ekspor membaca semua status Incident/Request langsung dari iTop dengan
   filter tanggal Start date sesuai pilihan. Query ekspor bersifat read-only.
   Work Order dibaca dari database lokal dan mencakup semua status yang
   tersimpan. Sync rutin tetap membatasi snapshot tiket ke Assigned/Pending;
   halaman Workload Agent tetap menampilkan tiket aktif saja.
4. Agent diambil dari daftar subordinate pada workbook menggunakan helper
   allowlist yang sudah ada. Penyaringan wajib dilakukan di server, bukan hanya
   di UI. Jika workbook tidak tersedia atau tidak dapat dibaca, ekspor gagal
   dengan pesan yang aman; jangan mengekspor seluruh agent sebagai fallback.
5. Sheet tetap dibuat beserta header meskipun tidak ada baris yang cocok.
6. Detail private/public log tiket tidak dimasukkan ke file.

## Teknologi

- FastAPI untuk route unduhan yang sudah dilindungi autentikasi aplikasi.
- `ItopSource` untuk membaca tiket dengan OQL berbatas tanggal; SQLAlchemy
  untuk membaca Work Order dari database lokal.
- openpyxl, yang sudah digunakan proyek, untuk membuat workbook Excel.
- Alpine.js dan HTML statis pada `static/index.html` untuk panel tanggal dan
  aksi unduh.
- Pytest dan SQLite sementara untuk pengujian service ekspor.

## Perintah

- Tes ekspor terfokus: `.venv\\Scripts\\python.exe -m pytest tests\\test_export.py`
- Seluruh tes: `.venv\\Scripts\\python.exe -m pytest`
- Jalankan aplikasi lokal: `.venv\\Scripts\\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000`

## Gaya Kode

- Ikuti pola route FastAPI, autentikasi router, dan respons unduhan yang sudah
  digunakan aplikasi.
- Gunakan helper ekspor dan allowlist subordinate yang sudah ada; jangan
  membuat mekanisme daftar agent kedua.
- Pertahankan gaya HTML/alpine.js pada halaman saat ini dan ubah hanya bagian
  Workload Agent yang diperlukan.
- Jangan menambah dependency atau menyentuh diff lokal lain.
- Proyek belum memiliki Alembic. Kolom snapshot baru bersifat nullable dan
  ditambahkan dengan mekanisme aditif `_add_missing_columns()` yang sudah
  dipakai saat startup; jangan menjalankan aplikasi terhadap database produksi
  tanpa meninjau terlebih dahulu efek perubahan skema tersebut.

## Antarmuka Pengguna

Tambahkan panel “Ekspor daftar workload” pada halaman **Workload Agent** yang
memuat:

- Input tanggal mulai dan tanggal akhir yang wajib diisi.
- Tombol unduh yang aktif hanya jika kedua tanggal valid dan tanggal mulai
  tidak melewati tanggal akhir.
- Pesan error yang aman jika ekspor gagal.

## Antarmuka API

Tambahkan endpoint terautentikasi:

```http
GET /api/agent-workloads/export.xlsx?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
```

Respons sukses berupa file
`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` dengan
nama file yang mencantumkan kedua tanggal filter. Tanggal tidak valid atau
rentang terbalik ditolak dengan respons validasi yang jelas. Endpoint hanya
menjalankan query baca ke iTop dan database lokal tanpa mengubah data.

## Struktur Workbook

Workbook berisi tepat tiga sheet dengan nama:

1. `Incident` dan `Request`: Ref, Title, Organization->Name,
   Caller->Full name, Agent->Full name, Status, Start date, Assignment date,
   End date, Resolution date, Priority, Solution, dan SLA ttr passed.
2. `Work Order`: Team, Agent->Full name, Ticket->Ref, Name, Phase,
   Description, Status, Start date, End date, Notes, Progress (%), dan
   Updated at.

Kolom Incident/Request di atas adalah kebutuhan output. Sinkronisasi snapshot
mengambil field Caller, End date, Resolution date, Solution, dan SLA TTR untuk
kedua jenis tiket, kemudian menyimpannya pada kolom nullable `TicketSnapshot`.
Pada startup, mekanisme aditif skema yang telah ada menambahkan kolom tersebut
ke database lama.

Kolom Work Order yang diusulkan tersedia dari `WorkOrder` atau helper workbook:
Team berasal dari daftar subordinate, Agent dari `WorkOrder.agent`, Ticket Ref
dari `WorkOrder.ticket`, Name/Phase/Description/Status/Start date/End date/
Notes/Progress dari model, dan Updated at dari `WorkOrder.updated_at`. Kolom
`Plan Before` yang ada di ekspor lama bukan data sistem (placeholder manual),
jadi tidak dimasukkan. `id`, `source_key`, dan `itop_log` adalah field teknis/
log dan tidak disertakan dalam ekspor bisnis.

Setiap sheet memiliki header, autofilter, freeze header row, lebar kolom yang
layak dibaca, dan format tanggal yang sesuai. Tidak ada dependency atau tabel
baru. Empat kolom nullable ditambahkan ke tabel snapshot melalui mekanisme
aditif startup yang saat ini digunakan proyek.

## Struktur Proyek

- `app/services/exporter.py`: pembuatan workbook dan helper allowlist agent
  yang sudah ada.
- `app/routers/api.py`: endpoint unduhan baru.
- `static/index.html`: panel filter tanggal dan aksi download pada halaman
  Workload Agent.
- `tests/test_export.py`: tes isi sheet, filter tanggal, dan allowlist agent.
- `tests/test_agent_workload_export.py`: tes workbook workload, filter,
  allowlist, formula text safety, dan route unduhan.
- `spec/SPEC-agent-workload-excel-export.md`: spesifikasi fitur ini.

## Strategi Pengujian

- Uji tiga sheet, nama sheet, header, serta unduhan workbook yang dapat dibuka.
- Uji rentang tanggal inklusif dan pengecualian record yang tanggal mulainya
  kosong atau di luar rentang.
- Uji bahwa agent di luar workbook subordinate tidak muncul, termasuk jika
  nama tersebut ada di database.
- Uji workbook tanpa baris cocok tetap memiliki tiga sheet dan header.
- Uji tanggal hilang/tidak valid dan rentang terbalik pada route.
- Jalankan tes terfokus ekspor dan seluruh suite dengan virtual environment
  proyek. Jangan hubungkan pengujian ke iTop atau database operasional.

## Batasan

- Selalu: baca data saja; hanya ekspor agent yang ada di workbook subordinate;
  filter tanggal mulai inklusif; ekspor semua status tiket dan Work Order yang
  tersedia dari sumbernya; jangan sertakan log tiket.
- Tanyakan terlebih dahulu: perubahan aturan tanggal, perubahan skema, atau
  penambahan dependency.
- Jangan pernah: mengubah data iTop atau database, menampilkan kredensial, atau
  memasukkan agent di luar allowlist.

## Kriteria Keberhasilan

- Halaman Workload Agent menyediakan filter tanggal mulai/akhir dan tombol
  download Excel.
- Workbook berisi sheet `Incident`, `Request`, dan `Work Order`.
- Hanya record dengan tanggal mulai dalam rentang inklusif dan agent di
  workbook subordinate yang diekspor.
- Ekspor memuat semua status Incident/Request dalam tanggal pilihan dan semua
  status Work Order yang tersimpan; halaman workload tetap menampilkan tiket
  aktif saja.
- Workbook kosong tetap valid dan memiliki header pada ketiga sheet.
- Tanggal atau rentang tidak valid menghasilkan pesan error aman.
- Endpoint tidak melakukan perubahan database maupun iTop.
- Perubahan pada UI mempertahankan diff lokal yang telah ada di
  `static/index.html`.

## Di Luar Cakupan

- Pemilihan agent manual: ekspor selalu memakai allowlist subordinate.
- Mengubah/mengimpor workbook subordinate atau mengelola daftar agent dari UI.
- Mengubah struktur tabel database atau menambah migration.

## Pertanyaan Terbuka

- Tidak ada. Aturan tanggal dan cakupan data V1 telah dikonfirmasi pengguna.
