#!/usr/bin/env bash
# Deploy the committed code (HEAD) and the local .env to the server, then rebuild and restart.
# Run from Git Bash in the repository root:
#   bash deploy/deploy.sh <host> <ssh-key.pem> [domain]
# <domain> enables HTTPS through Caddy (e.g. pbl6.eastasia.cloudapp.azure.com); without it the site is served on plain HTTP.
# Uncommitted changes are not deployed. The server keeps its Docker volumes (uploads, runtime data, OCR models).
set -euo pipefail

HOST="${1:?Usage: deploy.sh <host> <ssh-key.pem> [domain]}"
KEY="${2:?Usage: deploy.sh <host> <ssh-key.pem> [domain]}"
DOMAIN="${3:-}"
REMOTE="azureuser@${HOST}"
SSH=(ssh -i "$KEY" -o StrictHostKeyChecking=accept-new)
SCP=(scp -i "$KEY" -o StrictHostKeyChecking=accept-new)
APP_DIR=pbl6

cd "$(git rev-parse --show-toplevel)"
[ -f .env ] || { echo ".env not found in the repository root." >&2; exit 1; }
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "Warning: uncommitted changes are not deployed; deploying $(git rev-parse --short HEAD)." >&2
fi

# Code: replace the server's copy with HEAD. Docker volumes are separate and are kept.
git archive --format=tar HEAD | "${SSH[@]}" "$REMOTE" \
  "rm -rf ${APP_DIR}.new && mkdir -p ${APP_DIR}.new && tar -x -C ${APP_DIR}.new && rm -rf ${APP_DIR} && mv ${APP_DIR}.new ${APP_DIR}"
"${SCP[@]}" .env "$REMOTE:${APP_DIR}/.env"
"${SSH[@]}" "$REMOTE" "chmod 600 ${APP_DIR}/.env"

# Reverse proxy: the domain gets HTTPS automatically; ':80' serves HTTP on the IP.
SITE="${DOMAIN:-:80}"
"${SSH[@]}" "$REMOTE" "sudo tee /etc/caddy/Caddyfile >/dev/null" <<EOF
${SITE} {
	encode gzip
	# Uploads are limited to 50 MB by the backend (MAX_UPLOAD_BYTES).
	request_body {
		max_size 60MB
	}
	reverse_proxy 127.0.0.1:3000
}
EOF
"${SSH[@]}" "$REMOTE" "sudo systemctl reload caddy"

"${SSH[@]}" "$REMOTE" "cd ${APP_DIR} && docker compose -f docker-compose.prod.yml up -d --build && docker image prune -f >/dev/null && docker compose -f docker-compose.prod.yml ps"
echo "Deployed $(git rev-parse --short HEAD) to ${DOMAIN:-http://$HOST}"
