#!/bin/sh
# Portable container entrypoint: bootstrap the configured database, then
# replace this process with gunicorn so signals reach the WSGI server.
# seed_hplc_data is intentionally manual and never run on startup.
set -eu

python manage.py migrate --noinput
python manage.py createcachetable

# Bootstrap always runs first; an explicit command (for example a one-off
# management command passed to `docker run ... python manage.py ...`) replaces
# only the default gunicorn process.
if [ "$#" -gt 0 ]; then
  exec "$@"
fi

exec gunicorn config.wsgi:application \
  --bind "0.0.0.0:${PORT:-8000}"
