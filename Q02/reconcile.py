"""Check a mapped final JSON against estimates recomputed from the signed-off plan."""
from pathlib import Path
import json, math, sys
from source import read_json
from study import calculate

def at(obj,path):
    if not isinstance(path,list) or not path:
        raise ValueError('use a nonempty key path')
    for key in path:
        if isinstance(obj,list) and type(key) is int and 0<=key<len(obj):
            obj=obj[key]
        elif isinstance(obj,dict) and type(key) is str and key in obj:
            obj=obj[key]
        else:
            raise ValueError('invalid result path '+repr(path))
    return obj

def same(actual,expected):
    if type(expected) is list:
        return isinstance(actual,list) and len(actual)==len(expected) and all(same(a,b) for a,b in zip(actual,expected))
    if type(expected) is float:
        return type(actual) in (int,float) and math.isclose(actual,expected,rel_tol=1e-10,abs_tol=0.)
    return type(actual)==type(expected) and actual==expected

def reconcile(claims,result,mapping):
    if not isinstance(mapping,dict) or set(mapping)!={c['id'] for c in claims}:
        raise ValueError('missing, extra or stale estimate IDs')
    used=set()
    for c in claims:
        fields=mapping[c['id']]
        required={'estimate','unit','direction','n','ci','p'}
        if not isinstance(fields,dict) or not required.issubset(fields):
            raise ValueError('map estimate, unit, direction, n, ci and p')
        for k,path in fields.items():
            if k not in c or isinstance(c[k],dict):
                raise ValueError('unknown or nested metric: '+k)
            v=at(result,path)
            if tuple(path) in used and k!='unit':
                raise ValueError('duplicate result mapping: '+repr(path))
            used.add(tuple(path))
            if not same(v,c[k]):
                raise ValueError(c['id']+' mismatch: '+k)
    return {'matched':len(claims),'scope':'mapped fields only; verify all other wording and contract fields separately'}

if __name__=='__main__':
    if len(sys.argv)!=5:
        raise SystemExit('python reconcile.py DB PLAN RESULT.json MAP.json')
    db,plan,out,keys=map(Path,sys.argv[1:])
    print(json.dumps(reconcile(calculate(db,plan)['claims.json']['claims'],read_json(out),read_json(keys))))
