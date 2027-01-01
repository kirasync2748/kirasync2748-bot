#!/usr/bin/env sh
# Run the same checks as CI.
set -eu

cd "$(dirname "$0")/.."

ruff check .
ruff format --check .
mypy
python -m pytest --cov=kirasync_bot --cov-report=term-missing --cov-fail-under=90
python -m pip_audit --strict .
mkdocs build --strict
