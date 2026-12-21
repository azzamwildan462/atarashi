CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('superadmin', 'member')),
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX one_superadmin ON users (role) WHERE role = 'superadmin';

CREATE TABLE papers (
  id INTEGER PRIMARY KEY,
  arxiv_id TEXT UNIQUE,
  openalex_id TEXT UNIQUE,
  title TEXT NOT NULL,
  abstract TEXT NOT NULL,
  authors TEXT NOT NULL,      -- JSON
  published TEXT NOT NULL,
  updated TEXT NOT NULL,
  categories TEXT NOT NULL,   -- JSON bidang arXiv; kosong jika belum datang dari arXiv
  url TEXT NOT NULL,
  doi TEXT,                   -- huruf kecil, tanpa https://doi.org/
  origins TEXT NOT NULL DEFAULT '[]', -- JSON ID OpenAlex penulis dan kampus
  first_seen TEXT NOT NULL,
  fresh_at TEXT               -- ditemukan pengecekan rutin; kosong = isian awal 30 hari
);
CREATE INDEX papers_by_date ON papers (published DESC, id DESC);
CREATE INDEX papers_by_doi ON papers (doi);

CREATE VIRTUAL TABLE papers_fts USING fts5(title, abstract, authors);
CREATE TRIGGER papers_fts_insert AFTER INSERT ON papers BEGIN
  INSERT INTO papers_fts (rowid, title, abstract, authors)
  VALUES (new.id, new.title, new.abstract, new.authors);
END;
CREATE TRIGGER papers_fts_update AFTER UPDATE OF title, abstract, authors ON papers BEGIN
  UPDATE papers_fts SET title = new.title, abstract = new.abstract, authors = new.authors
  WHERE rowid = new.id;
END;
CREATE TRIGGER papers_fts_delete AFTER DELETE ON papers BEGIN
  DELETE FROM papers_fts WHERE rowid = old.id;
END;

CREATE TABLE categories (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  name TEXT NOT NULL COLLATE NOCASE,
  description TEXT NOT NULL,
  threshold INTEGER NOT NULL,
  active INTEGER NOT NULL,
  semantic INTEGER NOT NULL DEFAULT 1,
  notify_since TEXT,         -- kosong = notifikasi mati
  notify_instant INTEGER NOT NULL DEFAULT 0,
  journals INTEGER NOT NULL DEFAULT 0,
  UNIQUE (user_id, name)
);
CREATE TABLE category_rules (
  id INTEGER PRIMARY KEY,
  category_id INTEGER NOT NULL REFERENCES categories (id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('keyword', 'excluded', 'arxiv_field', 'institution', 'author')),
  value TEXT NOT NULL,
  weight INTEGER,
  label TEXT                  -- nama kampus atau penulis untuk ID di `value`
);
CREATE INDEX rules_by_category ON category_rules (category_id);

CREATE TABLE matches (
  paper_id INTEGER NOT NULL REFERENCES papers (id) ON DELETE CASCADE,
  category_id INTEGER NOT NULL REFERENCES categories (id) ON DELETE CASCADE,
  score INTEGER NOT NULL,
  matched TEXT NOT NULL,      -- JSON
  similarity REAL,
  PRIMARY KEY (paper_id, category_id)
) WITHOUT ROWID;
CREATE INDEX matches_by_category ON matches (category_id, paper_id);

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
  topic BLOB NOT NULL,      -- vektor teks itu sendiri
  feedback TEXT NOT NULL,   -- sidik jari feedback yang sudah dipakai
  vector BLOB NOT NULL,     -- topik yang sudah digeser feedback
  mean REAL NOT NULL,
  std REAL NOT NULL,
  corpus INTEGER NOT NULL
);

CREATE TABLE jobs (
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

CREATE TABLE source_state (
  query TEXT PRIMARY KEY,
  watermark TEXT,
  last_success TEXT,
  failing_since TEXT,
  error TEXT
);

CREATE TABLE runs (
  id INTEGER PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  ok INTEGER,
  new_papers INTEGER NOT NULL DEFAULT 0,
  error TEXT
);

CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE paper_states (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  paper_id INTEGER NOT NULL REFERENCES papers (id) ON DELETE CASCADE,
  read INTEGER NOT NULL DEFAULT 0,
  saved INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX states_by_paper ON paper_states (paper_id);

CREATE TABLE sessions (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  csrf TEXT NOT NULL,
  device TEXT NOT NULL,
  created_at TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX sessions_by_user ON sessions (user_id);
CREATE TABLE login_failures (username TEXT NOT NULL, at TEXT NOT NULL);

CREATE TABLE telegram_links (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  chat_id INTEGER,          -- kosong = belum terhubung
  linked_at TEXT,
  code TEXT UNIQUE,
  code_expires TEXT,
  digest_hour INTEGER NOT NULL DEFAULT 7 CHECK (digest_hour BETWEEN 0 AND 23),
  last_digest TEXT,
  error TEXT
);
CREATE TABLE notifications (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  paper_id INTEGER NOT NULL REFERENCES papers (id) ON DELETE CASCADE,
  instant INTEGER NOT NULL,
  sent_at TEXT NOT NULL,
  PRIMARY KEY (user_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX notifications_by_paper ON notifications (paper_id);
CREATE TABLE source_alerts (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  query TEXT NOT NULL REFERENCES source_state (query) ON DELETE CASCADE,
  PRIMARY KEY (user_id, query)
) WITHOUT ROWID;

CREATE TABLE feedback (
  category_id INTEGER NOT NULL REFERENCES categories (id) ON DELETE CASCADE,
  paper_id INTEGER NOT NULL REFERENCES papers (id) ON DELETE CASCADE,
  relevant INTEGER NOT NULL,
  PRIMARY KEY (category_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX feedback_by_paper ON feedback (paper_id);

CREATE TABLE api_tokens (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  last_used TEXT
);
CREATE INDEX tokens_by_user ON api_tokens (user_id);
