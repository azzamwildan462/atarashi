# Hasil ukur kelayakan embedding (Fase 0)

Tanggal: 21 Desember 2026. Diukur di laptop (i5-1135G7), **bukan** di PC tujuan.
Container dibatasi 2 core dan 400 MB tanpa swap; 1 thread inferensi, batch 8, maksimal 256 token, 200 abstrak cs.RO.

| Model (int8) | Muat | Embedding 200 abstrak | Puncak RAM (3 kali) | Lolos (<300 MB, <300 dtk) |
|---|---|---|---|---|
| all-MiniLM-L6-v2 | 0,06 dtk | 6,5-6,8 dtk | 216-218 MB | **Ya** |
| bge-small-en-v1.5 | 0,10 dtk | 14,3-14,5 dtk | 330-331 MB | Tidak |

**Keputusan: embedding ya, memakai all-MiniLM-L6-v2.**

Versi: onnxruntime 1.32.0, tokenizers 0.23.3 (seri 1.x mengubah API, jadi dikunci `<1`), numpy 2.5.5.

## Yang belum terjawab

- Kecepatan di CPU PC tujuan. CPU lama tanpa AVX2 bisa jauh lebih lambat.
- RAM layanan Docker di PC tujuan. Di laptop ini `docker` + `containerd` tercatat sekitar 235 MB sebelum pengukuran, tetapi angka cgroup itu termasuk cache dan dipengaruhi container lain.

Jalankan ulang di PC tujuan (folder `bench/models` diisi model ONNX dan tokenizer):
`docker run --rm --cpus 2 --memory 400m --memory-swap 400m atarashi-bench models/all-MiniLM-L6-v2`

## Fase 1, diukur di laptop dalam container (21 Desember 2026)

| Proses | RAM | Batas |
|---|---|---|
| Web, setelah dipakai | 39-40 MB | 150 MB |
| Web, setelah 120 login gagal beruntun | 49 MB (sebelum penyetelan malloc: tumbang) | 150 MB |
| Worker di container, dua pengecekan berurutan | puncak 23 MB (cgroup) | 400 MB |
| Worker di luar container, unduhan awal 30 hari (2.452 paper cs.RO, 55 cocok) | puncak 44 MB (RSS) | - |

Unduhan awal itu selesai dalam 1 menit 28 detik.
Belum diuji: pemasangan di PC tujuan, unit systemd yang sebenarnya, dan reboot.

## Fase 2, diukur di laptop dalam container (21 Desember 2026)

Worker dengan MiniLM, 1.000 paper cs.RO dinilai dari nol: 33 detik, puncak container 227 MB (batas 400 MB).
Kategori Motion Planning: 27 paper cocok kata kunci, 20 tambahan hanya dari makna.
Ukuran image naik dari 151 MB menjadi 363 MB. Kecepatan di PC tujuan belum diukur.

## Fase 3, diukur di laptop dalam container (21 Desember 2026)

Tiga kategori (dua ETH Zurich, satu kata kunci di luar arXiv), 1.433 paper dari nol: 83 detik, puncak container 258 MB (batas 400 MB).
Web setelah semua fitur: 52 MB (batas 150 MB). 71 paper ditemukan di dua sumber dan digabung.
