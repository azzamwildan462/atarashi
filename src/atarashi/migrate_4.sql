-- Versi 4: notifikasi Telegram.
ALTER TABLE papers ADD COLUMN fresh_at TEXT;
-- Paper lama dianggap sudah lewat; akun mana pun baru terhubung sesudah migrasi ini.
UPDATE papers SET fresh_at = first_seen;
ALTER TABLE categories ADD COLUMN notify_instant INTEGER NOT NULL DEFAULT 0;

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
