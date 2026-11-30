#!/bin/sh
# End-to-end backup and recovery demonstration on a DISPOSABLE copy:
# its own Compose project, container, volume, random passwords and test
# keys. Never touches the real document-storage-db or docstore-pgdata.
#
#   scripts/db/demo_recovery.sh [evidence-output.json]
#
# Steps: start + migrate + seed two users -> recreate the db container
# (data must survive) -> backup -> write one record after the backup ->
# stop the source -> restore into a new disposable db -> verify data,
# isolation and approval replay through the API -> prove unsafe restores are
# refused -> write evidence -> remove everything it created.
. "$(dirname "$0")/lib.sh"
evidence_out=${1:-docs/evidence/phase3-db-recovery.json}

export COMPOSE_PROJECT_NAME=docstore-recovery-demo
export DB_CONTAINER_NAME=docstore-recovery-demo-db
export DB_VOLUME_NAME=docstore-recovery-demo-pgdata
if docker volume inspect "$DB_VOLUME_NAME" > /dev/null 2>&1; then
  die "$DB_VOLUME_NAME already exists; remove it (docker volume rm $DB_VOLUME_NAME) before a new demo"
fi

WORK=$(mktemp -d)
export DB_ENV_FILE=$WORK/db.env DB_BACKUP_DIR=$WORK/backups DB_BACKUP_RECIPIENTS=$WORK/recipients.txt
mkdir -p "$DB_BACKUP_DIR"
target=""
cleanup() {
  [ -n "$target" ] && scripts/db/cleanup_restore.sh "$target" > /dev/null 2>&1 || true
  compose down --volumes --remove-orphans > /dev/null 2>&1 || true
  rm -rf "${WORK:?}"
}
trap cleanup EXIT INT TERM

pw() { head -c 18 /dev/urandom | base64 | tr -d '/+='; }
cat > "$DB_ENV_FILE" <<EOF
POSTGRES_USER=postgres
POSTGRES_PASSWORD=$(pw)
DOCSTORE_DB=docstore
DOCSTORE_OWNER_PASSWORD=$(pw)
DOCSTORE_APP_PASSWORD=$(pw)
DOCSTORE_AGENT_PASSWORD=$(pw)
EOF
chmod 600 "$DB_ENV_FILE"
app_url() { printf 'postgresql+psycopg://docstore_app:%s@db:5432/docstore' "$(db_env DOCSTORE_APP_PASSWORD)"; }
recovery() { DATABASE_URL=$(app_url) compose run --rm --no-deps -T -e DATABASE_URL -e DOCSTORE_ALLOW_SYNTHETIC_SEED=1 api python -m app.db.recovery "$@"; }
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

say "== 1. start, migrate, seed (synthetic, two users)"
compose build -q api
scripts/db/start.sh
scripts/db/migrate.sh
recovery seed > "$WORK/expected.json"
scripts/db/health.sh

say "== 2. recreate the database container; data must survive"
compose up -d --force-recreate db > /dev/null 2>&1
wait_healthy "$DB_CONTAINER_NAME" 90
recovery snapshot > "$WORK/after-recreate.json"
if cmp -s "$WORK/expected.json" "$WORK/after-recreate.json"; then survived=true; else survived=false; fi
say "data_survived_container_recreate=$survived"

say "== 3. backup"
docker run --rm --entrypoint age-keygen document-storage-db-tools:17.12 > "$WORK/identity" 2>/dev/null \
  || { compose --profile tools build -q db-tools; docker run --rm --entrypoint age-keygen document-storage-db-tools:17.12 > "$WORK/identity" 2>/dev/null; }
