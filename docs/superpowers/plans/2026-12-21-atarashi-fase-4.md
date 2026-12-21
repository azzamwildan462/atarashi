# Atarashi Fase 4: Telegram, peringatan sumber, dan backup harian

Didahulukan dari Fase 3 atas persetujuan pemilik proyek.

## Keputusan

- Satu bot untuk server. Superadmin mengisi token di halaman Akun; disimpan di `data/telegram-token` (izin 600), di luar database dan backup, tidak pernah ditampilkan atau ditulis ke log.
- Tiap akun menghubungkan Telegram sendiri lewat tautan `t.me/<bot>?start=<kode>` yang berlaku 15 menit. Hanya chat pribadi.
- Yang dikabarkan hanya paper yang datang dari pengecekan rutin (`fresh_at`), setelah notifikasi kategori menyala dan setelah Telegram terhubung, belum dibaca, dan paling lama 7 hari. Isian awal 30 hari tidak pernah dikabarkan.
- Rangkuman harian: jam per akun, bawaan 07.00, maksimal 10 paper skor tertinggi, dikelompokkan per kategori, plus "+N lainnya". Tidak ada paper berarti tidak ada pesan. Jika PC mati pada jam itu, dikirim saat hidup lagi.
- Langsung: pilihan per kategori, maksimal 5 per hari per akun; sisanya masuk rangkuman.
- Satu paper dikabarkan sekali per akun. Dicatat setelah terkirim, jadi mati di tengah bisa menggandakan pesan, tetapi tidak menghilangkannya.
- Bot diblokir pengguna: sambungan diputus dan alasannya tampil di Pengaturan. Gangguan lain dicoba lagi pada putaran berikutnya.
- Sumber milik akun gagal lebih dari 24 jam: satu pesan per kejadian.
- Backup sekali sehari, tujuh salinan terakhir.
