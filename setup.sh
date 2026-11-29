#!/usr/bin/env bash
# macOS / Linux setup: creates a virtualenv, builds the database, seeds demo data and starts the server.
set -euo pipefail
cd "$(dirname "$0")"
[ -d venv ] || python3 -m venv venv
source venv/bin/activate
pip install -q -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py check
echo "Admin: T031 / StudLeaveAdmin@2026 · Everyone else: StudLeave@2026"
python manage.py runserver