chmod 600 "$WORK/identity"
grep '^# public key:' "$WORK/identity" | sed 's/^# public key: //' > "$DB_BACKUP_RECIPIENTS"
backup_started=$(now)
backup_line=$(scripts/db/backup.sh | grep '^backup_ok')
say "$backup_line"
backup_id=$(printf '%s' "$backup_line" | sed 's/.*id=\([^ ]*\).*/\1/')
manifest=$DB_BACKUP_DIR/$backup_id.manifest.json
field() { sed -n "s/.*\"$1\": \"\{0,1\}\([^\",]*\)\"\{0,1\},\{0,1\}$/\1/p" "$manifest" | head -n1; }

say "== 4. a record written after the backup (will be lost by a restore)"
marker=$(recovery write-marker | tail -n1)
marker_at=$(now)
say "post_backup_workflow=$marker"

say "== 5. failure: stop the source database"
failure_at=$(date +%s)
compose stop db > /dev/null

say "== 6. refused restores (nothing may be overwritten)"
refusals=""
refuse() {
  name=$1; shift
  if out=$("$@" 2>&1); then refusals="$refusals\"$name\": false, "; say "NOT REFUSED: $name"; else
    reason=$(printf '%s' "$out" | grep -o 'restore_refused reason=[a-z_0-9-]*' | head -n1)
    refusals="$refusals\"$name\": true, "; say "refused $name: $reason"; fi
}
docker run --rm --entrypoint age-keygen document-storage-db-tools:17.12 > "$WORK/wrong-identity" 2>/dev/null
tools_restore() {
  docker run --rm --env-file "$DB_ENV_FILE" -e RESTORE_PGHOST="$1" -e SOURCE_PGHOST=db \
    -v "$DB_BACKUP_DIR:/backups:ro" -v "$2:/run/restore/identity:ro" \
    --entrypoint sh document-storage-db-tools:17.12 \
    -c 'RESTORE_OWNER_PASSWORD="$DOCSTORE_OWNER_PASSWORD" exec /usr/local/bin/docstore-db/restore.sh "$0"' "$3"
}
refuse target_is_source tools_restore db "$WORK/identity" "$backup_id"
refuse target_not_disposable tools_restore some-other-db "$WORK/identity" "$backup_id"
refuse wrong_decryption_key tools_restore docstore-restore-x "$WORK/wrong-identity" "$backup_id"
cp "$DB_BACKUP_DIR/$backup_id.dump.age" "$WORK/original.age"
printf 'x' >> "$DB_BACKUP_DIR/$backup_id.dump.age"
refuse corrupted_artifact tools_restore docstore-restore-x "$WORK/identity" "$backup_id"
cp "$WORK/original.age" "$DB_BACKUP_DIR/$backup_id.dump.age"
refuse unknown_backup tools_restore docstore-restore-x "$WORK/identity" docstore-20000101T000000Z-00000000

say "== 7. restore into a new disposable database"
restore_out=$(scripts/db/restore.sh "$backup_id" "$WORK/identity")
say "$restore_out"
target=$(printf '%s' "$restore_out" | sed -n 's/^restore_target=\([^ ]*\).*/\1/p')
restore_seconds=$(printf '%s' "$restore_out" | sed -n 's/.*restore_seconds=\([0-9]*\).*/\1/p')

say "== 8. verify restored data through the API code"
verify_json=$(scripts/db/verify_restore.sh "$target" "$WORK/expected.json" | sed -n '/^{/,/^}/p')
printf '%s\n' "$verify_json"
recovered_at=$(date +%s)
DATABASE_URL="postgresql+psycopg://docstore_app:$(db_env DOCSTORE_APP_PASSWORD)@$target:5432/docstore"
export DATABASE_URL
marker_count=$(docker run --rm --network "$target-net" -e DATABASE_URL --entrypoint python "$(compose config --images | grep api | head -n1)" \
  -c "import os,sqlalchemy as s;e=s.create_engine(os.environ['DATABASE_URL']);print(e.connect().execute(s.text(\"select count(*) from workflows where idempotency_key='written-after-backup'\")).scalar())")
passed=$(printf '%s' "$verify_json" | grep -o '"passed": [a-z]*' | awk '{print $2}')
backup_was_unchanged=$(cmp -s "$WORK/original.age" "$DB_BACKUP_DIR/$backup_id.dump.age" && echo true || echo false)

