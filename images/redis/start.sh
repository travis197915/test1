#!/bin/sh
# Start the lookup store. A password is required: set REDIS_PASSWORD.
set -e
if [ -z "$REDIS_PASSWORD" ]; then
  echo "REDIS_PASSWORD is not set; refusing to start without a password." >&2
  exit 1
fi
exec redis-server /context/redis.conf --requirepass "$REDIS_PASSWORD"
