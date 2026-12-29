#!/usr/bin/env bash
# Create .env with random secrets. Refuses to touch an existing .env.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -e .env ] && { echo ".env already exists, leaving it alone"; exit 0; }
umask 077
while IFS= read -r line; do
  [[ $line == *=CHANGE_ME ]] && line="${line%CHANGE_ME}$(openssl rand -hex 24)"
  printf '%s\n' "$line"
done < .env.example > .env
echo "created .env (mode 600)"
