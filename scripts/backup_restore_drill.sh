#!/usr/bin/env bash
# Backup/restore drill.
#
# Dumps the source database with pg_dump, restores it into a brand-new database,
# and verifies that every application table and the Alembic revision match.
#
#   PGPASSWORD=postgres ./scripts/backup_restore_drill.sh
#
# Override endpoints with libpq URLs (not SQLAlchemy URLs):
#   HOCWACHT_DRILL_SOURCE_URL=postgresql://postgres:postgres@localhost:5432/hocwacht
#   HOCWACHT_DRILL_DATABASE=hocwacht_restore_check
set -euo pipefail

SOURCE_URL="${HOCWACHT_DRILL_SOURCE_URL:-postgresql://postgres:postgres@localhost:5432/hocwacht}"
RESTORE_DB="${HOCWACHT_DRILL_DATABASE:-hocwacht_restore_check}"
DUMP_FILE="${HOCWACHT_DRILL_DUMP:-/tmp/hocwacht-backup-$(date +%Y%m%d-%H%M%S).dump}"
ADMIN_URL="${SOURCE_URL%/*}/postgres"
RESTORE_URL="${SOURCE_URL%/*}/${RESTORE_DB}"

TABLES=(
  organizations
  users
  api_keys
  sources
  destinations
  routing_rules
  events
  deliveries
  delivery_attempts
  dead_letter_entries
  outbox_events
  replay_requests
  audit_logs
)

cleanup() {
  psql "$ADMIN_URL" -v ON_ERROR_STOP=1 -q \
    -c "DROP DATABASE IF EXISTS \"${RESTORE_DB}\" WITH (FORCE);" >/dev/null
}
trap cleanup EXIT

echo "==> Source:  ${SOURCE_URL}"
echo "==> Restore: ${RESTORE_DB}"
echo "==> Dump:    ${DUMP_FILE}"

echo "==> Creating an empty restore database"
cleanup
psql "$ADMIN_URL" -v ON_ERROR_STOP=1 -q \
  -c "CREATE DATABASE \"${RESTORE_DB}\";"

echo "==> Dumping the source database"
pg_dump "$SOURCE_URL" --format=custom --no-owner --no-privileges --file="$DUMP_FILE"

echo "==> Restoring into the fresh database"
pg_restore --dbname="$RESTORE_URL" --no-owner --no-privileges "$DUMP_FILE"

echo "==> Verifying row counts"
failed=0
for table in "${TABLES[@]}"; do
  source_count=$(psql "$SOURCE_URL" -tAc "SELECT count(*) FROM ${table};" | tr -d '[:space:]')
  restore_count=$(psql "$RESTORE_URL" -tAc "SELECT count(*) FROM ${table};" | tr -d '[:space:]')
  if [[ "$source_count" == "$restore_count" ]]; then
    printf '  ok   %-24s %s\n' "$table" "$source_count"
  else
    printf '  FAIL %-24s source=%s restore=%s\n' "$table" "$source_count" "$restore_count"
    failed=1
  fi
done

source_revision=$(psql "$SOURCE_URL" -tAc "SELECT version_num FROM alembic_version;" | tr -d '[:space:]')
restore_revision=$(psql "$RESTORE_URL" -tAc "SELECT version_num FROM alembic_version;" | tr -d '[:space:]')
if [[ "$source_revision" == "$restore_revision" ]]; then
  echo "  ok   alembic revision          ${source_revision}"
else
  echo "  FAIL alembic revision          source=${source_revision} restore=${restore_revision}"
  failed=1
fi

if [[ "$failed" -ne 0 ]]; then
  echo "Backup/restore drill FAILED" >&2
  exit 1
fi

echo "Backup/restore drill passed. Dump retained at ${DUMP_FILE}"
