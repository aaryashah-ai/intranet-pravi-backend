#!/usr/bin/env bash
# Copies the database to S3: backup.sh <label>. Runs every night and before each deploy.
set -euo pipefail
source /opt/pravi/server.env

file=$(mktemp /opt/pravi/backup.XXXXXX)
trap 'rm -f "$file"' EXIT
docker exec pravi-db-1 pg_dump -U postgres -Fc pravi_intranet > "$file"
aws s3 cp --only-show-errors "$file" "s3://$BUCKET/backups/$(date -u +%Y-%m-%dT%H%M%SZ)-$1.dump"
