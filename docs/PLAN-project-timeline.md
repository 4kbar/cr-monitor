# Rencana: Menu Project Timeline — V1

Status: **V1 diimplementasikan** (rev. 3). Lihat bagian 11 untuk keputusan review prototipe dan perbedaan dari rencana.

Prototipe UI: [`prototype-project-timeline.html`](prototype-project-timeline.html)
(buka langsung di browser; data contoh disimpan di localStorage browser, tanpa backend).

## 1. Tujuan

Menambah menu baru **Project Timeline** untuk merencanakan dan memantau
project/task **di luar daftar CR iTop** (mis. inisiatif internal, improvement,
persiapan audit, migrasi, dokumentasi). Data dibuat dan dikelola langsung di
aplikasi, tidak berasal dari Sync iTop atau upload Excel, dan tidak tampil di
halaman Change & Problem Management.

Tampilan mengikuti model **WBS Gantt** seperti `data/gantt chart template.png`:
baris ringkasan per group, aktivitas di bawahnya, garis "hari ini", persentase
selesai, panah dependency, dan baseline.

## 2. Keputusan yang sudah dikonfirmasi (review rev. 1)

| # | Keputusan |
|---|---|
| 1 | Plan date diinput manual dan **boleh diubah kapan saja di tengah jalan** (lewat input tanggal di grid, dialog, atau drag bar di timeline). Setiap perubahan tercatat di riwayat perubahan rencana. |
| 2 | **PIC boleh diketik bebas** (dropdown saran dari agent subordinate + nama yang pernah dipakai). |
| 3 | **Dependency dan baseline masuk V1.** |
| 4 | Task project **ikut dicek bentrok jadwal di Workload Agent** (V1). |
| 5 | Prototipe HTML dibuat dulu sebelum implementasi. |

## 3. Kenapa model ini

| Pilihan | Cocok? | Alasan |
|---|---|---|
| **WBS Gantt (MS Project-style)** | **Ya** | Sesuai template, menunjukkan urutan & tenggat, mudah dibaca atasan. |
| Kanban | Tidak | Tidak menunjukkan tanggal/tenggat, padahal fokus aplikasi ini overdue & bentrok jadwal. |
| Timeline per agent | Sudah ada (Workload Agent) | Menu baru melihat dari sisi *project*; task-nya disuntikkan ke Workload Agent. |

## 4. Ruang lingkup V1

- CRUD **Project**: kode, nama, deskripsi, owner, team, kategori, status.
- CRUD **Task** dengan WBS 2 level: *Group* → *Task*, plus *Milestone* ◆ (durasi 0).
- **Plan date** mulai/selesai, PIC (teks bebas), % progress, catatan.
  - Edit inline di grid (tanggal & %), lewat dialog, atau **drag** bar (geser = pindah jadwal,
    tarik ujung kanan = ubah durasi). Milestone bisa digeser dan ditandai tercapai.
- **Dependency** FS / SS / FF / SF dengan lag (hari kerja, boleh negatif).
  - Penjadwalan otomatis *maju saja*: bila predecessor mundur, successor ikut terdorong
    dengan durasi hari kerja tetap. Task tidak bisa digeser lebih awal dari batas dependency
    (UI memberi tahu "Dibatasi dependency").
  - Validasi siklus: dependency yang membuat lingkaran ditolak.
- **Baseline** per project: tombol *Set baseline* menyalin plan saat ini; *Perbarui baseline*
  menimpanya (dengan konfirmasi). Gantt menampilkan bar baseline abu-abu di bawah bar plan,
  kolom **Δ BL** = selisih tanggal selesai vs baseline dalam hari kerja (+ = mundur).
- **Riwayat perubahan rencana**: setiap perubahan tanggal (manual atau otomatis karena dependency)
  dicatat: waktu, task, dari → menjadi, alasan (opsional, bisa diisi kemudian).
