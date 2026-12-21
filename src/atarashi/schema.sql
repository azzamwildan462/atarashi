CREATE TABLE papers (
  id INTEGER PRIMARY KEY,
  arxiv_id TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  abstract TEXT NOT NULL,
  authors TEXT NOT NULL,      -- JSON
  published TEXT NOT NULL,
  updated TEXT NOT NULL,
  categories TEXT NOT NULL,   -- JSON
  url TEXT NOT NULL,
  doi TEXT,
  first_seen TEXT NOT NULL,
  read INTEGER NOT NULL DEFAULT 0,
  saved INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX papers_by_date ON papers (published DESC, id DESC);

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
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT NOT NULL,
  threshold INTEGER NOT NULL,
  active INTEGER NOT NULL
);
CREATE TABLE category_rules (
  id INTEGER PRIMARY KEY,
  category_id INTEGER NOT NULL REFERENCES categories (id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('keyword', 'excluded', 'arxiv_field')),
  value TEXT NOT NULL,
  weight INTEGER
);
CREATE INDEX rules_by_category ON category_rules (category_id);

CREATE TABLE matches (
  paper_id INTEGER NOT NULL REFERENCES papers (id) ON DELETE CASCADE,
  category_id INTEGER NOT NULL REFERENCES categories (id) ON DELETE CASCADE,
  score INTEGER NOT NULL,
  matched TEXT NOT NULL,      -- JSON
  PRIMARY KEY (paper_id, category_id)
) WITHOUT ROWID;
CREATE INDEX matches_by_category ON matches (category_id, paper_id);

CREATE TABLE jobs (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('run_now', 'refresh_category')),
  category_id INTEGER REFERENCES categories (id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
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

CREATE TABLE sessions (
  token_hash TEXT PRIMARY KEY,
  csrf TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE TABLE login_failures (at TEXT NOT NULL);
