# Nat20MapNotes

Way to present and store information for any map (places of interest, NPCs, story threads, etc.) using interactive PDF rendering, PostgreSQL persistence, and role-based access control.

---

## Features

- **Interactive Map Viewer**: Renders PDF maps with PDF.js and supports image maps. Game Masters can place and reposition numbered markers.
- **Map Assets**: Upload PDF, JPG/JPEG, PNG, WebP, or sanitized SVG map files. Marker overlays work for both PDF and image maps.
- **Per-Location Notes**: Keep formatted general notes and interactive checklists alongside public location descriptions; GM-only secrets remain separate.
- **Map Viewer Controls**: Resize the sidebar and drag pins to reposition them before saving marker updates.
- **Map Publishing**: Newly uploaded maps remain hidden from players until a Game Master saves at least one marker.
- **Location Database**: Displays and edits location lore, descriptions, and notes stored in PostgreSQL with SQLAlchemy and Alembic migrations.
- **Dual-Role Authentication Flow**:
  - 🛡️ **Game Master**: Full access to inspect markers, edit public lore, and manage confidential **DM Notes / Secrets**.
  - ⚔️ **Player**: Explore the village, inspect markers, and edit public names and descriptions. DM Notes are completely hidden from players and protected against overwriting.
- **Protected Map Asset Serving**: Map files are served through authenticated endpoints; players cannot fetch a map until it is available to them.
- **Werkzeug Security**: Password hashes stored securely in `.env` using Werkzeug cryptographic hashing (`check_password_hash`).

---

## Quick Start

### 1. Prerequisites & Virtual Environment

Ensure Python 3.12+ and PostgreSQL are installed, then activate your virtual environment:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements-dev.txt
```

### Dependency Locks

`requirements.in` and `requirements-dev.in` list direct runtime and development dependencies. The corresponding `.txt` files are generated, pinned locks. Install the dev lock to get `pip-tools`, then regenerate them with:

```bash
pip-compile requirements.in -o requirements.txt
pip-compile requirements-dev.in -o requirements-dev.txt
```

For a runtime-only install, use `pip install -r requirements.txt`.

### 2. Configure Environment (`.env`)

Copy the example environment configuration:

```bash
cp .env.example .env
```

Your `.env` file contains:

- `SECRET_KEY`: Cryptographic signing key for Flask session cookies.
- `DATABASE_URL`: SQLAlchemy PostgreSQL URL. The example uses local peer authentication; use `postgresql+psycopg://user:password@host:5432/database` for a password-authenticated server.
- `GM_PASSWORD_HASH`: Werkzeug password hash for the Game Master role.
- `PLAYER_PASSWORD_HASH`: Werkzeug password hash for the Player role.

#### Create a Local PostgreSQL Database

For local Linux or WSL development, make sure PostgreSQL is installed and running, then stop the app and run the guided setup script from the project root:

```bash
bash scripts/setup_postgres.sh
```

The script creates or configures the app's three PostgreSQL roles and database, generates fresh passwords, updates `DATABASE_URL` in `.env`, stores the separate schema-owner URL in the private `.env.migrations` file, and runs Alembic migrations. It never drops the database. If the database already exists, it asks before rotating passwords and applying migrations; existing data is kept.

For later schema migrations, load the owner URL only in a short-lived shell, then run Alembic:

```bash
(
  set -a
  source .env.migrations
  set +a
  alembic -c migrations/alembic.ini upgrade head
)
```

To run the PostgreSQL integration tests, use the same short-lived shell pattern:

```bash
(
  set -a
  source .env.migrations
  set +a
  .venv/bin/pytest -q
)
```

`.env` and `.env.migrations` contain credentials and are excluded from Git. The app uses only the restricted runtime login in `.env`; do not source `.env.migrations` when starting the app. If the script reports that an existing database has a different owner, it stops without changing that database; resolve ownership deliberately rather than dropping it.

### Clear Local Database Data

To delete all application records while keeping the PostgreSQL schema and Alembic revision, first create a backup, then truncate the application tables as a database owner:

```bash
sudo -u postgres pg_dump -Fc -f /tmp/dnd-map-index-before-clear.dump dnd_map_app
sudo -u postgres psql -d dnd_map_app -c 'TRUNCATE TABLE location_secret, location, map_membership, map, campaign_membership, campaign, "user" RESTART IDENTITY CASCADE;'
```

Replace `dnd_map_app` with your database name. For a hosted database, run `pg_dump` and `psql` with the owner connection URL instead of using `sudo -u postgres`. This removes all users, campaigns, maps, memberships, locations, and GM notes. It keeps the schema and migration version; uploaded PDFs are stored separately and are not deleted.

### 3. Run the Application

```bash
python app.py
```

Visit **`http://127.0.0.1:5000/`** in your browser. Unauthenticated visitors are automatically directed to the role selection login page.

---

## Helper Scripts

### Generate Password Hashes (`scripts/hash_password.py`)

Generate secure Werkzeug password hashes to store in `.env`:

```bash
python scripts/hash_password.py
# Or pass arguments directly:
python scripts/hash_password.py gamemaster <your_password>
python scripts/hash_password.py player <your_password>
```

### Generate Secret Key (`scripts/gen_secret_key.py`)

Generate a strong 256-bit cryptographic `SECRET_KEY` for Flask session signing:

```bash
python scripts/gen_secret_key.py
```

---

## Project Structure

```
DND-Map-App/
├── app.py                      # Application entry point
├── project/
│   ├── __init__.py             # Flask application factory & .env loader
│   ├── auth/                   # Authentication blueprint
│   │   ├── routes.py           # /login and /logout endpoints
│   │   ├── utils.py            # @login_required & @role_required decorators
│   │   └── templates/auth/     # Dark fantasy role selection & login page
│   ├── documents/              # Protected documents (Wickermoor PDF map)
│   ├── main/                   # Core application blueprint
│   │   ├── models.py           # SQLAlchemy Location model
│   │   ├── routes.py           # Map viewer & location card CRUD endpoints
│   │   └── templates/          # Wickermoor interactive viewer & partials
│   └── static/                 # Public web assets (CSS, icons)
├── scripts/
│   ├── gen_secret_key.py       # Flask SECRET_KEY generator
│   └── hash_password.py        # Werkzeug password hash generator
├── .env.example                # Example environment variables
└── requirements.txt            # Python dependencies
```
