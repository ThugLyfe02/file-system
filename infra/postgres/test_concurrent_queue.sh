#!/usr/bin/env bash
set -euo pipefail
# Disposable CI DB only; two independent sessions contend for the same queue.
PSQL=(psql -h localhost -U postgres -d boundary -v ON_ERROR_STOP=1 -X -q)
"${PSQL[@]}" <<'SQL'
CREATE ROLE fs_race_manager LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
CREATE ROLE fs_race_worker1 LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
CREATE ROLE fs_race_worker2 LOGIN NOBYPASSRLS IN ROLE fs_queue_client;
INSERT INTO fs_queue.identities VALUES
 ('fs_race_manager','race','manager','manager','coordinate'),
 ('fs_race_worker1','race','worker1','worker','analyze'),
 ('fs_race_worker2','race','worker2','worker','analyze');
SET SESSION AUTHORIZATION fs_race_manager;
SELECT fs_queue.enqueue('race1','analyze','{}');
SELECT fs_queue.enqueue('race2','analyze','{}');
SQL
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
"${PSQL[@]}" -At >"$tmp/one" <<'SQL' &
SET SESSION AUTHORIZATION fs_race_worker1;
BEGIN;
SELECT fs_queue.claim()->>'id';
SELECT pg_sleep(1);
COMMIT;
SQL
first=$!
sleep .25
"${PSQL[@]}" -At >"$tmp/two" <<'SQL' &
SET SESSION AUTHORIZATION fs_race_worker2;
SELECT fs_queue.claim()->>'id';
SQL
second=$!
wait "$first"
wait "$second"
test "$(cat "$tmp/one" "$tmp/two" | grep '^race[12]$' | sort | xargs)" = "race1 race2"
"${PSQL[@]}" -Atc "SELECT count(*) FROM fs_queue.jobs WHERE tenant='race' AND state='running' AND fence=1" | grep -qx 2
