"""Shared Redis cache keys for Kit container previews and live kept collections."""

CONTAINER_PREVIEWS_REDIS_KEY = "containers:kit_previews:v1"
CONTAINER_PREVIEWS_DECK_KEY_PREFIX = "containers:kit_previews:v1:deck:"
CONTAINER_LIVE_COLLECTIONS_REDIS_KEY = "containers:kit_live:v1"
CONTAINER_PREVIEWS_TTL_SECONDS = 7 * 86400
