-- Versi 1 (satu password) ke versi 2 (banyak akun). Data lama menjadi milik akun "admin".
CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('superadmin', 'member')),
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX one_superadmin ON users (role) WHERE role = 'superadmin';
INSERT INTO users (id, username, password, role, created_at)
  SELECT 1, 'admin', COALESCE((SELECT value FROM settings WHERE key = 'password'), '!'),
    'superadmin', strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
  WHERE EXISTS (SELECT 1 FROM settings WHERE key = 'password') OR EXISTS (SELECT 1 FROM categories);
DELETE FROM settings WHERE key = 'password';

CREATE TABLE categories_new (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  name TEXT NOT NULL COLLATE NOCASE,
  description TEXT NOT NULL,
  threshold INTEGER NOT NULL,
  active INTEGER NOT NULL,
  UNIQUE (user_id, name)
);
INSERT INTO categories_new SELECT id, 1, name, description, threshold, active FROM categories;
DROP TABLE categories;
ALTER TABLE categories_new RENAME TO categories;

CREATE TABLE paper_states (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  paper_id INTEGER NOT NULL REFERENCES papers (id) ON DELETE CASCADE,
  read INTEGER NOT NULL DEFAULT 0,
  saved INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX states_by_paper ON paper_states (paper_id);
INSERT INTO paper_states SELECT 1, id, read, saved FROM papers WHERE read OR saved;
ALTER TABLE papers DROP COLUMN read;
ALTER TABLE papers DROP COLUMN saved;

DROP TABLE sessions;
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
DROP TABLE login_failures;
CREATE TABLE login_failures (username TEXT NOT NULL, at TEXT NOT NULL);
