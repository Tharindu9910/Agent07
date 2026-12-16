#!/usr/bin/env bash
# Build one deployable folder per service in build/<name>/.
# Each gets its own copy of libs/common and a single requirements.txt
# (libs/common/requirements.txt plus the service's own). Terraform can zip
# these folders (archive_file) or build images from them.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
out="$root/build"
rm -rf "$out"
mkdir -p "$out"

bundle() {
  local src="$1" name="$2" dest="$out/$2"
  mkdir -p "$dest"
  cp -R "$src"/. "$dest"/
  cp -R "$root/libs/common" "$dest/common"
  rm -f "$dest/common/requirements.txt"
  cat "$root/libs/common/requirements.txt" "$src/requirements.txt" \
    | sed -e 's/#.*//' -e 's/[[:space:]]*$//' | grep -v '^$' | sort -u > "$dest/requirements.txt"
  find "$dest" -name __pycache__ -prune -exec rm -rf {} +
  echo "built $name"
}

while IFS= read -r req; do
  dir="$(dirname "$req")"
  rel="${dir#"$root"/}"
  name="$(echo "${rel#services/}" | tr '/' '-')"
  bundle "$dir" "$name"
done < <(find "$root/services" -name requirements.txt | sort)

bundle "$root/apps/realtime" realtime
bundle "$root/apps/whatsapp-worker" whatsapp-worker

# The database migration, run once per deploy before the services start.
mkdir -p "$out/db-migrate/scripts"
cp -R "$root/db" "$out/db-migrate/db"
cp "$root/scripts/migrate.py" "$root/scripts/db_maintenance.py" "$out/db-migrate/scripts/"
grep '^psycopg\[' "$root/libs/common/requirements.txt" > "$out/db-migrate/requirements.txt"
echo "built db-migrate"
