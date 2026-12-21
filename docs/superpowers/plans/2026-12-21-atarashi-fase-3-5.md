# Atarashi Fase 3 dan 5: OpenAlex, feedback, token API, PWA

## Keputusan Fase 3 (diukur 21 Desember 2026)

- OpenAlex berjalan tanpa key: menyaring per kampus atau penulis $0,0001 per halaman, mencari kata $0,001, melengkapi nama gratis, dari jatah bersama $0,10 per hari per IP. Key gratis opsional, diisi superadmin, disimpan di `data/openalex-key` (izin 600).
- Satu kueri per kampus/penulis (`openalex:I35440088`), dipakai bersama semua akun. Tiap 6 jam, jendela 14 hari diulang karena afiliasi datang telat. Dataset, perangkat lunak, dan peer review dibuang.
- Pilihan per kategori "Cari juga di luar arXiv" mencari kata kunci lewat OpenAlex. Bawaan mati karena lebih ramai dan 10x lebih mahal.
- Kampus dan penulis satu jenis "asal" (ATAU). Penulis dicocokkan dengan ID; jika paper belum punya data OpenAlex, dengan nama yang persis sama dan ditandai "nama sama".
- Dobel digabung lewat ID arXiv, ID OpenAlex, DOI, lalu judul sama persis (minimal 3 kata) + nama belakang penulis pertama + selisih tahun maksimal 1. Data arXiv menang untuk judul, abstrak, dan tanggal.
- Kategori yang hanya memakai kampus tidak mengambil dari arXiv, sebab arXiv tidak punya data afiliasi.
- ETH Zurich menghasilkan sekitar 40 karya per hari, jadi UI menyarankan menambah topik.

## Keputusan Fase 5

- Feedback per kategori: relevan atau tidak. Vektor topik digeser ke rata-rata paper relevan dan menjauhi yang tidak; dihitung pada pengecekan berikutnya tanpa memuat model. "Tidak relevan" juga menandai dibaca.
- Token API per akun: dibuat di Pengaturan, ditampilkan sekali, disimpan sebagai hash, bisa dicabut, dan ikut hangus saat password diganti. Token tidak bisa mengelola akun, token, atau perangkat.
- PWA: manifest dan ikon saja. Tanpa service worker, supaya halaman pribadi tidak tersimpan di cache. Pemasangan penuh di Android butuh HTTPS (Tailscale).
