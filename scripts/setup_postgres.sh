#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$PROJECT_ROOT/.env"
MIGRATION_ENV_FILE="$PROJECT_ROOT/.env.migrations"
DATABASE_NAME="dnd_map_app"
OWNER_ROLE="dnd_map_app_owner"
RUNTIME_ROLE="dnd_map_app_runtime"
LOGIN_ROLE="dnd_map_app_login"

fail() {
    printf 'Error: %s\n' "$1" >&2
    exit 1
}

for required_command in sudo psql createdb python3; do
    command -v "$required_command" >/dev/null 2>&1 || fail "Required command not found: $required_command"
done

if [[ -x "$PROJECT_ROOT/venv/bin/alembic" ]]; then
    ALEMBIC="$PROJECT_ROOT/venv/bin/alembic"
elif [[ -x "$PROJECT_ROOT/.venv/bin/alembic" ]]; then
    ALEMBIC="$PROJECT_ROOT/.venv/bin/alembic"
elif command -v alembic >/dev/null 2>&1; then
    ALEMBIC="$(command -v alembic)"
else
    fail "Alembic not found. Activate the project environment or install the project requirements."
fi

if [[ ! -f "$ENV_FILE" ]]; then
    [[ -f "$PROJECT_ROOT/.env.example" ]] || fail ".env and .env.example are both missing"
    cp "$PROJECT_ROOT/.env.example" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    printf 'Created .env from .env.example.\n'
fi

sudo -v || fail "Could not get sudo access to the local postgres account"
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d postgres -Atqc 'SELECT 1' >/dev/null \
    || fail "Could not connect to PostgreSQL as the postgres system user. Is the service running?"

DATABASE_OWNER="$(sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d postgres -Atqc \
    "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '$DATABASE_NAME'")"

if [[ -n "$DATABASE_OWNER" && "$DATABASE_OWNER" != "$OWNER_ROLE" ]]; then
    fail "Database $DATABASE_NAME already exists and is owned by $DATABASE_OWNER, not $OWNER_ROLE. No database changes were made."
fi

if [[ -n "$DATABASE_OWNER" ]]; then
    printf 'Database %s already exists. This keeps its data, but rotates the app and migration passwords and applies pending migrations.\n' "$DATABASE_NAME"
    read -r -p 'Continue? [y/N] ' answer
    [[ "$answer" =~ ^[Yy]$ ]] || exit 0
fi

OWNER_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
RUNTIME_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"

sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d postgres <<SQL
DO \$roles\$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$OWNER_ROLE') THEN
        CREATE ROLE $OWNER_ROLE LOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$RUNTIME_ROLE') THEN
        CREATE ROLE $RUNTIME_ROLE NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$LOGIN_ROLE') THEN
        CREATE ROLE $LOGIN_ROLE LOGIN NOINHERIT;
    END IF;
END
\$roles\$;

ALTER ROLE $OWNER_ROLE WITH LOGIN PASSWORD '$OWNER_PASSWORD';
ALTER ROLE $RUNTIME_ROLE WITH NOLOGIN;
ALTER ROLE $LOGIN_ROLE WITH LOGIN NOINHERIT PASSWORD '$RUNTIME_PASSWORD';
GRANT $RUNTIME_ROLE TO $LOGIN_ROLE;
SQL

if [[ -z "$DATABASE_OWNER" ]]; then
    sudo -u postgres createdb --owner="$OWNER_ROLE" "$DATABASE_NAME"
fi

APP_DATABASE_URL="postgresql+psycopg://$LOGIN_ROLE:$RUNTIME_PASSWORD@localhost:5432/$DATABASE_NAME"
MIGRATION_DATABASE_URL="postgresql+psycopg://$OWNER_ROLE:$OWNER_PASSWORD@localhost:5432/$DATABASE_NAME"

if ! PGPASSWORD="$RUNTIME_PASSWORD" psql -X -h localhost -U "$LOGIN_ROLE" -d "$DATABASE_NAME" \
    -v ON_ERROR_STOP=1 -Atqc 'SELECT 1' >/dev/null; then
    fail "Could not connect using the new app login. Check PostgreSQL's localhost password-authentication configuration."
fi

DATABASE_URL="$APP_DATABASE_URL" ENV_FILE="$ENV_FILE" python3 - <<'PY'
import os
import re
import tempfile

env_path = os.environ["ENV_FILE"]
database_url = os.environ["DATABASE_URL"]
with open(env_path, encoding="utf-8") as env_file:
    lines = env_file.readlines()

assignment = re.compile(r"^\s*(?:export\s+)?DATABASE_URL\s*=")
updated_lines = []
replaced = False
for line in lines:
    if assignment.match(line):
        if not replaced:
            updated_lines.append(f"DATABASE_URL={database_url}\n")
            replaced = True
    else:
        updated_lines.append(line)

if not replaced:
    if updated_lines and not updated_lines[-1].endswith("\n"):
        updated_lines[-1] += "\n"
    updated_lines.append(f"DATABASE_URL={database_url}\n")

directory = os.path.dirname(env_path)
file_descriptor, temporary_path = tempfile.mkstemp(prefix=".env.", dir=directory, text=True)
try:
    os.fchmod(file_descriptor, 0o600)
    with os.fdopen(file_descriptor, "w", encoding="utf-8") as env_file:
        env_file.writelines(updated_lines)
    os.replace(temporary_path, env_path)
except BaseException:
    try:
        os.unlink(temporary_path)
    except FileNotFoundError:
        pass
    raise
PY

MIGRATION_DATABASE_URL="$MIGRATION_DATABASE_URL" MIGRATION_ENV_FILE="$MIGRATION_ENV_FILE" python3 - <<'PY'
import os
import tempfile

env_path = os.environ["MIGRATION_ENV_FILE"]
database_url = os.environ["MIGRATION_DATABASE_URL"]
directory = os.path.dirname(env_path)
file_descriptor, temporary_path = tempfile.mkstemp(prefix=".env.migrations.", dir=directory, text=True)
try:
    os.fchmod(file_descriptor, 0o600)
    with os.fdopen(file_descriptor, "w", encoding="utf-8") as env_file:
        env_file.write(f"MIGRATION_DATABASE_URL={database_url}\n")
    os.replace(temporary_path, env_path)
except BaseException:
    try:
        os.unlink(temporary_path)
    except FileNotFoundError:
        pass
    raise
PY

if ! MIGRATION_DATABASE_URL="$MIGRATION_DATABASE_URL" "$ALEMBIC" \
    -c "$PROJECT_ROOT/migrations/alembic.ini" upgrade head; then
    fail "Alembic failed. The app URL was saved to .env; inspect the migration error and rerun the setup script after fixing it."
fi

unset OWNER_PASSWORD RUNTIME_PASSWORD APP_DATABASE_URL MIGRATION_DATABASE_URL
printf '\nDatabase setup complete. The runtime URL is in .env and the migration URL is in .env.migrations.\n'