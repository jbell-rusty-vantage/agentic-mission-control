#!/bin/sh
# Temporal's schema on temporal-store, run by `./dev up` in the admin-tools image of the temporal
# service's version, before the temporal service starts (02, 7.4). `create` and `setup-schema` pass
# on a store that holds the schema already; any failure of theirs but "already exists" stops here.
set -eu

: "${POSTGRES_SEEDS:?POSTGRES_SEEDS is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"

if ! nc -z -w 10 "${POSTGRES_SEEDS}" "${DB_PORT:-5432}"; then
  echo "the store ${POSTGRES_SEEDS} did not answer on port ${DB_PORT:-5432} within 10 seconds" >&2
  exit 1
fi

# Run a step; a failure that says "already exists" is the state it would make, any other stops.
run_step() {
  if output=$("$@" 2>&1); then
    return 0
  fi
  case "$output" in
    *"already exists"*) return 0 ;;
  esac
  printf '%s\n' "$output" >&2
  return 1
}

for db in temporal temporal_visibility; do
  case "$db" in
    temporal) dir=/etc/temporal/schema/postgresql/v12/temporal/versioned ;;
    *) dir=/etc/temporal/schema/postgresql/v12/visibility/versioned ;;
  esac
  tool="temporal-sql-tool --plugin postgres12 --ep ${POSTGRES_SEEDS} -u ${POSTGRES_USER} -p ${DB_PORT:-5432} --db $db"
  # shellcheck disable=SC2086 # $tool is the command and its arguments, split on purpose
  run_step $tool create
  # shellcheck disable=SC2086
  run_step $tool setup-schema -v 0.0
  # shellcheck disable=SC2086
  $tool update-schema -d "$dir"
done
