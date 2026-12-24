#!/bin/sh
# Portable container entrypoint: bootstrap the configured database, then
# replace this process with gunicorn so signals reach the WSGI server.
# seed_hplc_data is intentionally manual and never run on startup.
set -eu

# Allow explicit one-off commands (for example a management command passed
# with `docker run ... python manage.py ...`) to bypass the default bootstrap.
if [ "$#" -gt 0 ]; then
  exec "$@"
fi

python manage.py migrate --noinput
python manage.py createcachetable

exec gunicorn config.wsgi:application \
  --bind "0.0.0.0:${PORT:-8000}"
