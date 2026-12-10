#!/usr/bin/env bash
# usage: le.sh N 'BODY_JSON' -> list_entries compact print
cd "$(dirname "$0")"
python api.py $1 reads list_entries "$2" | tail -n +2 | python -c "
import sys,json;d=json.load(sys.stdin);rep=d.get('reply',d)
print({k:v for k,v in rep.items() if k!='entries'})
for e in rep.get('entries',[]): print(e['position'],e['seq'],e['address'],e['kind'],e['state'],e['actor']['kind'],'body=',(e['body'] or {}).get('size'),(e['body'] or {}).get('hash','')[:20],'facts=',json.dumps(e['facts'])[:300],'excerpt=',(e['excerpt'] or '')[:300].replace(chr(10),' | '))"