snapshot_epoch=$(date -u -d "$(field snapshot_started_at_utc)" +%s 2>/dev/null || date -u -j -f %Y-%m-%dT%H:%M:%SZ "$(field snapshot_started_at_utc)" +%s)
marker_epoch=$(date -u -d "$marker_at" +%s 2>/dev/null || date -u -j -f %Y-%m-%dT%H:%M:%SZ "$marker_at" +%s)

mkdir -p "$(dirname "$evidence_out")"
cat > "$evidence_out" <<EOF
{
  "scenario": "disposable_postgresql_backup_restore",
  "status": "$( [ "$passed" = true ] && [ "$survived" = true ] && [ "$marker_count" = 0 ] && echo passed || echo failed )",
  "tested_commit": "$(git rev-parse --short HEAD)",
  "environment": "local Docker $(docker version --format '{{.Server.Version}}') on $(uname -sm); disposable Compose project $COMPOSE_PROJECT_NAME",
  "postgres_version": "$(field postgres_server_version)",
  "schema_revision": "$(field schema_revision)",
  "backup_id": "$backup_id",
  "backup_started_at_utc": "$backup_started",
  "backup_snapshot_at_utc": "$(field snapshot_started_at_utc)",
  "backup_completed_at_utc": "$(field completed_at_utc)",
  "backup_size_bytes": $(field artifact_size_bytes),
  "stored_artifact_sha256": "$(field artifact_sha256)",
  "encryption": "age X25519 (test key generated for this run, then deleted)",
  "synthetic_user_count": 2,
  "dataset_description": "2 users; 6 workflows (completed with consumed approval and tracked meeting, awaiting approval x2, rejected, expired, readiness); rows per table in expected snapshot",
  "restore_duration_seconds": ${restore_seconds:-null},
  "recovery_through_verification_seconds": $((recovered_at - failure_at)),
  "recovery_timer_starts_at": "source database stopped (simulated failure)",
  "estimated_data_loss_window_seconds": $((marker_epoch - snapshot_epoch)),
  "post_backup_record_absent_after_restore": $( [ "$marker_count" = 0 ] && echo true || echo false ),
  "data_survived_container_recreate": $survived,
  "backup_artifact_unchanged_by_restore": $backup_was_unchanged,
  "refused_unsafe_restores": { ${refusals%, } },
  "checks": $verify_json,
  "registry_or_cloud_used": false,
  "off_host_backup_verified": false,
  "independent_operator_rehearsal": null,
  "cleanup_verified": null,
  "limitations": [
    "Local Docker on a laptop, not the 1 GB OCI VM; timings are for this small synthetic dataset",
    "Backup stored in a local temporary directory, not off-host",
    "External actions are simulated in memory; reconciliation of real Dropbox/Calendar/Trello writes is procedural (docs/runbooks/DATABASE-RECOVERY.md)",
    "Provider credentials are not in this database yet (connection store is in memory, HW3-08); their encryption after restore is not tested here",
    "No independent operator rehearsal yet"
  ]
}
EOF

say "== 9. cleanup"
scripts/db/cleanup_restore.sh "$target"
target=""
compose down --volumes --remove-orphans > /dev/null 2>&1
left=$(docker ps -a --filter "name=docstore-recovery-demo" --filter "name=docstore-restore-" -q | wc -l | tr -d ' ')
vols=$(docker volume ls -q --filter "name=docstore-recovery-demo" --filter "name=docstore-restore-" | wc -l | tr -d ' ')
cleaned=$( [ "$left" = 0 ] && [ "$vols" = 0 ] && echo true || echo false )
sed -i.bak "s/\"cleanup_verified\": null/\"cleanup_verified\": $cleaned/" "$evidence_out" && rm -f "$evidence_out.bak"
say "demo_finished evidence=$evidence_out cleanup_verified=$cleaned"
