CREATE TABLE IF NOT EXISTS channel_progress (
    channel text PRIMARY KEY, latest bigint NOT NULL, backfill bigint, gap bigint, pending bigint
);
CREATE TABLE IF NOT EXISTS channel_posts (
    channel text NOT NULL, message_id bigint NOT NULL, published timestamptz NOT NULL,
    body text NOT NULL, PRIMARY KEY(channel,message_id)
);
CREATE TABLE IF NOT EXISTS hybrid_jobs (
    kind text NOT NULL, job_key text NOT NULL, status text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(), result jsonb,
    PRIMARY KEY(kind,job_key)
);
