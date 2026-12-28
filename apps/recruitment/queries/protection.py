from apps.common.db.queries import execute, fetch_one


def take_rate_slot(key, window, limit):
    return fetch_one("""INSERT INTO recruitment_rate_buckets (key_hash,window_start,attempts)
        VALUES (%s,%s,1) ON CONFLICT (key_hash,window_start) DO UPDATE
        SET attempts=recruitment_rate_buckets.attempts+1
        WHERE recruitment_rate_buckets.attempts < %s RETURNING attempts""", (key, window, limit))


def reserve_token(token_hash, expires):
    return fetch_one("""INSERT INTO recruitment_bot_tokens (token_hash,expires_at) VALUES (%s,%s)
        ON CONFLICT DO NOTHING RETURNING token_hash""", (token_hash, expires))


def prune_expired():
    tokens = execute('DELETE FROM recruitment_bot_tokens WHERE expires_at < now()')
    buckets = execute("DELETE FROM recruitment_rate_buckets WHERE window_start < now() - interval '1 hour'")
    return tokens, buckets
