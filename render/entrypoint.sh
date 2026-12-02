#!/bin/sh
# Render mounts the persistent disk as root after the image is built.
# Make that directory writable, then run the console as the app user.
set -eu

db_path="${PORTAL_DB:-/var/data/portal.db}"
db_dir=$(dirname "$db_path")
mkdir -p "$db_dir" "$db_dir/jetpack"

echo "CloudSync database: $db_path"
if [ -f "$db_path" ]; then
    echo "Existing database found on the persistent disk. Keeping it."
else
    echo "No database file on the persistent disk yet. Setup will create one."
fi

if command -v terraform >/dev/null 2>&1; then
    echo "Terraform CLI: $(terraform version | head -n 1)"
else
    echo "WARNING: Terraform CLI is missing from this image."
fi

if [ "$(id -u)" = "0" ]; then
    chown -R app:app "$db_dir"
    exec runuser -u app -- "$@"
fi

exec "$@"