- **Cek bentrok PIC**: task project yang belum selesai digabung dengan WO CR dan tiket
  Incident/Request aktif per agent; overlap tanggal = bentrok.
  - Di halaman project: penanda ⚠ di grid, outline oranye di bar, panel "Cek bentrok dengan Workload Agent".
  - Di halaman **Workload Agent** yang sudah ada: task project tampil sebagai bar warna baru (label PRJ)
    dan ikut dihitung di `clash_count`; klik bar membuka task di Project Timeline.
- Gantt: garis hari ini, akhir pekan diarsir, bar group otomatis, merah bila lewat tanggal selesai,
  zoom Hari / Minggu / Bulan, lipat group, opsi grid ringkas.
- Durasi & selisih dihitung dalam **hari kerja (Sen–Jum)**, sama dengan `overdue_days` yang sudah ada.

### Tahap berikutnya (bukan V1)
- Drag-and-drop urutan baris (V1: tombol ↑/↓ di dialog).
- Ekspor Excel/PDF, template project yang bisa dipakai ulang.
- Daftar hari libur nasional di perhitungan hari kerja.
- Log progress per task seperti `wo_logs` (V1: nilai terakhir + catatan).

### Tidak termasuk
- Sinkronisasi ke iTop (data murni lokal).
- Permission per project (aplikasi masih single login, lihat `app/auth.py`).
- Critical path otomatis / resource leveling.

## 5. Model data

Tabel baru di `app/models.py`, dibuat otomatis oleh `init_db()` → `Base.metadata.create_all`
(tidak menyentuh tabel lama).

### `projects`
| Kolom | Tipe | Keterangan |
|---|---|---|
| id | int PK | |
| code | str(30), unik | default otomatis `PRJ-<tahun>-<nnn>`, bisa diubah |
| name | str(200) | wajib |
| description | text, null | |
| owner | str(200), null | teks bebas |
| team | str(100), null | |
| category | str(50) | Improvement / Internal / Infrastruktur / Dokumentasi / Audit / Lainnya |
| status | str(15) | `planned` \| `active` \| `on_hold` \| `done` \| `cancelled` |
| baseline_at | datetime, null | kapan baseline terakhir diset |
| created_at, updated_at | datetime | |

Tanggal mulai/selesai & % project **tidak disimpan**, dihitung dari task.

### `project_tasks`
| Kolom | Tipe | Keterangan |
|---|---|---|
| id | int PK | |
| project_id | int, index | |
| parent_id | int, null | null = level atas; terisi = anak dari group |
| kind | str(10) | `group` \| `task` \| `milestone` |
| name | str(200) | wajib |
| assignee | str(200), null | PIC, teks bebas |
| start_date, end_date | date, null | wajib untuk task/milestone; milestone: end = start |
| baseline_start, baseline_end | date, null | diisi saat Set baseline |
| progress | float 0–100 | milestone: 0 atau 100; group: dihitung, tidak disimpan |
| notes | text, null | |
| sort_order | int | urutan dalam parent → penomoran WBS |
| created_at, updated_at | datetime | |

### `task_dependencies`
| Kolom | Tipe | Keterangan |
|---|---|---|
| id | int PK | |
| pred_id | int, index | task pendahulu |
| succ_id | int, index | task yang menunggu |
| type | str(2) | `FS` \| `SS` \| `FF` \| `SF` |
| lag_days | int | hari kerja, boleh negatif |

Unik per (pred_id, succ_id). Hanya antar task/milestone dalam project yang sama; group tidak bisa jadi dependency.

### `task_replans`
| Kolom | Tipe | Keterangan |
|---|---|---|
| id | int PK | |
| task_id | int, index | |
| changed_at | datetime | |
| old_start, old_end, new_start, new_end | date | |
| reason | text, null | diisi user; otomatis "Mengikuti dependency" bila tergeser oleh predecessor |
| auto | bool | true bila hasil penjadwalan otomatis |

### Aturan turunan
- **Nomor WBS** (`1`, `1.1` …) dihitung dari `sort_order`.
- **Group**: start = min anak, end = max anak, progress = rata-rata progress task anak
  **dibobot durasi hari kerja** (milestone tidak ikut bobot).
