-- Versi 3: pencocokan makna dan uji filter.
ALTER TABLE categories ADD COLUMN semantic INTEGER NOT NULL DEFAULT 1;
-- Kosong = notifikasi mati. Jika menyala, hanya paper sejak waktu ini yang dikabarkan.
ALTER TABLE categories ADD COLUMN notify_since TEXT;
UPDATE categories SET notify_since = strftime('%Y-%m-%dT%H:%M:%SZ', 'now');
ALTER TABLE matches ADD COLUMN similarity REAL;

CREATE TABLE embeddings (
  paper_id INTEGER PRIMARY KEY REFERENCES papers (id) ON DELETE CASCADE,
  vector BLOB NOT NULL      -- 384 x float16, panjang 1
);
CREATE TRIGGER embeddings_stale AFTER UPDATE OF title, abstract ON papers
WHEN old.title <> new.title OR old.abstract <> new.abstract BEGIN
  DELETE FROM embeddings WHERE paper_id = new.id;
END;
CREATE TABLE category_profiles (
  category_id INTEGER PRIMARY KEY REFERENCES categories (id) ON DELETE CASCADE,
  source TEXT NOT NULL,     -- teks asal vektor, untuk tahu kapan harus dihitung ulang
  vector BLOB NOT NULL,
  mean REAL NOT NULL,
  std REAL NOT NULL,
  corpus INTEGER NOT NULL
);

CREATE TABLE jobs_new (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('run_now', 'refresh_category', 'preview')),
  category_id INTEGER REFERENCES categories (id) ON DELETE CASCADE,
  user_id INTEGER REFERENCES users (id) ON DELETE CASCADE,
  payload TEXT,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
  result TEXT,
  error TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
INSERT INTO jobs_new (id, kind, category_id, status, error, created_at, started_at, finished_at)
  SELECT id, kind, category_id, status, error, created_at, started_at, finished_at FROM jobs;
DROP TABLE jobs;
ALTER TABLE jobs_new RENAME TO jobs;
