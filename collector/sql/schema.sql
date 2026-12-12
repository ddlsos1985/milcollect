-- 美军信息跟踪系统 · SQLite 主库（MVP）
-- 生产环境对应 PostgreSQL 版本，字段语义保持一致
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS org_unit (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  parent_id   INTEGER REFERENCES org_unit(id),
  code        TEXT UNIQUE NOT NULL,
  name_en     TEXT NOT NULL,
  name_zh     TEXT,
  level       INTEGER NOT NULL,
  category    TEXT NOT NULL,          -- dod/service/ccmd/component/unit/installation/defense_media
  service     TEXT,
  geo_lat     REAL,
  geo_lon     REAL,
  source_url  TEXT
);

CREATE TABLE IF NOT EXISTS account (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  platform      TEXT NOT NULL,
  platform_uid  TEXT NOT NULL,
  handle        TEXT,
  display_name  TEXT,
  bio           TEXT,
  account_class TEXT NOT NULL,        -- official_unit/official_leader/official_media/defense_media/service_member/influencer
  verification  TEXT,                 -- directory_confirmed/published_feed/platform_badge/unverified
  first_seen    TEXT NOT NULL,
  last_seen     TEXT,
  status        TEXT DEFAULT 'active',
  raw_json      TEXT,
  UNIQUE (platform, platform_uid)
);

CREATE TABLE IF NOT EXISTS account_alias (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id  INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
  alias_type  TEXT NOT NULL,
  alias_value TEXT NOT NULL,
  valid_from  TEXT,
  valid_to    TEXT,
  UNIQUE (account_id, alias_type, alias_value)
);

CREATE TABLE IF NOT EXISTS account_org (
  account_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
  org_id     INTEGER NOT NULL REFERENCES org_unit(id),
  role       TEXT,
  valid_from TEXT,
  valid_to   TEXT,
  PRIMARY KEY (account_id, org_id)
);

CREATE TABLE IF NOT EXISTS post (
  id                   INTEGER PRIMARY KEY AUTOINCREMENT,
  platform             TEXT NOT NULL,
  account_id           INTEGER NOT NULL REFERENCES account(id),
  native_id            TEXT NOT NULL,
  url                  TEXT,
  canonical_url        TEXT,
  post_type            TEXT NOT NULL,   -- original/asset/article/video/repost/quote/reply
  parent_native_id     TEXT,
  thread_root_native_id TEXT,
  quoted_native_id     TEXT,
  title                TEXT,
  title_zh             TEXT,
  text_zh              TEXT,
  published_at         TEXT,
  collected_at         TEXT NOT NULL,
  lang                 TEXT,
  text_raw             TEXT,
  text_html            TEXT,
  content_hash         TEXT,
  metrics_json         TEXT,
  card_json            TEXT,
  poll_json            TEXT,
  raw_json             TEXT,
  source_channel       TEXT,            -- 采集通路标识
  author_name          TEXT,
  service_hint         TEXT,            -- 逗号分隔，规则推断
  tags_json            TEXT,            -- 情报价值标签数组
  UNIQUE (platform, native_id)
);
CREATE INDEX IF NOT EXISTS idx_post_account_time ON post (account_id, published_at DESC);
CREATE INDEX IF NOT EXISTS idx_post_time ON post (published_at DESC);
CREATE INDEX IF NOT EXISTS idx_post_platform ON post (platform);

CREATE TABLE IF NOT EXISTS media (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  post_id         INTEGER NOT NULL REFERENCES post(id) ON DELETE CASCADE,
  ordinal         INTEGER NOT NULL,
  media_type      TEXT,                 -- image/video/audio/document
  role            TEXT DEFAULT 'primary',
  remote_url      TEXT,
  local_path      TEXT,
  sha256          TEXT,
  width           INTEGER,
  height          INTEGER,
  duration_ms     INTEGER,
  filesize        INTEGER,
  alt_text        TEXT,
  exif_json       TEXT,
  download_status TEXT DEFAULT 'ok',
  first_seen      TEXT,
  UNIQUE (post_id, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_media_post ON media (post_id);

CREATE TABLE IF NOT EXISTS post_revision (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  post_id        INTEGER NOT NULL REFERENCES post(id) ON DELETE CASCADE,
  captured_at    TEXT NOT NULL,
  text_raw       TEXT,
  metrics_json   TEXT,
  diff_json      TEXT,
  capture_source TEXT
);

CREATE TABLE IF NOT EXISTS archive_capture (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  post_id     INTEGER NOT NULL REFERENCES post(id) ON DELETE CASCADE,
  provider    TEXT,
  capture_url TEXT,
  captured_at TEXT,
  http_status INTEGER,
  wacz_path   TEXT,
  ots_proof   TEXT,
  status      TEXT
);

CREATE TABLE IF NOT EXISTS collect_cursor (
  platform             TEXT,
  account_id           INTEGER,
  stream               TEXT,
  cursor               TEXT,
  last_run_at          TEXT,
  last_ok_at           TEXT,
  consecutive_failures INTEGER DEFAULT 0,
  next_run_at          TEXT,
  state_json           TEXT,
  PRIMARY KEY (platform, account_id, stream)
);

CREATE TABLE IF NOT EXISTS collect_run (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id      TEXT UNIQUE,
  source      TEXT,
  started_at  TEXT,
  finished_at TEXT,
  status      TEXT,
  fetched     INTEGER DEFAULT 0,
  inserted    INTEGER DEFAULT 0,
  updated     INTEGER DEFAULT 0,
  skipped     INTEGER DEFAULT 0,
  media_ok    INTEGER DEFAULT 0,
  media_fail  INTEGER DEFAULT 0,
  shard       TEXT,
  note        TEXT
);

CREATE TABLE IF NOT EXISTS enrichment (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  post_id    INTEGER NOT NULL REFERENCES post(id) ON DELETE CASCADE,
  kind       TEXT NOT NULL,
  model      TEXT,
  lang       TEXT,
  payload    TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schema_meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);