- **Overdue**: task/milestone belum 100% dengan `end_date < hari ini`.
- **Batas dependency** (semua dalam hari kerja):
  - FS: successor mulai ≥ hari kerja setelah predecessor selesai + lag (dari milestone: ≥ tanggal milestone + lag)
  - SS: successor mulai ≥ predecessor mulai + lag
  - FF: successor selesai ≥ predecessor selesai + lag
  - SF: successor selesai ≥ predecessor mulai + lag
- **Bentrok**: dua item milik PIC yang sama (nama dinormalisasi: trim + huruf kecil) yang rentang tanggalnya beririsan.
  Item = task project belum selesai dari project berstatus selain done/cancelled + WO open + tiket aktif.
- Validasi: `end_date >= start_date`; maksimal 2 level; hapus group = hapus anak + dependency-nya (dengan konfirmasi).

## 6. API

Router baru `app/routers/projects.py`, didaftarkan di `app/main.py` dengan
`Depends(auth.require_login)`. Logika di `app/services/projects.py` (CRUD, rollup)
dan `app/services/scheduling.py` (hari kerja, dependency, siklus). Skema di `app/schemas.py`.

| Method | Path | Fungsi |
|---|---|---|
| GET | `/api/projects` | daftar project + ringkasan (rentang, %, jumlah task, terlambat, bentrok) |
| POST | `/api/projects` | buat project |
| GET | `/api/projects/{id}` | detail + task (nomor WBS, rollup, variance, flag bentrok), dependency, riwayat |
| PATCH | `/api/projects/{id}` | ubah project |
| DELETE | `/api/projects/{id}` | hapus project beserta task, dependency, riwayat |
| POST | `/api/projects/{id}/baseline` | set/perbarui baseline |
| POST | `/api/projects/{id}/tasks` | tambah task/group/milestone (+ predecessor) |
| PATCH | `/api/project-tasks/{task_id}` | ubah task: tanggal, %, PIC, parent, predecessor, `reason` |
| DELETE | `/api/project-tasks/{task_id}` | hapus task (group: beserta anak) |
| POST | `/api/project-tasks/{task_id}/move` | naik/turun urutan |
| PATCH | `/api/task-replans/{id}` | isi/ubah alasan perubahan |

Setiap perubahan tanggal menjalankan penjadwalan ulang di server dalam satu transaksi dan
mengembalikan daftar task yang ikut bergeser, sehingga UI bisa menampilkan notifikasi.
Error mengikuti pola yang ada: 404 bila id tidak ada; 422 untuk tanggal tidak valid atau dependency siklus.

**Workload Agent**: `cr_service.agent_workloads()` ditambah sumber item ketiga (task project),
dengan field `kind: "project"`, `project_id`, `task_id`. Perhitungan bentrok yang sudah ada dipakai
ulang. Filter allowlist agent subordinate tetap berlaku untuk halaman Workload Agent; PIC di luar daftar
(mis. vendor) hanya dicek bentrok di halaman project.

## 7. UI

Lihat prototipe. Ringkasnya:
- Sidebar: **Project Timeline** (`#/projects`, detail `#/projects/{id}`).
- **Daftar project**: KPI (berjalan, direncanakan, task terlambat, task bentrok), cari, filter status, tabel project.
- **Detail project**: header (owner, rentang plan, %, baseline, selisih finish vs baseline),
  toolbar (+Group, +Task, +Milestone, zoom, toggle baseline/dependency/grid ringkas), Gantt,
  panel *Cek bentrok dengan Workload Agent*, panel *Riwayat perubahan rencana*.
- **Workload Agent**: bar task project warna hijau toska berlabel PRJ.
- Render Gantt dibuat sendiri (HTML/CSS + SVG untuk panah), tanpa library baru;
  memakai variabel warna yang ada sehingga dark mode ikut jalan.

## 8. Langkah implementasi (V1)

Setiap langkah bisa diuji dan di-commit terpisah.

1. **Scheduling + test**: `app/services/scheduling.py` (hari kerja, batas dependency, dorong maju,
   deteksi siklus) — murni fungsi, test unit dulu (`tests/test_scheduling.py`).
