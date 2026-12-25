#!/bin/bash
# Runs the app, the worker and Redis together, for hosts such as Render where
# only one service can use the disk. Docker Compose does not need this.
set -u

as_kathan() {
  exec setpriv --reuid=kathan --regid=kathan --init-groups env HOME=/home/kathan "$@"
}

# A new disk may belong to root, but the app does not run as root.
mkdir -p "$DATA_DIR"
chown -R kathan "$DATA_DIR"

export REDIS_URL=redis://127.0.0.1:6379/0
# Nothing is lost if Redis stops. The worker finds unfinished stories when it starts.
as_kathan redis-server --bind 127.0.0.1 --save "" --appendonly no --dir /tmp &
redis=$!
until redis-cli ping > /dev/null 2>&1; do sleep 0.2; done

as_kathan python -m app.worker &
worker=$!
as_kathan uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
  --proxy-headers --forwarded-allow-ips '*' &
app=$!

stop() {
  kill "$app" "$worker" 2> /dev/null
  wait "$app" "$worker"
  # Last, because the worker still needs it to finish cleanly.
  kill "$redis" 2> /dev/null
  wait "$redis"
}
trap 'stop; exit 0' TERM INT

# If one part stops, stop them all, so the host starts everything again.
wait -n
stop
exit 1
