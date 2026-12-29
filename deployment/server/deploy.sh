#!/usr/bin/env bash
# Runs on the server as root: deploy.sh <image>. Started by the deploy document in deployment/aws.
# If the new version does not become healthy, the previous one is started again.
# Database changes are not undone; the backup taken first is the way back.
set -Eeuo pipefail
umask 077
export COMPOSE_PROGRESS=quiet

image=$1
tag=${image##*:}
root=/opt/pravi
release=$root/releases/$tag
sql=$release/deployment/sql
previous=$(readlink "$root/current" || true)
source "$root/server.env"

compose() {
  local dir=$1
  shift
  docker compose --env-file "$root/db.env" --env-file "$dir/release.env" \
    -f "$dir/deployment/server/compose.yaml" "$@"
}

query() {
  compose "$release" exec -T db psql -X -q -v ON_ERROR_STOP=1 -1 -d pravi_intranet "$@" -f -
}

# The frontend image that belongs to a release, or nothing for releases from before the frontend was hosted.
frontend_of() {
  local file=$1/deployment/server/frontend-version
  if [ -f "$file" ]; then
    echo "${image%:*}:frontend-$(tr -d '[:space:]' < "$file")"
  fi
}

read_secret() {
  aws ssm get-parameter --region "$REGION" --name "/pravi/staging/$1" --with-decryption \
    --query Parameter.Value --output text > "$root/$2.new"
  mv "$root/$2.new" "$root/$2"
}

rollback() {
  trap - ERR
  echo "Deploy of $tag failed. Last log lines:"
  compose "$release" logs --tail 30 backend || true
  if [ -n "$frontend" ]; then
    compose "$release" logs --tail 15 frontend || true
  fi
  if [ -z "$previous" ]; then
    echo "There is no previous version to return to."
  elif compose "$previous" up -d --wait --wait-timeout 120 --remove-orphans; then
    echo "Returned to $(basename "$previous")."
  else
    echo "The previous version did not start either. The intranet is DOWN."
  fi
  exit 1
}

echo "Deploying $tag"
read_secret app-env app.env
read_secret db-env db.env
source "$root/db.env"

# Releases with role scripts use restricted database users. Older ones use the owner for everything.
if [ -f "$sql/roles.sql" ]; then
  app_user=pravi_app app_password=$DB_APP_PASSWORD jobs_user=pravi_jobs jobs_password=$DB_JOBS_PASSWORD
else
  app_user=pravi_migrator app_password=$DB_MIGRATOR_PASSWORD
  jobs_user=$app_user jobs_password=$app_password
fi
frontend=$(frontend_of "$release")
cat > "$release/release.env" <<VALUES
IMAGE=$image
FRONTEND_IMAGE=$frontend
APP_DB_USER=$app_user
APP_DB_PASSWORD=$app_password
JOBS_DB_USER=$jobs_user
JOBS_DB_PASSWORD=$jobs_password
VALUES

# Downloaded before anything stops, so a missing image changes nothing.
if [ -n "$frontend" ] && ! docker image inspect "$frontend" > /dev/null 2>&1; then
  docker pull -q "$frontend"
fi

# Written by the jobs container, whose user has ID 1000.
install -d -o 1000 -m 700 "$root/state"

compose "$release" up -d --wait db
if [ -n "$previous" ]; then
  echo "Backing up the database"
  bash "$release/deployment/server/backup.sh" "before-${tag:0:12}"
fi

query -U postgres <<'SQL'
SELECT 'CREATE ROLE pravi_migrator LOGIN' WHERE to_regrole('pravi_migrator') IS NULL \gexec
ALTER DATABASE pravi_intranet OWNER TO pravi_migrator;
SQL

trap rollback ERR
# The old code may not work with the new tables, so it stops before they change.
if [ -n "$previous" ]; then
  compose "$previous" stop backend jobs
fi

if [ -f "$sql/roles.sql" ]; then
  query -U postgres < "$sql/roles.sql"
  query -U postgres <<SQL
ALTER ROLE pravi_app PASSWORD '$DB_APP_PASSWORD';
ALTER ROLE pravi_jobs PASSWORD '$DB_JOBS_PASSWORD';
SQL
fi
query -U postgres <<SQL
ALTER ROLE pravi_migrator PASSWORD '$DB_MIGRATOR_PASSWORD';
SQL

compose "$release" run --rm migrate
if [ -f "$sql/grants.sql" ]; then
  query -U pravi_migrator < "$sql/grants.sql"
fi
if [ -f "$sql/roles.sql" ]; then
  compose "$release" run --rm jobs python manage.py encrypt_existing_pii
fi

compose "$release" up -d --wait --wait-timeout 120 --remove-orphans
# Through the real address, so the certificate and proxy are checked too.
for page in api/v1/health/ ${frontend:+login}; do
  curl -fsS --retry 12 --retry-delay 5 --retry-all-errors --max-time 10 -o /dev/null \
    --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/$page"
done
trap - ERR

ln -sfn "$release" "$root/current"
echo "Running $tag at https://$DOMAIN"

# Keep this version and the previous one.
keep="$tag|$(basename "${previous:-none}")"
old_frontend=$(frontend_of "${previous:-none}")
images="$keep|${frontend##*:}|${old_frontend##*:}"
docker images "${image%:*}" --format '{{.Tag}}' | { grep -vxE "$images" || true; } | xargs -r -I{} docker rmi "${image%:*}:{}"
find "$root/releases" -mindepth 1 -maxdepth 1 -type d | { grep -vE "/($keep)$" || true; } | xargs -r rm -rf
