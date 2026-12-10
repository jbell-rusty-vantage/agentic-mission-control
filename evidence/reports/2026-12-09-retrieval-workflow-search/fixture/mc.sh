#!/usr/bin/env bash
# usage: mc.sh reads|acts NAME JSON  -> prints the response body
TOKEN=$(python -c "import json,os;print(json.load(open(os.path.expanduser('~/.missionctl/belllabs-local.json')))['token'])")
curl -s -m 60 -X POST "http://127.0.0.1:8700/v1/$1/$2" \
  -H "Authorization: Bearer $TOKEN" -H "MC-Request-Id: $(python -c 'import uuid;print(uuid.uuid4())')" \
  -H "Content-Type: application/json" -d "$3"
