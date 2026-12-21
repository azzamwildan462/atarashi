# Atarashi: pemantau riset baru, self-hosted

Status: arsitektur disetujui dengan Docker (21 Desember 2026). Fase 1-5 sudah dibuat; uji di PC tujuan dan uji jalan 7 hari belum dilakukan.

Tanda **[usul]** berarti keputusan Claude yang belum dikonfirmasi pemilik proyek.

## 1. Tujuan

Memantau riset baru di seluruh dunia berdasarkan kategori buatan sendiri, berjalan terus di PC kecil (2 core, RAM 1 GB), dan bisa dibuka lewat web. Nantinya mungkin ada aplikasi Android.

Contoh kategori:

- **A, Motion Planning:** semua paper tentang motion planning, motion optimization, robot planning, dan sejenisnya.
- **B, ETH Zurich:** paper dari ETH Zurich, bisa dipersempit dengan kata kunci.

### Harus ada
- Kategori tak terbatas jumlahnya, seluruhnya diatur dari web.
- Filter kata kunci, penulis, institusi, dan bidang arXiv.
- Pencocokan makna memakai model embedding kecil.
- Halaman paper terbaru per kategori.
- API yang nanti bisa dipakai aplikasi Android.
- Notifikasi Telegram **[usul]**.

- Banyak akun, diputuskan 21 Desember 2026: satu superadmin, akun lain dibuat olehnya, kategori terpisah per akun, dan satu akun bisa masuk di banyak perangkat.

### Tidak termasuk
- LLM, ringkasan AI, dan API AI berbayar.
- Pendaftaran akun terbuka dan berbagi kategori antar-akun.
- Mengunduh atau menyimpan PDF; cukup tautannya.
- Aplikasi Android itu sendiri. Rancangan ini hanya menyiapkan API-nya.

### Dianggap gagal kalau
- PC jadi swap atau hang.
- Notifikasi terlalu ramai sampai diabaikan.
- Sebuah sumber rusak diam-diam tanpa ketahuan.

## 2. Hasil pengecekan (21 Desember 2026)

| Temuan | Dampak |
|---|---|
| API arXiv berfungsi. Pada 10 paper contoh, tidak ada satu pun data afiliasi. | arXiv saja tidak bisa menyaring "dari ETH Zurich". |
| OpenAlex mengenali ETH Zurich (`I35440088`) dan bisa menyaring institusi sekaligus kata kunci. | Kategori B memakai OpenAlex. |
| Pada 25 paper arXiv di OpenAlex, 17 punya data institusi dan 8 tidak. | Filter kampus tidak akan lengkap. Daftar penulis dipakai sebagai cadangan. |
| Paper contoh itu masuk OpenAlex 1-4 hari setelah terbit. | Kategori A cepat lewat arXiv. Kategori B telat beberapa hari. |
| OpenAlex tanpa key berbagi jatah $0,10/hari per IP. Key gratis memberi $1/hari. Satu pencarian contoh memakai $0,001. | Key gratis disarankan, tidak wajib: pada Fase 3 terukur $0,0001 per halaman untuk kampus dan penulis. |
| Model MiniLM int8 berukuran 23 MB, BGE-small int8 34 MB. | Ukuran file aman. Pemakaian RAM belum diukur, jadi diuji di Fase 0. |

PC tujuan belum diperiksa. Semua angka RAM di bawah adalah target, bukan hasil ukur.

## 3. Pendekatan

| Pilihan | Untung-rugi | Keputusan |
|---|---|---|
| A. Kata kunci saja | Paling ringan, tapi melewatkan istilah yang berbeda | Menjadi mode cadangan |
| **B. Kata kunci + embedding kecil** | Menangkap makna mirip, lebih berat | **Dipilih pemilik proyek** |
| C. LLM lokal | Tidak realistis di RAM 1 GB | Ditolak |

Untuk web **[usul]**: HTML dari server plus sedikit JavaScript. SPA seperti React menambah proses build dan kerumitan tanpa manfaat berarti di sini. Aplikasi Android tetap terlayani karena API JSON dibuat terpisah dari tampilan.

## 4. Arsitektur

