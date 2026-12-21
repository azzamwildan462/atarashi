-- Versi 5: sumber OpenAlex, feedback, dan token API.
CREATE TABLE papers_new (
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
INSERT INTO papers_new (id, arxiv_id, title, abstract, authors, published, updated, categories, url, doi, first_seen, fresh_at)
  SELECT id, arxiv_id, title, abstract, authors, published, updated, categories, url, lower(doi), first_seen, fresh_at FROM papers;
DROP TABLE papers;
ALTER TABLE papers_new RENAME TO papers;
CREATE INDEX papers_by_date ON papers (published DESC, id DESC);
CREATE INDEX papers_by_doi ON papers (doi);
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
CREATE TRIGGER embeddings_stale AFTER UPDATE OF title, abstract ON papers
WHEN old.title <> new.title OR old.abstract <> new.abstract BEGIN
  DELETE FROM embeddings WHERE paper_id = new.id;
END;

ALTER TABLE categories ADD COLUMN journals INTEGER NOT NULL DEFAULT 0;
CREATE TABLE category_rules_new (
  id INTEGER PRIMARY KEY,
  category_id INTEGER NOT NULL REFERENCES categories (id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('keyword', 'excluded', 'arxiv_field', 'institution', 'author')),
  value TEXT NOT NULL,
  weight INTEGER,
  label TEXT                  -- nama kampus atau penulis untuk ID di `value`
);
INSERT INTO category_rules_new (id, category_id, kind, value, weight)
  SELECT id, category_id, kind, value, weight FROM category_rules;
DROP TABLE category_rules;
ALTER TABLE category_rules_new RENAME TO category_rules;
CREATE INDEX rules_by_category ON category_rules (category_id);

DROP TABLE category_profiles;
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
