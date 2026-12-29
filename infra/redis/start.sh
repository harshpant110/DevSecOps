#!/bin/sh
# Starts Redis with one user per role (finding F-13). The configuration goes in on standard input and holds only password
# hashes, so no password appears in the process list or in a file. "default" is for the health check and maintenance.
set -eu
hash() { printf %s "$1" | sha256sum | cut -d' ' -f1; }
exec redis-server - <<CONFIG
appendonly yes
maxmemory 128mb
maxmemory-policy noeviction
user default on #$(hash "$REDIS_PASSWORD") ~* &* +@all
user api on #$(hash "$REDIS_API_PASSWORD") ~rl:* ~pow:* resetchannels -@all +ping +client|setinfo +multi +exec +discard +incrby +expire +set +getdel +del
user worker on #$(hash "$REDIS_WORKER_PASSWORD") ~generate* ~unacked* ~_kombu.binding* resetchannels -@all +ping +client|setinfo +multi +exec +discard +watch +unwatch +llen +lpush +rpush +brpop +sadd +srem +smembers +zadd +zrem +zrange +zrangebyscore +zrevrangebyscore +hset +hget +hdel +get +set +del +time +evalsha +eval +script|load +script|exists
CONFIG
