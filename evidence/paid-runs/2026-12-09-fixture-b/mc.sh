#!/usr/bin/env bash
# usage: mc.sh N operation [args...]  -> runs missionctl, saves output to out/N-op.json, prints it
n=$1; op=$2; shift 2
cd /d/dev/BellLabs/platform/agentic-mission-control
uv run missionctl "$op" --profile belllabs-local-fixture-a "$@" --json > "evidence/paid-runs/2026-12-09-fixture-b/out/$n-$op.json" 2>&1
echo "exit=$?"
cat "evidence/paid-runs/2026-12-09-fixture-b/out/$n-$op.json"
