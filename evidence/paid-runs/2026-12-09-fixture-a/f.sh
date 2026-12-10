#!/usr/bin/env bash
# usage: f.sh N 'BODY_JSON'  -> API find, compact print
cd "$(dirname "$0")"
python api.py $1 reads find "$2" | tail -n +2 | python -c "import sys,json;d=json.load(sys.stdin);rep=d.get('reply',d);print('total',rep.get('total'),rep.get('refusals',''),'next',rep.get('next'));[print(' ',r['ref'],'|',r['line'],'|',r['basis']) for r in rep.get('results',[])]"
