#!/bin/sh
# Temporal's schema on temporal-store, run by `./dev up` in temporalio/admin-tools:1.31.0 before the
# temporal service starts (02, 7.4). Each step is skipped when its database already holds the schema.
set -eu

: "${POSTGRES_SEEDS:?POSTGRES_SEEDS is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"

nc -z -w 10 "${POSTGRES_SEEDS}" "${DB_PORT:-5432}"

for db in temporal temporal_visibility; do
  case "$db" in
    temporal) dir=/etc/temporal/schema/postgresql/v12/temporal/versioned ;;
    *) dir=/etc/temporal/schema/postgresql/v12/visibility/versioned ;;
  esac
  tool="temporal-sql-tool --plugin postgres12 --ep ${POSTGRES_SEEDS} -u ${POSTGRES_USER} -p ${DB_PORT:-5432} --db $db"
  $tool create 2>/dev/null || true
  $tool setup-schema -v 0.0 2>/dev/null || true
  $tool update-schema -d "$dir"
done
