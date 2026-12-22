"""Independent CSV-to-output replay; never imports the writer."""
import csv, hashlib, json, re, sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

def must(ok,fact):
    if not ok:
        raise ValueError('check failed: '+str(fact))

NUMBER=re.compile(r'([+-]?)([0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[Ee]([+-]?[0-9]+))?')

def exact(text):
    text=str(text)
    match=NUMBER.fullmatch(text) if len(text)<=80 else None
    if not match:
        raise ValueError('invalid_number')
    sign, mantissa, exp=match.groups()
    before, _, after=mantissa.partition('.')
    coefficient=(before+after).lstrip('0')
    exponent=int(exp or 0)-len(after)
    adjusted=exponent+max(0,len(coefficient)-1)
    if abs(exponent)>180 or abs(adjusted)>100:
        raise ValueError('extreme_number')
    whole=int(coefficient or '0')*(-1 if sign=='-' else 1)
    return Fraction(whole*10**max(exponent,0),10**max(-exponent,0))

def print_decimal(num):
    n,d=num.numerator,num.denominator
    places=0
    multiple=1
    while multiple % d:
        places+=1
        multiple*=10
        must(places<=360,'non-decimal authority result')
    s=str(abs(n)*multiple//d).zfill(places+1)
    if places:
        s=s[:-places]+'.'+s[-places:]
    return ('-' if n<0 else '')+s

def replay(raw,p,start,end):
    row,action={},{}
    for k,original in raw.items():
        v=original
        operations=[]
        if k in p.get('strip',[]) and v.strip()!=v:
            v=v.strip();operations.append('strip')
        if k in p.get('fold',[]) and v.casefold()!=v:
            v=v.casefold();operations.append('casefold')
        mapping=p.get('aliases',{}).get(k,{})
        if v in mapping:
            v=mapping[v];operations.append('alias')
        row[k]=v
        action[k]=operations or ['copy']
    value,unit,metric=p['value'],p['unit'],p['metric']
    key=[row[k] for k in [*p['keys'],metric]]
    why=['encoding_replacement'] if any('\ufffd' in v for v in raw.values()) else []
    if any(not s.strip() for s in key):
        why.append('incomplete_key')
    why.extend('disallowed:'+k for k,v in p.get('allow',{}).items() if row[k] not in v)
    authority=p['rules'].get(row[metric])
    r=dict(start=start,end=end,raw=raw,normalized=row,actions=action,key=key,state='rejected',value=None,
           limit=None,operator=None,unit=None,factor=None,reasons=why,route='quarantine',linked_to=None)
    if authority is None:
        why.append('unknown_metric')
        return r
    for code_field,acceptable in authority.get('qc',{}).items():
        if row[code_field] not in acceptable:
            why.append('metric_qc:'+code_field)
    token=row[value]
    kinds={kind for kind in ('missing','invalid','censored') if token in authority.get(kind,[])}
    kind=next(iter(kinds)) if kinds else None
    r['marker']=kind
    if kind=='invalid':
        why.append('invalid_marker')
    if kind=='missing' and row[unit]=='' and authority.get('allow_unitless_missing') is True:
        if why:
            return r
        r.update(state='missing',route='keep')
        action[value].append('preserve_missing')
        return r
    if row[unit] not in authority['factors']:
        why.append('unmapped_unit')
    if why:
        return r
    factor=exact(authority['factors'][row[unit]])
    r.update(unit=authority['target'],factor=print_decimal(factor))
    if kind is not None:
        r.update(state=kind,route='keep')
        action[value].append('preserve_'+kind)
        return r
    matches=[op for op in authority.get('operators',[]) if token.startswith(op)]
    op=max(matches,key=len) if matches else ''
    try:
        number=token[len(op):]
        between=0
        if value in p.get('strip',[]):
            number=number.strip()
        elif op and authority.get('allow_limit_separator_space') is True:
            while between<len(number) and number[between]==' ':
                between+=1
            number=number[between:]
        numeric=exact(number)*factor
        interval=tuple(exact(authority[k]) if k in authority else None for k in ('min','max'))
        if (interval[0] is not None and numeric<interval[0]) or (interval[1] is not None and numeric>interval[1]):
            raise ValueError('out_of_bounds')
    except ValueError as e:
        why.append(str(e));return r
    action[unit].append('target_unit')
    if between:
        action[value].append('strip_limit_separator_space')
    action[value].append('scale_limit' if op else 'scale_observation')
    if op:
        r.update(route='keep',state='censored',operator=op,limit=print_decimal(numeric))
    else:
        r.update(route='keep',state='observed',value=print_decimal(numeric))
    return r

def classify_independent(rows,p):
    clusters=defaultdict(list)
    for x in rows:
        if all(k.strip() for k in x['key']):
            clusters[tuple(x['key'])].append(x)
    def signature(x):
        excluded={p['unit']}
        if x['value'] is not None or x['limit'] is not None:
            excluded.add(p['value'])
        return (tuple(sorted((k,v) for k,v in x['normalized'].items() if k not in excluded)),
                x['state'],x['value'],x['limit'],x['operator'],x['unit'])
    for batch in clusters.values():
        if len(batch)==1:continue
        leader=batch[0]['start']
        fingerprints={signature(val) for val in batch if val['route']=='keep'}
        failed=sum(val['route']!='keep' for val in batch)
        conflict=len(fingerprints)>1
        can_group=not failed and len(fingerprints)==1
        for x in batch:
            x['group_first'],x['group_size']=leader,len(batch)
            if can_group and p.get('merge_equal',False):
                if x['start']!=leader:
                    x.update(route='duplicate',linked_to=leader)
                    x['reasons'].append('equivalent_after_rules')
            else:
                x['route']='quarantine'
                x['reasons'].extend(label for condition,label in (
                    (can_group,'merge_not_authorized'),(conflict,'key_conflict'),
                    (failed,'group_has_ineligible_member')) if condition)

def unique(pairs):
    d={}
    for k,v in pairs:
        must(k not in d,"duplicate JSON key "+k)
        d[k]=v
    return d

def same(a,b):
    # JSON equality here must distinguish false, 0 and 0.0.
    def canonical(x):
        return json.dumps(x,ensure_ascii=True,sort_keys=True,allow_nan=False)
    return canonical(a)==canonical(b)

def tabulate(rows,cols,p):
    fields={}
    for c in cols:
        errors={'disallowed:'+c,'metric_qc:'+c}
        fields[c]=dict(blank=sum(x['raw'][c].isspace() or not x['raw'][c] for x in rows),
                       normalized_changed=sum(x['raw'][c]!=x['normalized'][c] for x in rows),
                       invalid_codes=sum(bool(errors.intersection(x['reasons'])) for x in rows),
                       actions=Counter(act for x in rows for act in x['actions'][c]))
    by_metric=defaultdict(list)
    for x in rows:by_metric[x['normalized'][p['metric']]].append(x)
    tally={}
    for k,batch in by_metric.items():
        markers=Counter(x.get('marker') for x in batch)
        groups=Counter(tuple(x['key']) for x in batch if all(t.strip() for t in x['key']))
        conflicts={tuple(x['key']) for x in batch if 'key_conflict' in x['reasons']}
        ineligible={tuple(x['key']) for x in batch if 'group_has_ineligible_member' in x['reasons']}
        tally[k]=dict(input_rows=len(batch), missing_codes=markers['missing'],
            invalid_codes=markers['invalid'],censored_codes=markers['censored'],
            quality_rejected=sum(any(code.startswith(('metric_qc:','disallowed:')) for code in x['reasons']) for x in batch),
            range_violations=sum('out_of_bounds' in x['reasons'] for x in batch),
            duplicate_groups=sum(size>1 for size in groups.values()),conflict_groups=len(conflicts),
            ineligible_member_groups=len(ineligible),
            scaled_rows=sum(x['factor']!='1' and any(act in ('scale_observation','scale_limit')
                           for act in x['actions'][p['value']]) for x in batch))
    return fields,tally

def verify(source,profile,out):
    def read(n):
        return json.loads((out/(n+'.json')).read_text(encoding='utf8'),object_pairs_hook=unique)
    rules=json.loads(profile.read_text(encoding='utf-8-sig'),object_pairs_hook=unique)
    must('\ufffd' not in json.dumps(rules,ensure_ascii=False),'encoding replacement in profile')
    report,audit=read('report'),read('audit')
    must(same(read('rules'),rules),'profile content')
    for path,k in ((source,'sha256'),(profile,'rules_sha256')):
        must(hashlib.sha256(path.read_bytes()).hexdigest()==report[k],k)
    with source.open(encoding=rules.get('encoding','utf-8-sig'),newline='') as f:
        reader=csv.reader(f,delimiter=rules.get('delimiter',','),strict=True)
        names=next(reader)
        must(names==report['columns'] and len(names)==len(set(names)) and all(s.strip() and '\ufffd' not in s for s in names),'headers')
        required=set([*rules['keys'],rules['metric'],rules['value'],rules['unit']])
        for key in ('strip','fold','aliases','allow'):
            required.update(rules.get(key, []))
        for rule in rules['rules'].values():
            required.update(rule.get('qc',{}))
            must(type(rule.get('allow_unitless_missing',False)) is bool, 'missing unit policy')
            must(type(rule.get('allow_limit_separator_space',False)) is bool, 'limit separator space policy')
        must(required<=set(names), 'missing required columns')
        end=reader.line_num
        expected,blanks=[],[]
        for cells in reader:
            start,end=end+1,reader.line_num
            if not cells:
                blanks.append(start);continue
            must(len(cells)==len(names),'record width line '+str(start))
            expected.append(replay(dict(zip(names,cells)),rules,start,end))
    classify_independent(expected,rules)
    must(len(audit)==len(expected),'audit record count')
    for observed,want in zip(audit,expected):
        differing=sorted(k for k in observed.keys()|want.keys() if not same(observed.get(k),want.get(k)) or (k in observed)!=(k in want))
        must(not differing,f"eligibility/provenance line {want['start']}: {', '.join(differing)}")
    part={route:[x for x in expected if x['route']==route] for route in ('keep','quarantine','duplicate')}
    must(same(read('quarantine'),part['quarantine']),'quarantine output')
    must(same(read('duplicates'),part['duplicate']),'duplicates output')
    keep=part['keep']
    clean=[{**{k:x[k] for k in ('start','key','state','value','unit','operator','limit')},
            'attributes':{k:v for k,v in x['normalized'].items() if k not in (rules['value'],rules['unit'])}} for x in keep]
    must(same(read('clean'),clean),'clean records')
    reasons=Counter(s for x in expected for s in x['reasons'])
    metric=defaultdict(Counter)
    for x in expected:metric[x['normalized'][rules['metric']]][x['route']]+=1
    checks=dict(source=source.name,columns=names,blank_lines=blanks,key_fields=[*rules['keys'],rules['metric']],n=len(expected),
                routes={k:len(v) for k,v in part.items()},routes_by_metric=metric,reasons_nonexclusive=reasons,
                retained_states=Counter(x['state'] for x in keep),retained_zeros=sum(x['value']=='0' for x in keep))
    checks['fields'],checks['quality_by_metric']=tabulate(expected,names,rules)
    must(set(report)==set(checks)|{'sha256','rules_sha256'},'unexpected or missing report fields')
    for k,v in checks.items():must(same(report[k],v),k)
    return dict(records=len(expected),numeric_or_limit_recomputed=sum(x['value'] is not None or x['limit'] is not None for x in expected),kept=len(keep))

if __name__=='__main__':
    print(json.dumps(verify(*(Path(x) for x in sys.argv[1:]))))
