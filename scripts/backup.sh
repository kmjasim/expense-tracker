#!/usr/bin/env bash
set -euo pipefail
umask 077
: "${PGDATABASE:?Set PGDATABASE and PostgreSQL connection settings for the source}"
: "${BACKUP_DIR:?Choose a private directory outside the project}"
mkdir -p "$BACKUP_DIR"
target=$(mktemp "$BACKUP_DIR/expense-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")
trap 'rm -f "$target"' EXIT
pg_dump --no-owner --no-acl --format=custom --file="$target"
pg_restore --list "$target" >/dev/null
mv "$target" "$target.dump"
printf 'Archive created at %s.dump\n' "$target"