```
 arXiv ----+
           |     WORKER (container sekali jalan, tiap jam)
 OpenAlex -+---> ambil > gabung dobel > embedding > cocokkan > kirim > keluar
                                   |                              |
                                   v                              v
                             SQLite (WAL)                     Telegram
                                   ^
                                   |
                 WEB (container selalu hidup, tanpa memuat model)
                    |-- halaman HTML --> browser laptop/HP
                    `-- /api/v1 (JSON) -> Android nanti
```

Worker dan web dipisah supaya model hanya memakai RAM ketika bekerja. Kalau worker kehabisan memori, web tetap hidup.

### Target RAM

| Proses | Target | Batas container (`mem_limit`) |
|---|---|---|
| Web, selalu hidup | 100 MB | 150 MB |
| Worker, saat bekerja | 300 MB | 400 MB |
| Layanan Docker | sekitar 100 MB, diukur di Fase 0 | tidak dibatasi |

Pengaman tambahan: swap 1 GB, worker dengan prioritas CPU rendah, satu thread inferensi, batch 8 paper, dan hanya satu worker dalam satu waktu.

### Teknologi [usul]
- Python 3.10+, FastAPI, Uvicorn satu proses, Jinja2, HTMX yang disimpan lokal.
- SQLite dengan FTS5 untuk pencarian teks. Tanpa Redis, Postgres, atau vector database.
- ONNX Runtime + `tokenizers`, tanpa PyTorch. Model awal: `all-MiniLM-L6-v2` int8.
- Docker, sesuai keputusan pemilik proyek. Lihat bagian Deployment.

### Deployment (Docker)
- **Satu image, dua service Compose:** `web` dengan `restart: unless-stopped`, dan `worker` yang dijalankan dengan `docker compose run --rm worker` lalu keluar.
- **Jadwal:** systemd timer di host, dengan `Persistent=true` supaya jadwal yang terlewat dikejar. Tidak ada container penjadwal.
- **Permintaan dari web** ("Uji", "Cek sekarang", dan embedding kategori): web menulis pekerjaan ke SQLite dan menyentuh file `data/trigger`. Sebuah systemd path unit di host melihat perubahan itu dan menyalakan worker. Web tidak diberi akses ke Docker socket. UI menampilkan "sedang diproses" sampai hasilnya ada.
- **Data:** folder host `./data` di-mount ke `/data`, berisi database, backup, dan trigger. File rahasia ada di `./secrets`, di-mount hanya-baca.
- **Image:** berbasis `python:3.12-slim`, multi-stage, berjalan sebagai pengguna non-root, dengan model sudah ada di dalamnya.
- **Build di laptop** untuk arsitektur CPU PC tujuan, bukan di PC tujuan. Pengiriman awal memakai `docker save | ssh ... docker load`; registry opsional.
- **Update:** backup database, muat image baru, `docker compose up -d`. Image sebelumnya disimpan untuk rollback.
- **Log container** dibatasi ukurannya supaya disk tidak penuh.

## 5. Kategori

| Isian | Contoh A | Contoh B |
|---|---|---|
| Nama | Motion Planning | ETH Zurich |
| Deskripsi (Inggris) | Planning collision-free robot motion... | kosong |
| Kata kunci + bobot | motion planning 3, trajectory optimization 2 | kosong, atau "robot" |
| Kata dikecualikan | protein motion | kosong |
| Institusi | kosong | ETH Zurich |
| Penulis | kosong | opsional |
| Bidang arXiv | cs.RO | kosong |
| Ambang skor | 50 | tidak dipakai jika tanpa topik |
| Notifikasi | rangkuman harian | web saja |

Model hanya andal untuk bahasa Inggris, jadi deskripsi dan kata kunci ditulis dalam bahasa Inggris. UI mengingatkan hal ini.

### Aturan pencocokan
1. Dalam satu jenis filter berlaku **ATAU**: ETH atau EPFL.
2. Antarjenis berlaku **DAN**: institusi ETH dan topik motion planning.
3. Pengecualian: penulis dan institusi digabung sebagai satu jenis "asal". Penulis yang diikuti tetap lolos walaupun data kampusnya kosong.
4. Kata yang dikecualikan selalu menang.
5. Topik cocok jika skor gabungan kata kunci dan makna mencapai ambang.
6. Kategori tanpa deskripsi dan kata kunci menerima semua paper yang lolos filter lain.
7. Kategori yang seluruh filternya kosong tidak bisa disimpan.
8. Satu paper boleh masuk beberapa kategori.

### Skor
- `k` = jumlah bobot kata kunci yang cocok (judul dihitung 2x), dibagi 6, maksimal 1.
- `s` = seberapa menonjol kemiripan paper dibanding paper lain di bidangnya: `clamp((z - 1) / 2, 0, 1)`, dengan `z` jumlah simpangan baku di atas rata-rata.
- `skor = 100 x (1 - (1-k)(1-s))`

Dengan rumus ini, kata kunci kuat atau makna yang sangat mirip masing-masing bisa meloloskan paper. Rumus `s` diganti pada Fase 2 karena rentang kosinus tetap tidak berlaku antar-topik; datanya ada di plan Fase 2.

Profil kategori adalah rata-rata embedding deskripsi dan kata kuncinya. UI selalu menampilkan alasan lolos, misalnya "kata kunci: motion planning; makna: 0,61".

## 6. Alur worker

1. Ambil lock. Kalau worker lain masih berjalan, keluar.
2. Susun kueri dari semua kategori aktif dan gabungkan yang sama.
3. **arXiv, tiap jam:** ambil paper baru per bidang yang dipantau, bukan hanya yang cocok kata kunci, supaya istilah berbeda tetap bisa ditemukan lewat embedding. Kategori tanpa bidang arXiv memakai kueri kata kunci. Jeda minimal 3 detik antarpermintaan.
4. **OpenAlex, tiap 6 jam:** cari per institusi, penulis, dan kata kunci. Jendela 14 hari ke belakang selalu diulang untuk menangkap data yang telat.
5. Gabungkan paper dobel berdasarkan DOI, lalu ID arXiv tanpa versi, lalu judul ternormalisasi + penulis pertama + selisih tahun maksimal 1.
6. Buat embedding judul + abstrak untuk paper baru saja.
7. Cocokkan ke kategori. Paper lama dicocokkan ulang jika datanya bertambah, misalnya institusinya baru muncul.
8. Kirim notifikasi yang belum terkirim, catat hasilnya, lalu keluar.

Setelah mati lama, worker melanjutkan dari titik sukses terakhir tiap sumber, maksimal 30 hari ke belakang. Titik itu hanya maju jika semua halaman berhasil disimpan.

Kategori baru diisi dengan paper 30 hari terakhir, tanpa mengirim notifikasi untuk paper lama tersebut.

## 7. Web UI

**Beranda**
```
ATARASHI                       [cari paper...]   Pengaturan
------------------------------------------------------------
Semua (18)          | MOTION PLANNING     Baru | Disimpan
Motion Planning (12)| Urut: terbaru v     Tandai semua dibaca
ETH Zurich (6)      |
                    | * Judul paper                    skor 87
