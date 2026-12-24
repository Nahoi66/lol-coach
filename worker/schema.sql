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
