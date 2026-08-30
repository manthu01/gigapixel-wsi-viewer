#!/bin/sh
# web container startup: migrate, then gunicorn + uvicorn workers serving both
# HTTP (DRF) and the status WebSocket (Channels) from config.asgi.
#
# gunicorn (not runserver) so the Phase 6 tile benchmark measures a real server
# with worker concurrency; --reload keeps the dev edit loop.
set -e

python manage.py migrate --noinput

exec gunicorn config.asgi:application \
    --worker-class uvicorn.workers.UvicornWorker \
    --workers "${WEB_CONCURRENCY:-4}" \
    --bind 0.0.0.0:8000 \
    --reload
