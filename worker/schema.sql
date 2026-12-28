-- Esquema D1 para EloForge Cloudflare Worker
-- Aplicar con: npx wrangler d1 execute eloforge-cache --remote --file=./schema.sql

CREATE TABLE IF NOT EXISTS match_cache (
  match_id TEXT PRIMARY KEY,
  payload_json TEXT NOT NULL,
  cached_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS timeline_cache (
  match_id TEXT PRIMARY KEY,
  summary_json TEXT NOT NULL,
  cached_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS profile_cache (
  cache_key TEXT PRIMARY KEY,
  payload_json TEXT NOT NULL,
  expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS scout_cache (
  puuid TEXT PRIMARY KEY,
  payload_json TEXT NOT NULL,
  expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS rate_limits (
  bucket_key TEXT PRIMARY KEY,
  hits INTEGER NOT NULL DEFAULT 0,
  reset_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_match_cached_at ON match_cache(cached_at);
CREATE INDEX IF NOT EXISTS idx_profile_expires ON profile_cache(expires_at);
CREATE INDEX IF NOT EXISTS idx_rate_reset ON rate_limits(reset_at);

CREATE TABLE IF NOT EXISTS app_pings (
  install_id TEXT PRIMARY KEY,
  app_version TEXT NOT NULL,
  region TEXT NOT NULL,
  is_frozen INTEGER NOT NULL DEFAULT 1,
  first_seen INTEGER NOT NULL,
  last_seen INTEGER NOT NULL,
  ping_count INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS error_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  fingerprint TEXT UNIQUE NOT NULL,
  app_version TEXT NOT NULL,
  component TEXT NOT NULL,
  error_type TEXT NOT NULL,
  message TEXT NOT NULL,
  count INTEGER NOT NULL DEFAULT 1,
  last_seen INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pings_last_seen ON app_pings(last_seen);
CREATE INDEX IF NOT EXISTS idx_errors_last_seen ON error_logs(last_seen);
