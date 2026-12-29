#!/usr/bin/env bash
# Create .env with random secrets. In an existing .env, only add settings that are missing; never change one.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
old=; [ -e .env ] && old=1
[ -n "$old" ] && [ -n "$(tail -c1 .env)" ] && echo >> .env
while IFS= read -r line; do
  if [ -n "$old" ]; then
    name=${line%%=*}
    { [[ $line =~ ^[A-Z_]+= ]] && ! grep -q "^$name=" .env; } || continue
    echo "added $name"
  fi
  [[ $line == *=CHANGE_ME ]] && line="${line%CHANGE_ME}$(openssl rand -hex 24)"
  printf '%s\n' "$line" >> .env
done < .env.example
[ -n "$old" ] && echo ".env already existed: its values were kept" || echo "created .env (mode 600)"
