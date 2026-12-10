#!/usr/bin/env bash
# usage: mcf.sh reads|acts NAME MANIFEST_FILE [REQUEST_JSON]  -> multipart with the manifest part
TOKEN=$(python -c "import json,os;print(json.load(open(os.path.expanduser('~/.missionctl/belllabs-local.json')))['token'])")
curl -s -m 120 -X POST "http://127.0.0.1:8700/v1/$1/$2" \
  -H "Authorization: Bearer $TOKEN" -H "MC-Request-Id: ${REQ:-$(python -c 'import uuid;print(uuid.uuid4())')}" \
  -F "request=${4:-{\}};type=application/json" -F "manifest=@$3;type=application/yaml"
