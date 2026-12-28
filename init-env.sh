#!/bin/sh
# Genera .env a partir de .env.example con claves aleatorias.
set -e
cd "$(dirname "$0")"
if [ -e .env ]; then
  echo "Ya existe .env; no se modificó nada."
  exit 0
fi
rand() { LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c "$1"; }
umask 077
admin_password=$(rand 16)
sed -e "s|^SECRET_KEY=.*|SECRET_KEY=$(rand 60)|" \
    -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(rand 32)|" \
    -e "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=${admin_password}|" \
    -e "s|^DEFAULT_FROM_EMAIL=.*|DEFAULT_FROM_EMAIL=\"Inducom <no-responder@inducom.com.ar>\"|" \
    .env.example > .env
echo "Se creó .env"
echo "Usuario administrador: $(sed -n 's/^ADMIN_EMAIL=//p' .env)"
echo "Contraseña inicial:    ${admin_password}"
