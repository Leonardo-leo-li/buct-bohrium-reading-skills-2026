"""Read-only preflight against a supplied case and the required deliverables."""
import sys, json, re
from pathlib import Path
from xml.etree import ElementTree
from source import read_json


def fields(contract):
    if isinstance(contract,list) and all(isinstance(k,str) for k in contract):
        return contract
    if not isinstance(contract,dict): return []
    for k in ['required','required_fields']:
        if isinstance(contract.get(k),list) and all(isinstance(x,str) for x in contract[k]):
            return contract[k]
    return []


def validate(x,schema,path='$'):
    if not isinstance(schema,dict):return
    kinds={'string':isinstance(x,str),'array':isinstance(x,list),'object':isinstance(x,dict),
           'boolean':type(x)==bool,'null':x is None,'integer':type(x)==int,
           'number':type(x) in (int,float)}
    kind=schema.get('type')
    options=kind if isinstance(kind,list) else [kind]
    if all(isinstance(k,str) and k in kinds for k in options) and not any(kinds[k] for k in options):
        raise ValueError(path+' expected '+repr(kind))
    if isinstance(x,dict):
        absent=set(fields(schema))-x.keys()
        if absent: raise ValueError(path+' missing '+repr(sorted(absent)))
        props=schema.get('properties',{})
        if isinstance(props,dict):
            for k in x.keys()&props.keys():validate(x[k],props[k],path+'/'+k)
    if isinstance(x,list):
        if len(x)<schema.get('minItems',0):raise ValueError(path+' too few items')
        for i,v in enumerate(x):validate(v,schema.get('items'),path+'/'+str(i))
    if isinstance(x,str) and len(x)<schema.get('minLength',0):raise ValueError(path+' too short')


def needed(result,pointer):
    if not pointer.startswith('/'): raise ValueError('use JSON pointer starting with /')
    v=result
    for k in pointer[1:].split('/'):
        k=k.replace('~1','/').replace('~0','~')
        if isinstance(v,dict) and k in v:v=v[k]
        elif isinstance(v,list) and re.fullmatch(r'0|[1-9][0-9]*',k) and int(k)<len(v):v=v[int(k)]
        else:raise ValueError('not found '+pointer)
    if v is None or (isinstance(v,str) and not v.strip()) or (isinstance(v,(dict,list)) and not v):
        raise ValueError('requires substantive value '+pointer)


def check(case,out,required,artifacts,pointers=()):
    c=read_json(case)
    if 'output_contract' not in c or 'case_id' not in c or c['case_id'] is None:
        raise ValueError('read original case_id and output_contract')
    def file(name):
        p=out/name
        if Path(name).is_absolute() or '..' in Path(name).parts or out.resolve() not in p.resolve().parents or p.is_symlink() or not p.is_file() or not p.stat().st_size:
            raise ValueError('invalid output '+name)
        return p
    result=read_json(file('result.json'))
    if not isinstance(result,dict) or type(result.get('case_id')) is not type(c['case_id']) or result['case_id']!=c['case_id']:
        raise ValueError('case_id mismatch')
    keys=set(fields(c['output_contract']))|set(required)
    if not keys: raise ValueError('pass actual required keys with --key')
    if keys-result.keys(): raise ValueError('missing fields '+repr(sorted(keys-result.keys())))
    validate(result,c['output_contract'])
    for path in pointers:needed(result,path)
    for name in artifacts:
        p=file(name)
        if p.suffix.lower()=='.json': read_json(p)
        if p.suffix.lower()=='.svg' and ElementTree.parse(p).getroot().tag.split('}')[-1]!='svg':
            raise ValueError('not SVG '+name)
    print(json.dumps(dict(checked_keys=sorted(keys),checked_files=artifacts,nonempty=list(pointers),
         review='Check nesting, values, statuses, evidence and rendered previews manually.'),ensure_ascii=False))


if __name__=='__main__':
    import argparse
    a=argparse.ArgumentParser()
    a.add_argument('case',type=Path)
    a.add_argument('out',type=Path)
    a.add_argument('--key',action='append',default=[])
    a.add_argument('--file',action='append',default=[])
    a.add_argument('--need',action='append',default=[])
    args=a.parse_args()
    check(args.case,args.out,args.key,args.file,args.need)
