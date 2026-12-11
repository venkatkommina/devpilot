#!/bin/sh
# Migrate, then serve. One API instance, so migrations can't race.
set -e
alembic upgrade head
exec uvicorn devpilot.api.app:create_app --factory --host 0.0.0.0 --port 8000 \
  --no-access-log --no-proxy-headers --timeout-graceful-shutdown 20