2. **Model + service + test**: 4 tabel baru, CRUD, WBS, rollup, baseline, variance, riwayat (`tests/test_projects.py`).
3. **API + test**: router + registrasi dengan auth; test CRUD, 404/422, siklus, hapus group, wajib login.
4. **Integrasi Workload Agent + test**: task project masuk `agent_workloads()` dan bentrok; test di `tests/test_core.py`.
5. **UI daftar project** (port dari prototipe ke Alpine.js di `static/index.html`).
6. **UI detail project**: Gantt, edit inline, drag, dialog, baseline, riwayat, panel bentrok.
7. **UI Workload Agent**: bar PRJ + klik ke task.
8. **Dokumentasi**: bagian Project Timeline di `README.md`.

Kriteria selesai V1: semua test (lama + baru) lulus dengan `.venv\Scripts\python.exe -m pytest`, dan alur
buat project → group/task/milestone + dependency → set baseline → geser task (successor ikut, riwayat tercatat,
Δ BL berubah) → bentrok tampil di project dan di Workload Agent sudah dicoba di browser.

## 9. Risiko & catatan

- `index.html` sudah ±1700 baris; fitur ini menambah cukup banyak (Gantt + drag). Usulan: taruh JS fitur ini di
  file terpisah `static/projects.js` yang di-load oleh `index.html`, supaya tidak bercampur dengan fitur lain.
- Data project hanya ada di `data/cr_monitor.db` — ikut backup file DB yang sama.
- Hari libur nasional belum dihitung (hanya Sabtu/Minggu).
- Nama PIC bebas: bentrok dicocokkan dari nama yang sama persis (abaikan huruf besar/kecil & spasi).
  Typo nama membuat bentrok tidak terdeteksi; dropdown saran membantu mengurangi ini.

## 10. Pertanyaan review prototipe (sudah dijawab, lihat bagian 11)

1. **Kategori project** (`Improvement / Internal / Infrastruktur / Dokumentasi / Audit / Lainnya`) — sudah sesuai?
2. **Alasan perubahan jadwal**: cukup opsional seperti di prototipe, atau **wajib** diisi setelah baseline diset?
3. **Penjadwalan otomatis**: successor hanya didorong maju (seperti prototipe). Perlu juga opsi "tarik maju" bila predecessor selesai lebih cepat?
4. **Workload Agent**: tampilkan semua task project, atau hanya project berstatus *Berjalan*?

## 11. Keputusan review prototipe & catatan implementasi V1

| # | Keputusan |
|---|---|
| 1 | Kategori tetap: Improvement / Internal / Infrastruktur / Dokumentasi / Audit / Lainnya. |
| 2 | Setelah baseline diset, **alasan perubahan jadwal wajib diisi** untuk perubahan manual (server menolak dengan 422 bila kosong). Pergeseran otomatis karena dependency dicatat dengan alasan "Otomatis: mengikuti dependency". |
| 3 | Penjadwalan **ASAP dua arah**: task yang punya predecessor ikut maju bila predecessor selesai lebih cepat, dan ikut mundur bila terlambat. |
| 4 | Workload Agent menampilkan task belum selesai dari **semua project** (semua status). |

Catatan implementasi:
- Karena penjadwalan ASAP, task yang punya predecessor yang digeser manual (input tanggal atau drag) disimpan sebagai **perubahan lag** dependency-nya (mis. `2.2FS+3`). Task tidak bisa ditarik lebih awal dari batas dependency; UI memberi tahu bila tanggal dibatasi.
- Saat task baru dibuat dengan predecessor, tanggal mulainya langsung disesuaikan ke batas paling awal.
- Pencocokan nama PIC untuk bentrok mengabaikan huruf besar/kecil, spasi ganda, dan prefix `EXT ` (nama WO di iTop memakai prefix ini).
- Di layar < 1700px grid tampil ringkas secara default (WBS, nama, mulai, selesai, %); kolom PIC, durasi, predecessor, Δ BL bisa ditampilkan lewat toggle "Grid ringkas".
- Belum termasuk (sesuai rencana): drag-and-drop urutan baris, ekspor, template project, hari libur nasional.
