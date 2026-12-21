# Atarashi Fase 2: pencocokan makna

**Tujuan:** paper dengan istilah berbeda ikut tertangkap, tanpa membanjiri pengguna dan tanpa melewati 400 MB.

**Spec:** `docs/superpowers/specs/2026-12-21-atarashi-design.md`

## Kalibrasi (1.000 paper cs.RO asli, 21 Desember 2026)

Lima topik diuji dengan kata kuncinya dihapus dari paper yang relevan.

- Nilai kosinus persentil 95 berkisar 0,28-0,49 tergantung topik, sehingga rentang tetap 0,2-0,7 di spec awal tidak bisa dipakai.
- AUC 0,72-0,87: berguna untuk mengurutkan, tetapi terlalu lemah untuk menggantikan kata kunci.
- Pada `z >= 2` lolos 23-42 dari 1.000 paper, dengan presisi 0,11-0,57.

## Keputusan

- `z` = (kosinus - rata-rata) / simpangan baku, terhadap paper lokal di bidang kategori itu.
- `s = clamp((z - 1) / 2, 0, 1)`, jadi `z = 2` bernilai 50. Skor tetap `100 x (1 - (1-k)(1-s))`.
- Butuh minimal 50 paper pembanding. Sebelum itu hanya kata kunci yang dipakai.
- Profil = rata-rata embedding deskripsi dan tiap kata kunci. Dihitung ulang jika teks berubah atau pembanding tumbuh 1,5 kali.
- Bisa dimatikan per kategori (`semantic`).
- Kata kunci dicocokkan dan disimpan dulu, embedding menyusul dari paper terbaru, maksimal 15 menit per putaran. Sisanya dilanjutkan putaran berikutnya.
- Model berjalan di proses anak. Jika ia mati (memori habis, CPU tidak didukung), worker tetap selesai dengan kata kunci dan web menampilkan "mode hemat".
- "Uji" dikerjakan worker sebagai job `preview`, memakai paper lokal 30 hari terakhir.

## Task

1. Skema versi 3 dan migrasi: `embeddings`, `category_profiles`, `categories.semantic`, `matches.similarity`, job `preview`.
2. `matching.match(paper, category, similarity)` dengan rumus di atas.
3. `embedder.py`: ONNX di proses anak.
4. Worker: embedding bertahap, profil, pencocokan ulang, job `preview`.
5. API dan UI: tombol "Uji dulu", deskripsi topik, pilihan makna, alasan, mode hemat.
6. Model terkunci hash di image; `atarashi check-model` dijalankan di CI.
7. Ukur RAM dan waktu di container 400 MB.
