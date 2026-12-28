#!/usr/bin/env bash
# Instala o actualiza el sistema con la imagen publicada, sin compilar.
#   ./desplegar.sh              última versión
#   ./desplegar.sh sha-abc1234  una versión en particular (también para volver atrás)
set -euo pipefail
cd "$(dirname "$0")"
umask 077
IMAGE=ghcr.io/pel-matiasvaldivia/inducom
VERSION="${1:-latest}"

if [ ! -f .env ]; then
  echo "Falta .env. Ejecutá ./init-env.sh en $PWD, completá la dirección del sitio y volvé a desplegar." >&2
  exit 1
fi

current() { sed -n "s/^$1=//p" .env | tail -1; }
save() {
  if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else printf '%s=%s\n' "$1" "$2" >> .env; fi
}
before="$(current APP_VERSION)"
image="$(current APP_IMAGE)"
export APP_IMAGE="${image:-$IMAGE}" APP_VERSION="$VERSION"

# Si la imagen no se puede bajar, termina acá y todo sigue como estaba
docker compose pull web worker db proxy

if [ -n "$(docker compose ps -q --status running db)" ]; then
  mkdir -p respaldos
  file="respaldos/$(date +%Y%m%d-%H%M%S).sql.gz"
  docker compose exec -T db pg_dump -U inducom inducom | gzip > "$file.parcial"
  mv "$file.parcial" "$file"
  echo "Respaldo de la base: $file"
  ls -1t respaldos/*.sql.gz | tail -n +11 | xargs -r rm --
fi

if ! docker compose up -d --no-build --remove-orphans --wait --wait-timeout 180; then
  docker compose logs --no-color --tail 60 web
  echo "La versión $VERSION no arrancó. Para volver a la anterior: ./desplegar.sh ${before:-VERSION}" >&2
  exit 1
fi
save APP_IMAGE "$APP_IMAGE"
save APP_VERSION "$VERSION"
# Se recrea para que tome el Caddyfile nuevo
docker compose up -d --no-build --no-deps --force-recreate proxy
docker image prune -f > /dev/null
echo "Listo: $APP_IMAGE:$VERSION"
