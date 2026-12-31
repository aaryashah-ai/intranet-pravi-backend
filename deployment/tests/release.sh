#!/usr/bin/env bash
# Runs real releases on a throwaway machine while visitors use the site, and fails if one of them notices.
#   sudo deployment/tests/release.sh <backend image> <frontend image>
# Used by GitHub Actions. Never run it on a server: it takes over /opt/pravi.
set -Eeuo pipefail

backend=$1 frontend=$2
root=/opt/pravi
here=$(cd "$(dirname "$0")" && pwd)
bin=$(mktemp -d)
[ ! -e "$root" ] || { echo "$root exists already"; exit 1; }
trap 'docker ps -a; docker logs --tail 40 pravi-proxy-1 2>&1 || true; ss -tanp "sport = :443"' ERR

# ---------- a server like in deployment/aws/staging.yaml ----------
mkdir -p "$root/releases" "$root/tls"
printf 'REGION=test\nBUCKET=test\n' > "$root/server.env"
(
  cd "$root/tls"
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=test-ca -keyout ca.key -out ca.crt
  openssl req -newkey rsa:2048 -nodes -subj /CN=db -keyout server.key -out server.csr
  echo 'subjectAltName=DNS:db' > server.ext
  openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 2 -extfile server.ext -out server.crt
  chmod 644 ca.crt server.crt
  chown 70:70 server.key
  chmod 600 server.key
) 2> /dev/null

key() { openssl rand -base64 32; }
cat > "$root/test-app-env" <<VALUES
DJANGO_SECRET_KEY=$(openssl rand -hex 40)
GOOGLE_CLIENT_ID=test
GOOGLE_CLIENT_SECRET=test
GOOGLE_ALLOWED_DOMAINS=example.com
PII_ENCRYPTION_KEYS=v1:$(key)
PII_BLIND_INDEX_KEY=$(key)
AUDIT_HMAC_KEYS=v1:$(key)
VALUES
cat > "$root/test-db-env" <<VALUES
DOMAIN=pravi.localhost
DB_ADMIN_PASSWORD=$(openssl rand -hex 16)
DB_MIGRATOR_PASSWORD=$(openssl rand -hex 16)
DB_APP_PASSWORD=$(openssl rand -hex 16)
DB_JOBS_PASSWORD=$(openssl rand -hex 16)
VALUES

# There is no AWS here, and the certificate of a .localhost name is not known to curl.
cat > "$bin/aws" <<'STUB'
#!/bin/bash
case "$*" in
  *staging/app-env*) cat /opt/pravi/test-app-env ;;
  *staging/db-env*) cat /opt/pravi/test-db-env ;;
esac
STUB
printf '#!/bin/bash\nexec %s -k "$@"\n' "$(command -v curl)" > "$bin/curl"
chmod +x "$bin/aws" "$bin/curl"
export PATH="$bin:$PATH"

# ---------- releases ----------
# release <tag> [frontend version]: unpacks and starts it as the deploy document does.
release() {
  local dir=$root/releases/$1
  docker tag "$backend" "pravi-test:$1"
  mkdir -p "$dir"
  docker run --rm --entrypoint tar "pravi-test:$1" -C /app -cf - deployment | tar -x --no-same-owner -C "$dir"
  echo "${2:-good}" > "$dir/deployment/server/frontend-version"
  bash "$dir/deployment/server/deploy.sh" "pravi-test:$1"
}

running() { docker ps --format '{{.Names}} {{.Image}}' | sort; }

# with_visitors <command>: runs it while people use the site, and fails when one request fails.
with_visitors() {
  local result=0 stop
  stop=$(mktemp -u)
  node "$here/visitors.mjs" pravi.localhost "$stop" &
  local visitors=$!
  sleep 2
  "$@" || result=$?
  sleep 2
  touch "$stop"
  wait "$visitors"
  return "$result"
}

docker tag "$frontend" pravi-test:frontend-good

echo "== First release"
# Something on GitHub's machines sometimes holds port 443 for a moment. Without visitors yet, trying again is fair.
if ! release one; then
  echo "Who uses port 443:"
  ss -tanp "sport = :443"
  sleep 20
  docker ps -aq | xargs -r docker rm -f > /dev/null
  release one
fi
running

echo "== A normal release"
with_visitors release two
running
[ "$(running | grep -c 'pravi-test:two')" = 2 ] # backend and jobs
if running | grep -q 'pravi-test:one'; then echo "The old version still runs"; exit 1; fi

echo "== A release that does not start"
# Starts, but never answers.
docker build -q -t pravi-test:frontend-broken - <<BROKEN > /dev/null
FROM $frontend
CMD ["node", "-e", "setInterval(() => {}, 1000)"]
BROKEN
if with_visitors release three broken; then echo "The broken release was accepted"; exit 1; fi
running
[ "$(running | grep -c 'pravi-test:two')" = 2 ]
[ "$(basename "$(readlink "$root/current")")" = two ]

echo "== A normal release after the broken one"
with_visitors release four
running
[ "$(running | grep -c 'pravi-test:four')" = 2 ]
echo "Nobody noticed any of the releases."
