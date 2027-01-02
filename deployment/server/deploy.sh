#!/usr/bin/env bash
# Runs on the server as root: deploy.sh <image>. Started by the deploy document in deployment/aws.
# The new version starts beside the old one, and the proxy moves to it once it answers. Nobody notices the change.
# Only a database change that the old version may not survive needs a pause: see apps/common/db/release.py.
# If the new version does not become healthy, the old one simply stays.
# Database changes are not undone; the backup taken first is the way back.
set -Eeuo pipefail
umask 077
export COMPOSE_PROGRESS=quiet

image=$1
tag=${image##*:}
root=/opt/pravi
release=$root/releases/$tag
sql=$release/deployment/sql
proxy=$root/proxy
new_backend='' new_frontend=''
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

# Containers of one service. The database and the proxy are never replaced by a normal release.
containers() {
  docker ps -aq --no-trunc --filter label=com.docker.compose.project=pravi --filter "label=com.docker.compose.service=$1" "${@:2}"
}

# Creates a second container of a service from the new version, without starting it. Its ID goes into the variable $2.
create_beside() {
  local service=$1 before after count
  before=$(containers "$service" | sort)
  count=$(grep -c . <<< "$before" || true)
  compose "$release" create --no-recreate --scale "$service=$((count + 1))" "$service"
  after=$(containers "$service" | sort)
  printf -v "$2" '%s' "$(comm -13 <(echo "$before") <(echo "$after"))"
  [[ "${!2}" =~ ^[0-9a-f]{64}$ ]]
}

wait_healthy() {
  local state
  for _ in $(seq 120); do
    state=$(docker inspect -f '{{.State.Status}} {{.State.Health.Status}}' "$1")
    case $state in
      "running healthy") return 0 ;;
      exited*|dead*|*unhealthy) break ;;
    esac
    sleep 1
  done
  echo "A new container is not healthy: $state"
  return 1
}

name_of() {
  docker inspect -f '{{slice .Name 1}}' "$1"
}

# Names the containers that get the visitors. The proxy reads the file again without closing a connection.
point_proxy_to() {
  sed -e "s/BACKEND_NAME/$(name_of "$1")/" -e "s/FRONTEND_NAME/$(name_of "$2")/" \
    "$release/deployment/server/Caddyfile" > "$proxy/Caddyfile.new"
  mv "$proxy/Caddyfile.new" "$proxy/Caddyfile"
}

# Tries again, because a proxy that was just started does not listen at once.
reload_proxy() {
  for _ in $(seq 15); do
    if compose "$release" exec -T proxy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile; then return 0; fi
    sleep 1
  done
  return 1
}

rollback() {
  trap - ERR
  # A command inside $( ) failed. The script itself notices that next.
  if [ "$BASH_SUBSHELL" -gt 0 ]; then exit 1; fi
  set +e
  echo "Deploy of $tag failed. Last log lines:"
  for id in $new_backend $new_frontend; do
    docker logs --tail 30 "$id" 2>&1
  done
  if [ -z "$old_backend" ]; then
    echo "There is no previous version to return to."
    exit 1
  fi
  # shellcheck disable=SC2086 # One or more IDs.
  docker start $old_backend $old_frontend > /dev/null
  if [ -f "$proxy/Caddyfile.old" ]; then
    mv "$proxy/Caddyfile.old" "$proxy/Caddyfile"
    reload_proxy
  else
    compose "$previous" up -d --no-deps proxy
  fi
  compose "$previous" up -d --no-deps jobs
  # shellcheck disable=SC2086
  docker rm -f $new_backend $new_frontend > /dev/null
  if curl -fsS --retry 12 --retry-delay 5 --retry-all-errors --max-time 10 -o /dev/null \
      --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/api/v1/health/"; then
    echo "$(basename "$previous") is still running."
  else
    echo "The previous version does not answer either. The intranet is DOWN."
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
install -d "$proxy"

# Left over from a deploy that was cut off.
for service in backend frontend; do
  containers "$service" --filter status=created | xargs -r docker rm > /dev/null
done
old_backend=$(containers backend --filter status=running)
old_frontend=$(containers frontend --filter status=running)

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

mode=$(compose "$release" run --rm -T migrate python manage.py release_mode)
create_beside backend new_backend
create_beside frontend new_frontend
# Two versions of the jobs would do the same work twice.
if [ -n "$previous" ]; then
  compose "$previous" stop jobs
fi
if [ -n "$old_backend" ] && [ "${mode%%$'\n'*}" != live ]; then
  echo "The site pauses, because the running version may not work with this database change:"
  echo "${mode#*$'\n'}"
  # shellcheck disable=SC2086
  docker stop -t 40 $old_backend > /dev/null
fi

compose "$release" run --rm migrate
if [ -f "$sql/grants.sql" ]; then
  query -U pravi_migrator < "$sql/grants.sql"
fi
if [ -f "$sql/roles.sql" ]; then
  compose "$release" run --rm jobs python manage.py encrypt_existing_pii
fi

docker start "$new_backend" "$new_frontend" > /dev/null
wait_healthy "$new_backend"
wait_healthy "$new_frontend"

if [ -f "$proxy/Caddyfile" ]; then
  cp "$proxy/Caddyfile" "$proxy/Caddyfile.old"
fi
point_proxy_to "$new_backend" "$new_frontend"
# Replaces the proxy only when its own settings changed, which is the one thing visitors can notice for a second.
compose "$release" up -d --no-deps proxy
reload_proxy
# Through the real address, so the certificate and proxy are checked too.
for page in api/v1/health/ login; do
  curl -fsS --retry 12 --retry-delay 5 --retry-all-errors --max-time 10 -o /dev/null \
    --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/$page"
done
compose "$release" up -d --no-deps jobs
trap - ERR

ln -sfn "$release" "$root/current"
rm -f "$proxy/Caddyfile.old"
# The old version finishes what it is doing. Nobody new is sent there.
if [ -n "$old_backend$old_frontend" ]; then
  # shellcheck disable=SC2086
  docker stop -t 40 $old_backend $old_frontend > /dev/null
  # shellcheck disable=SC2086
  docker rm $old_backend $old_frontend > /dev/null
fi
echo "Running $tag at https://$DOMAIN"

# Keep this version and the previous one.
keep="$tag|$(basename "${previous:-none}")"
old_frontend=$(frontend_of "${previous:-none}")
images="$keep|${frontend##*:}|${old_frontend##*:}"
docker images "${image%:*}" --format '{{.Tag}}' | { grep -vxE "$images|<none>" || true; } | xargs -r -I{} docker rmi "${image%:*}:{}"
# Deploying a version again leaves its earlier image without a name.
docker image prune -f > /dev/null
find "$root/releases" -mindepth 1 -maxdepth 1 -type d | { grep -vE "/($keep)$" || true; } | xargs -r rm -rf
