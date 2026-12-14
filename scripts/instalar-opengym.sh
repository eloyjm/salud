#!/usr/bin/env bash
# Instala (o actualiza a VERSION) openGym en eloydev, sin Docker: el registro de entrenos de Eloy (app de iPhone y
# Apple Watch), del que salud lee las sesiones con un token de solo lectura. Es repetible.
#
#   sudo scripts/instalar-opengym.sh
#
# openGym es de otro (github.com/DuarteSantos8/openGym, AGPL): no se despliega solo como nuestras apps; se fija una
# versión aquí y se actualiza cambiándola y relanzando este script (con PR, como todo).
# Deja:
#  - ~eloy/opengym: el código en la etiqueta VERSION; la web compilada (frontend/dist, con las imágenes de los
#    ejercicios) y las dependencias de la API (npm ci). Los datos van aparte, en ~eloy/opengym-datos (JSON), y entran
#    en copia-servidor (repo medios).
#  - opengym.service (usuario eloy): la API en el puerto 8510 (escucha en todas las interfaces; ufw lo cierra).
#  - nginx (solo 127.0.0.1:8500): la web y /api hacia la API, en un mismo origen (lo piden las passkeys).
#  - tailscale serve https://eloydev…:10004 → 127.0.0.1:8500.
#  - El servidor MCP de openGym (mcp/), con tsx porque importa .ts del frontend: Jarvis lo lanza
#    (node --import …/tsx/dist/esm/index.mjs mcp/src/index.js) para ver entrenos y crear o cambiar rutinas.
set -euo pipefail
VERSION=v1.4.7
REPO=https://github.com/DuarteSantos8/openGym.git
USUARIO=eloy
CASA=/home/$USUARIO
APP=$CASA/opengym
DATOS=$CASA/opengym-datos
PUERTO_API=8510
PUERTO_WEB=8500
PUERTO_TAILNET=10004
[[ $EUID -eq 0 ]] || { echo "Lánzalo con sudo" >&2; exit 1; }
NOMBRE=$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
ORIGEN="https://$NOMBRE:$PUERTO_TAILNET"
como() { runuser -u "$USUARIO" -- "$@"; }
UID_E=$(id -u "$USUARIO")

echo "==> Código de openGym $VERSION en $APP"
[[ -d "$APP/.git" ]] || como git clone -q "$REPO" "$APP"
como git -C "$APP" fetch -q --tags origin
como git -C "$APP" -c advice.detachedHead=false checkout -q --force "$VERSION"
como git -C "$APP" clean -qfdx -e node_modules -e frontend/node_modules -e api/node_modules

echo "==> Web (vite build) y dependencias de la API, con la memoria acotada"
systemd-run --quiet --wait --collect --uid="$USUARIO" --gid="$USUARIO" -p MemoryMax=1500M -p RuntimeMaxSec=1200 \
  --working-directory="$APP" --setenv=HOME="$CASA" --setenv=PATH=/usr/bin:/bin -- bash -c '
    set -e
    cd frontend && npm ci --ignore-scripts --no-audit --no-fund --loglevel=error && npm run build --silent
    cp -r ../catalogue/media dist/exercise-media
    cd ../api && npm ci --omit=dev --omit=optional --no-audit --no-fund --loglevel=error
    cd ../mcp && npm ci --omit=dev --no-audit --no-fund --loglevel=error
    npm install --no-save --no-audit --no-fund --loglevel=error tsx@4'
[[ -f "$APP/frontend/dist/index.html" ]] || { echo "!! La web no se ha compilado" >&2; exit 1; }
install -d -o "$USUARIO" -g "$USUARIO" -m 700 "$DATOS"

echo "==> Servicio de usuario opengym (API en 127.0.0.1:$PUERTO_API)"
install -d -o "$USUARIO" -g "$USUARIO" "$CASA/.config/systemd/user"
cat > "$CASA/.config/systemd/user/opengym.service" <<EOF
[Unit]
Description=openGym (registro de entrenos; API, web servida por nginx)
After=network-online.target

[Service]
WorkingDirectory=%h/opengym/api
Environment=NODE_ENV=production
Environment=PORT=$PUERTO_API
Environment=DATA_DIR=$DATOS
Environment=RP_ID=$NOMBRE
Environment=RP_NAME=openGym
Environment=ORIGIN=$ORIGEN
Environment=TRUST_PROXY=1
Environment=FIRST_USER_ADMIN=1
Environment=DEFAULT_LANG=es
Environment=API_TOKENS=on
ExecStart=/usr/bin/node server.js
Restart=always
RestartSec=5
UMask=0077
MemoryMax=300M

[Install]
WantedBy=default.target
EOF
chown "$USUARIO:$USUARIO" "$CASA/.config/systemd/user/opengym.service"
loginctl show-user "$USUARIO" -p Linger --value | grep -qx yes || loginctl enable-linger "$USUARIO"
como env XDG_RUNTIME_DIR=/run/user/$UID_E systemctl --user daemon-reload
como env XDG_RUNTIME_DIR=/run/user/$UID_E systemctl --user enable --quiet opengym.service
como env XDG_RUNTIME_DIR=/run/user/$UID_E systemctl --user restart opengym.service

echo "==> La API escucha en todas las interfaces (openGym no deja elegir): ufw la cierra por fuera"
ufw status | grep -q "^$PUERTO_API/tcp on tailscale0" || ufw insert 1 deny in on tailscale0 to any port $PUERTO_API proto tcp >/dev/null

echo "==> nginx (solo 127.0.0.1:$PUERTO_WEB)"
command -v nginx >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -q nginx-light >/dev/null
rm -f /etc/nginx/sites-enabled/default
chmod o+x "$CASA" "$APP" "$APP/frontend"          # nginx (www-data) llega a la web compilada; no a los datos
chmod -R o+rX "$APP/frontend/dist"
cat > /etc/nginx/sites-available/opengym <<EOF
# openGym: la web compilada y /api hacia la API (instalado por salud/scripts/instalar-opengym.sh)
server {
    listen 127.0.0.1:$PUERTO_WEB;
    server_tokens off;
    root $APP/frontend/dist;
    index index.html;
    absolute_redirect off;
    add_header X-Content-Type-Options "nosniff" always;
    add_header Referrer-Policy "same-origin" always;

    location ^~ /api/ {
        client_max_body_size 112m;
        proxy_pass http://127.0.0.1:$PUERTO_API;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 300s;
    }
    location ~* /assets/.+\.(js|css)\$ { add_header Cache-Control "public, max-age=31536000, immutable"; }
    location = /sw.js { add_header Cache-Control "no-cache"; }
    location / { try_files \$uri \$uri/ /index.html; add_header Cache-Control "no-cache"; }
}
EOF
ln -sf /etc/nginx/sites-available/opengym /etc/nginx/sites-enabled/opengym
nginx -t -q
systemctl enable --quiet nginx
systemctl reload-or-restart nginx

echo "==> Comprobación"
for _ in $(seq 1 20); do
  sleep 1
  curl -fsS -o /dev/null "http://127.0.0.1:$PUERTO_WEB/api/health" && break
done
curl -fsS "http://127.0.0.1:$PUERTO_WEB/api/health" >/dev/null \
  || { echo "!! openGym no responde: journalctl --user -u opengym (como eloy)" >&2; exit 1; }

echo "==> Tailscale (https, solo dentro de la tailnet)"
tailscale serve status 2>/dev/null | grep -q ":$PUERTO_TAILNET " || tailscale serve --bg --https=$PUERTO_TAILNET "http://127.0.0.1:$PUERTO_WEB" >/dev/null
echo "==> Listo: $ORIGEN"
