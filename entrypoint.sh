#!/bin/sh
set -e
case "$1" in
  web)
    python manage.py migrate --noinput
    python manage.py createcachetable
    python manage.py bootstrap
    exec gunicorn config.wsgi:application --bind 0.0.0.0:8000 \
      --workers "${WEB_WORKERS:-3}" --timeout 60 --access-logfile -
    ;;
  worker)
    exec python manage.py worker
    ;;
  *)
    exec "$@"
    ;;
esac
