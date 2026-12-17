"""Local entry/exit checks; the operator transcribes the actual contract."""
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree as ET
import csv, json, sqlite3, sys
from source import sha, read_json

def need(ok, message):
    if not ok:
        raise ValueError(message)

def ticket(case_path, task):
    case=read_json(case_path)
    need(isinstance(case,dict) and type(case.get('case_id')) in (str,int)
         and str(case['case_id']).strip(), 'case.json requires the actual case_id')
    need(case.get('output_contract'), 'output_contract not supplied; report the limitation')
    need(task.read_text(encoding='utf-8-sig').strip(), 'actual task.md is empty')
    return case,dict(case_sha256=sha(case_path),task_sha256=sha(task))

def safe_output(root, name):
    need(type(name) is str and '\\' not in name and ':' not in name
         and not name.startswith('/') and all(p not in ('','.','..') for p in name.split('/')),
         'map paths relative to the actual output directory')
    p=root
    for part in name.split('/'):
        p=p/part
        need(not p.is_symlink(), 'output map forbids symlinks')
    need(p.is_file() and p.stat().st_size>0, 'missing or empty declared artifact: '+name)
    return p

def basic_file(p, kind):
    if kind=='json':
        read_json(p)
    elif kind=='csv':
        with p.open(encoding='utf-8-sig',newline='') as f:
            rr=csv.reader(f,strict=True)
            head=next(rr,[])
            need(head and all(x.strip() for x in head) and len(set(head))==len(head),
                 'CSV requires a nonempty unique header')
            need(all(len(row)==len(head) for row in rr), 'CSV row width differs from header')
    elif kind=='svg':
        need(ET.parse(p).getroot().tag=='{http://www.w3.org/2000/svg}svg', 'artifact is not SVG')
    elif kind=='sqlite':
        with closing(sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            need(db.execute('PRAGMA quick_check').fetchall()==[('ok',)],'SQLite quick_check failed')
    elif kind=='text':
        need(p.read_text(encoding='utf-8-sig').strip(), 'blank text artifact')
    else:
        raise ValueError('unsupported artifact format; verify it using its native tool')

FIELD_KINDS={'integer': (int,), 'number': (int,float), 'boolean': (bool,),
             'string': (str,), 'array': (list,), 'object': (dict,)}


def field_rules(entries, paths):
    need(isinstance(entries,list),'field_types must be an array of explicit field rules')
    rules={}
    for r in entries:
        need(isinstance(r,dict) and set(r)=={'path','type','nullable'},'expected path/type/nullable in field_types')
        p=r['path']; t=r['type']; nullable=r['nullable']
        need(isinstance(p,list) and p and all(type(x) is str and x for x in p),'invalid field_types path')
        k=tuple(p)
        need(k in paths and k not in rules,'field_types must uniquely refer to result_paths')
        need(type(t) is str and t in FIELD_KINDS and type(nullable) is bool,'unsupported type or nullability')
        rules[k]=(t,nullable)
    return rules


def finish(case, provenance, root, checks):
    need(root.is_dir() and not root.is_symlink(), 'use your actual output directory')
    need(isinstance(checks,dict) and {'result_paths','files'}<=checks.keys()
         and checks.keys()<={'result_paths','files','field_types'},
         'map actual required result paths and files, do not guess the contract')
    need(isinstance(checks['result_paths'],list) and checks['result_paths']
         and isinstance(checks['files'],dict), 'confirm result fields and file mapping')
    res=safe_output(root,'result.json')
    value=read_json(res)
    need(isinstance(value,dict) and (type(value.get('case_id')),value.get('case_id'))==
         (type(case['case_id']),case['case_id']), 'result case_id differs in value or type')
    seen=set()
    got={}
    for path in checks['result_paths']:
        need(isinstance(path,list) and path and all(type(k) is str and k for k in path),
             'each path is an array of JSON object keys')
        need(tuple(path) not in seen,'duplicate path in verification plan')
        seen.add(tuple(path))
        obj=value
        for key in path:
            need(isinstance(obj,dict) and key in obj,'missing required result path: '+repr(path))
            obj=obj[key]
        got[tuple(path)]=obj
    rules=field_rules(checks.get('field_types',[]),seen)
    typed=[]
    unknown=[]
    nulls=[]
    for path,obj in got.items():
        if path not in rules:
            unknown.append(list(path))
            if obj is None: nulls.append(list(path))
            continue
        t,nullable=rules[path]
        need((obj is None and nullable) or type(obj) in FIELD_KINDS[t],
             'declared result field type/nullability mismatch: '+repr(list(path)))
        typed.append(dict(path=list(path),type=t,nullable=nullable,is_null=obj is None))
    files={'result.json':dict(bytes=res.stat().st_size,sha256=sha(res),format='json')}
    for name,kind in checks['files'].items():
        need(name!='result.json', 'result.json already checked')
        p=safe_output(root,name)
        basic_file(p,kind)
        files[name]=dict(bytes=p.stat().st_size,sha256=sha(p),format=kind)
    all_files=set()
    for p in root.rglob('*'):
        need(not p.is_symlink(),'output directory contains a symlink')
        if not p.is_dir(): all_files.add(p.relative_to(root).as_posix())
    need(all_files==files.keys(),'undeclared files in final output; leave scratch files in work')
    return dict(provenance,case_id=case['case_id'],status='STRUCTURE_ONLY',
                checked_paths=checks['result_paths'],checked_types=typed,
                unverified_type_and_nullability_paths=unknown,null_paths_require_review=nulls,files=files,
                not_verified=['correct mapping to actual contract','untyped field types and nullability',
                              'array element types or internal object schema unless individually mapped',
                              'logical references and relationships','scientific validity','rendered layout'])

def main():
    if len(sys.argv) not in (4,6) or sys.argv[1] not in ('inspect','check'):
        raise SystemExit('python -B handoff.py inspect CASE TASK | check CASE TASK OUTPUT_DIR CHECKS')
    op=sys.argv[1]
    case,prov=ticket(Path(sys.argv[2]),Path(sys.argv[3]))
    if op=='inspect' and len(sys.argv)==4:
        r=dict(prov,case_id=case['case_id'],actual_output_contract=case['output_contract'])
    elif op=='check' and len(sys.argv)==6:
        r=finish(case,prov,Path(sys.argv[4]),read_json(Path(sys.argv[5])))
    else:
        raise ValueError('wrong count for requested operation')
    print(json.dumps(r,ensure_ascii=False,allow_nan=False,indent=2))

if __name__=='__main__':
    main()