+ Kategori          |   Penulis - arXiv - 17 Des
                    |   Potongan abstrak...
Sumber: semua OK    |   Cocok: motion planning, makna 0,61
Cek: 12 menit lalu  |   [Buka] [Simpan] [Relevan] [Tidak]
```

**Editor kategori**
```
Nama        [Motion Planning                     ]
Deskripsi   [Planning collision-free motion...    ]
Kata kunci  [motion planning x3] [robot planning x2] [+]
Kecualikan  [+]
Institusi   [cari kampus...]     Penulis [cari penulis...]
Bidang      [cs.RO] [+]          Ambang  [----o----] 50
Notifikasi  ( ) langsung  (o) harian  ( ) web saja
[Uji pada paper 30 hari]   -> 42 cocok, ~1,4/hari, contoh judul
                                          [Batal] [Simpan]
```

- Pencarian institusi dan penulis memakai ID OpenAlex, supaya nama yang mirip tidak tertukar.
- "Uji" dan "Simpan" yang butuh embedding dikerjakan worker lewat antrean pekerjaan. Web tidak pernah memuat model.
- Hasil uji hanya berdasarkan paper yang sudah tersimpan lokal; UI menyebutkannya.

**Pengaturan:** Telegram, key OpenAlex, jam rangkuman, zona waktu, status sumber, log 50 proses terakhir, dan tombol "Cek sekarang".

Tampilan menyesuaikan layar HP.

## 8. API untuk Android

| Endpoint | Fungsi |
|---|---|
| `GET/POST /api/v1/categories` | daftar dan buat kategori |
| `GET/PATCH/DELETE /api/v1/categories/{id}` | satu kategori |
| `POST /api/v1/categories/preview` | mulai uji filter, mengembalikan ID pekerjaan |
| `GET /api/v1/jobs/{id}` | status dan hasil pekerjaan |
| `GET /api/v1/papers?category=&state=&q=&cursor=` | daftar paper |
| `GET /api/v1/papers/{id}` | detail |
| `PATCH /api/v1/papers/{id}/state` | dibaca atau disimpan |
| `PUT /api/v1/categories/{id}/papers/{paper_id}/feedback` | relevan atau tidak |
| `GET /api/v1/lookup/{institutions,authors}?q=` | cari di OpenAlex |
| `GET /api/v1/status`, `POST /api/v1/runs` | status dan cek sekarang |

Halaman web dan API memakai fungsi internal yang sama. FastAPI menghasilkan skema OpenAPI yang bisa dipakai membuat klien Android.

Urutan menuju Android: web di HP, lalu PWA, lalu aplikasi native jika memang masih perlu. Pengirim notifikasi dibuat sebagai modul, jadi push Android bisa ditambahkan di samping Telegram.

## 9. Akses dan keamanan [usul]

- Diakses lewat jaringan rumah, dan dari luar lewat Tailscale. Tidak ada port yang dibuka di router.
- Login per akun: password di-hash, cookie sesi HttpOnly, perlindungan CSRF, dan pembatasan percobaan login per username.
- **Terpisah per akun:** kategori, alasan cocok, status baca/simpan, perangkat, dan nanti Telegram serta feedback. **Dipakai bersama:** data paper, unduhan, dan embedding.
- Milik akun lain dijawab 404. Kueri sumber memuat kata kunci, jadi hanya tampil untuk pemiliknya. Superadmin mengelola akun, tetapi web tidak menampilkan kategori akun lain kepadanya. Pemilik server tetap bisa membaca file database.
- Maksimal 30 kategori per akun **[usul]**, supaya satu putaran worker selesai tepat waktu.
- Android memakai token yang bisa dicabut.
- Token Telegram dan key OpenAlex disimpan di file dengan izin 600, tidak pernah ditampilkan utuh atau ditulis ke log.
- Judul dan abstrak dari luar selalu di-escape sebelum ditampilkan.

## 10. Data

| Tabel | Isi |
|---|---|
| `papers` | judul, abstrak, tanggal, tautan, DOI, ID arXiv, ID OpenAlex |
| `authors`, `institutions`, `paper_authors` | penulis dan afiliasi per paper |
| `embeddings` | vektor 384 dimensi float16, versi model |
| `categories`, `category_rules` | kategori dan filternya |
| `matches` | paper x kategori, skor, alasan, feedback |
| `notifications` | antrean dan status kirim, unik per paper + kategori + saluran |
| `source_state`, `runs` | titik terakhir per sumber dan riwayat proses |
| `jobs` | antrean permintaan dari web beserta hasilnya |
| `users`, `sessions` | akun beserta perannya, dan satu sesi per perangkat |
| `paper_states` | dibaca/disimpan per akun |
| `settings`, `api_tokens` | pengaturan nonrahasia dan hash token |

Paper yang tidak cocok kategori mana pun dihapus setelah 90 hari. Yang cocok disimpan selamanya. Backup SQLite harian, tujuh salinan terakhir.

## 11. Notifikasi

- **Harian:** satu pesan jam 07.00, maksimal 10 paper dengan skor tertinggi, dikelompokkan per kategori, plus "+N lainnya di web".
- **Langsung:** hanya untuk kategori yang memilihnya, maksimal 5 per hari. Sisanya masuk rangkuman.
- Notifikasi bisa dinyalakan atau dimatikan per kategori, terpisah dari "Aktif dipantau". Kategori senyap tetap mengumpulkan paper. Saat dinyalakan, hanya paper sejak waktu itu (`notify_since`) yang dikabarkan.
- Paper yang cocok di beberapa kategori hanya muncul sekali per pesan.
- Tidak ada paper baru berarti tidak ada pesan.
- Feedback diberikan lewat web, tidak lewat tombol Telegram. Ini mengubah usulan awal dan menghilangkan satu proses pendengar.

## 12. Jika ada yang rusak

| Kejadian | Perilaku |
|---|---|
| Satu sumber gagal | Sumber lain tetap jalan; dicoba lagi pada jadwal berikutnya |
| Sumber gagal lebih dari 24 jam | Peringatan di web dan satu pesan Telegram |
| Kena batas permintaan | Mundur bertahap sesuai `Retry-After` |
| Model gagal dimuat | Pakai kata kunci saja, web menampilkan "mode hemat", embedding disusulkan |
| Telegram gagal | Belum dicatat sebagai terkirim, jadi dicoba lagi pada putaran berikutnya |
| Mati di tengah pengiriman | Pesan bisa terkirim dua kali dalam kasus langka; lebih baik daripada hilang |

## 13. Fase pengerjaan

**Fase 0: uji PC tujuan.** Periksa OS, arsitektur CPU, RAM kosong, dan RAM yang dipakai layanan Docker. Ukur RAM puncak dan kecepatan MiniLM serta BGE-small pada 200 abstrak.
Lolos jika puncak di bawah 300 MB dan 200 abstrak selesai di bawah 5 menit. Jika modelnya tidak muat, mulai dengan mode kata kunci. Jika Docker-nya yang membuat tidak muat, jalankan kode yang sama langsung lewat systemd.

**Fase 1: versi yang sudah berguna.** Database, arXiv, kategori berbasis kata kunci, web beranda + editor, login, image Docker, Compose, dan systemd timer.
Selesai jika kategori A bisa dibuat dari web, terisi sendiri, dan kembali hidup setelah reboot.

**Fase 2: embedding.** Pencocokan makna, uji kategori, dan alasan lolos.
Selesai jika ambang sudah dikalibrasi dengan sekitar 50 paper yang dinilai pemilik proyek, dan paper dengan istilah berbeda ikut tertangkap.

**Fase 3: OpenAlex.** Filter institusi dan penulis, penggabungan dobel, dan pencocokan ulang data telat.
Selesai jika kategori B terisi dan paper yang sama dari dua sumber hanya muncul sekali.

**Fase 4: notifikasi dan ketahanan.** Telegram, rangkuman, peringatan sumber, backup, dan pengejaran setelah mati.
Selesai jika tahan uji internet putus dan berjalan 7 hari dengan RAM di bawah batas.

**Fase 5: penyempurnaan.** Feedback menggeser profil kategori, PWA, dan token API untuk Android.

Sumber lain seperti PubMed atau Semantic Scholar ditambahkan sebagai modul bila ada kategori yang membutuhkannya.

## 14. Pengujian

- Respons arXiv dan OpenAlex disimpan sebagai contoh, sehingga tes tidak memakai internet.
- Tes unit: aturan DAN/ATAU, skor, penggabungan dobel, dan anti-kirim-dobel.
- Tes alur penuh: sumber palsu, database sementara, dan Telegram palsu.
- Tes gangguan: proses dimatikan di tengah, sumber error, dan model hilang.
- Tes memori di PC tujuan dengan batas memori container aktif.

## 15. Yang disiapkan pemilik proyek

1. Akses SSH ke PC tujuan yang sudah terpasang Docker dan Compose, untuk Fase 0.
2. Key OpenAlex gratis, untuk Fase 3.
3. Bot Telegram dari @BotFather, untuk Fase 4.
4. Tailscale, hanya jika ingin akses dari luar rumah.

## 16. Diserahkan ke pembuat

Susunan modul, detail visual, skema indeks, dan pustaka HTTP, selama batas RAM dan perilaku di atas terpenuhi.
