#!/usr/bin/env bash
# HOME GENIES — back up LOCAL development/test MongoDB databases, one archive per database, and VERIFY each one
# (owner work order 2026-12-15, Phase 4 safeguards 1-2).
#
#   bash backend/scripts/local_db_backup.sh <container> [db ...]     # no db names = every database in that container
#
# For each database: mongodump (gzip archive, written OUTSIDE the repository), sha256, per-collection document counts, then a
# trial restore into a scratch database "zz_verify_<name>" in the same container, whose counts must match the source exactly;
# the scratch database is dropped afterwards. A manifest JSON is written next to each archive (used by legacy_mlm_cleanup.py
# to prove a verified backup exists before anything is changed).
#
# SAFETY: only Docker containers on this machine are accepted (never a connection string), and only containers whose MongoDB is
# not reachable from outside this computer (no port, or a port bound to 127.0.0.1). Production (Atlas) is never touched.
set -euo pipefail
C="${1:?container name, e.g. hg-test-mongo or hg-mongo}"; shift || true
STAMP="$(date +%Y-%m-%d_%H%M%S)"
OUT="${HG_BACKUP_DIR:-$HOME/home-genies-backups}/$STAMP/$C"
docker inspect "$C" >/dev/null 2>&1 || { echo "No local container named $C"; exit 1; }
BIND="$(docker inspect "$C" --format '{{range $p, $b := .NetworkSettings.Ports}}{{range $b}}{{.HostIp}} {{end}}{{end}}')"
for ip in $BIND; do
  [[ "$ip" == "127.0.0.1" ]] || { echo "refusing: $C publishes MongoDB on $ip (only unpublished or 127.0.0.1 containers are local-only)"; exit 1; }
done
mkdir -p "$OUT" && chmod 700 "$(dirname "$OUT")" "$OUT"
if [ "$#" -eq 0 ]; then
  mapfile -t DBS < <(docker exec "$C" mongosh --quiet --eval \
    'db.adminCommand({listDatabases:1}).databases.map(d=>d.name).filter(n=>!["admin","config","local"].includes(n) && !n.startsWith("zz_verify_")).forEach(n=>print(n))')
else
  DBS=("$@")
fi
COUNTS_JS='const d=db.getSiblingDB(process.env.DBN); const o={}; d.getCollectionNames().sort().forEach(c=>o[c]=d[c].countDocuments({})); print(JSON.stringify(o))'
ok=0; bad=0
for D in "${DBS[@]}"; do
  F="$OUT/$D.archive.gz"
  docker exec "$C" mongodump --quiet --db "$D" --archive --gzip > "$F"
  chmod 600 "$F"
  SRC="$(docker exec -e DBN="$D" "$C" mongosh --quiet --eval "$COUNTS_JS")"
  V="zz_verify_${D:0:40}"
  docker exec "$C" mongosh --quiet --eval "db.getSiblingDB('$V').dropDatabase()" >/dev/null
  docker exec -i "$C" mongorestore --quiet --archive --gzip --nsFrom "$D.*" --nsTo "$V.*" < "$F"
  RST="$(docker exec -e DBN="$V" "$C" mongosh --quiet --eval "$COUNTS_JS")"
  docker exec "$C" mongosh --quiet --eval "db.getSiblingDB('$V').dropDatabase()" >/dev/null
  SHA="$(sha256sum "$F" | cut -d' ' -f1)"
  if [ "$SRC" == "$RST" ]; then VERIFIED=true; ok=$((ok+1)); else VERIFIED=false; bad=$((bad+1)); fi
  printf '{"container":"%s","database":"%s","archive":"%s","sha256":"%s","bytes":%s,"created_at":"%s","verified_restore":%s,"counts":%s,"restored_counts":%s}\n' \
    "$C" "$D" "$F" "$SHA" "$(stat -c %s "$F")" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$VERIFIED" "$SRC" "$RST" > "$OUT/$D.manifest.json"
  chmod 600 "$OUT/$D.manifest.json"
  printf '%-48s %-8s %s\n' "$D" "$([ "$VERIFIED" == true ] && echo verified || echo MISMATCH)" "$(stat -c %s "$F") bytes"
done
echo "backups: $OUT   verified: $ok   failed: $bad"
[ "$bad" -eq 0 ]
