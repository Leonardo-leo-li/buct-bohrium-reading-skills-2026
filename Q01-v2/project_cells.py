"""Optional, strictly mapped CSV/TSV to trace_clean. No value imputation."""
import argparse, csv, hashlib, io, json
from collections import Counter, defaultdict
from pathlib import Path
import trace_clean
import reconcile
import lookup

def require(cond, what):
    if not cond:
        raise ValueError(what)

def text(v):
    return isinstance(v, str) and bool(v.strip()) and '\ufffd' not in v

def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=trace_clean.pairs)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def pure(d, needed, optional=()):
    require(isinstance(d, dict) and set(needed) <= d.keys() <= set(needed)|set(optional),
            'unexpected fields or missing mapping')

def normalized_text(value, field, p):
    # Match trace_clean's strip -> key fold -> aliases order before marker lookup.
    if field in p.get('strip',[]):
        value=value.strip()
    if field in p.get('fold',[]):
        value=value.casefold()
    return p.get('aliases',{}).get(field,{}).get(value,value)

def marker_guard(p, mapping, raw, repaired, at):
    # Wait until all authorized cells in a row are staged; the repaired metric
    # may itself come from a repaired source column or a declared fixed value.
    value_field, metric_field = p['value'], p['metric']
    value_src=mapping['map'][value_field]
    metric_src=mapping['map'].get(metric_field)
    def metric(row):
        token=row[metric_src] if metric_src is not None else mapping['fixed'][metric_field]
        return normalized_text(token,metric_field,p)
    before, after = metric(raw), metric(repaired)
    if raw[value_src]==repaired[value_src] and before==after:
        return
    def marker(token,name):
        rule=p['rules'].get(name,{})
        token=normalized_text(token,value_field,p)
        return next((t for t in ('missing','invalid','censored') if token in rule.get(t,[])),None)
    original, corrected=raw[value_src],repaired[value_src]
    if original!=corrected:
        require(after in p['rules'],'unknown corrected metric for repair: '+at)
        require(not any((marker(original,before),marker(original,after),marker(corrected,after))),
                'marker not repairable: '+at)
    else:
        require(marker(original,before)==marker(original,after),
                'metric correction would reclassify marker: '+at)

def project(folder, spec_path, profile_path):
    p_bytes,spec_bytes=profile_path.read_bytes(),spec_path.read_bytes()
    p,spec=(json.loads(b.decode('utf-8-sig'),object_pairs_hook=trace_clean.pairs)
            for b in (p_bytes,spec_bytes))
    trace_clean.validate(p)
    require('\ufffd' not in json.dumps([spec,p],ensure_ascii=False),'replacement in config')
    pure(spec,['inputs','columns'],['repair'])
    # This applies to the generated long table only. Each source has its own dialect.
    require(p.get('encoding','utf-8-sig') in ('utf-8','utf-8-sig') and
            p.get('delimiter',',') == ',', 'long staging must be UTF-8 comma CSV')
    cols = spec['columns']
    require(isinstance(cols,list) and all(map(text,cols)) and len(cols)==len(set(cols))
            and set(p['keys']+[p['metric'],p['unit'],p['value']])<=set(cols),'long columns')
    additional = set()
    for flag in ('strip','fold','aliases','allow'):
        additional.update(p.get(flag,[]))
    for rule in p['rules'].values():
        additional.update(rule.get('qc',{}))
    require(additional<=set(cols),'missing rule columns')
    require(isinstance(spec['inputs'],list) and spec['inputs'],'missing inputs')
    repairs = {}
    require(isinstance(spec.get('repair',[]),list),'repair list')
    for r in spec.get('repair',[]):
        pure(r,['file','line','field','before','after','basis','undo'])
        require(type(r['line']) is int and r['line']>=2 and
                all(text(r[k]) for k in ['file','field','basis','after']) and
                text(r['before']) and r['before']!=r['after'],'invalid or empty repair')
        # Only a reversible byte reinterpretation or a single declared minus glyph.
        source=r['before']
        if r['undo']=='unicode_minus':
            require(source.startswith('−') and r['after']=='-'+source[1:],'not a minus correction')
        else:
            require(r['undo'] in ('latin-1','cp1252'),'unrecognized correction')
            exact=source.encode(r['undo']).decode('utf-8')
            require(exact==r['after'] and exact.encode('utf-8').decode(r['undo'])==source,
                    'not an exact reversal')
        key=(r['file'],r['line'],r['field'])
        require(key not in repairs,'ambiguous repairs')
        repairs[key]=r
    index={'map_sha256':sha(spec_bytes),'profile_sha256':sha(p_bytes),
           'inputs':{},'cells':[],'repairs':[]}
    out=io.StringIO(newline='')
    writer=csv.writer(out,lineterminator='\r\n')
    writer.writerow(cols)
    line=2
    # Count physical lines of each generated record, including quoted CR/LF.
    def length(vals):
        return 1+sum(v.count('\n')+v.count('\r')-v.count('\r\n') for v in vals)
    require(length(cols)==1,'no multiline output headers')
    for src in spec['inputs']:
        pure(src,['file','sha256','records'],['encoding','delimiter','ignore','lookup'])
        file=src['file']
        require(text(file) and all(t not in file for t in ('/','\\',':')) and file not in ('.','..')
                and file not in index['inputs'],'one local basename per input')
        path=folder/file
        require(path.is_file() and not path.is_symlink(),'missing source or symlink: '+file)
        require(not any(path.samefile(folder/f) for f in index['inputs']),'repeated source')
        b=path.read_bytes()
        require(sha(b)==src['sha256'],'source digest mismatch: '+file)
        delim=src.get('delimiter',',')
        require(delim in (',','\t',';'),'unsupported separator')
        encoding=src.get('encoding','utf-8-sig')
        stream=io.StringIO(b.decode(encoding,errors='strict'),newline='')
        rows=csv.reader(stream,delimiter=delim,strict=True)
        names=next(rows,[])
        require(names and all(map(text,names)) and len(set(names))==len(names),'invalid headers: '+file)
        link=None
        if 'lookup' in src:
            link=lookup.Lookup(folder,src['lookup'],names,p,cols,[source['file'] for source in spec['inputs']])
        added=set(link.add) if link else set()
        records=src['records']
        require(isinstance(records,list) and records,'missing record definitions')
        used=set()
        values=set()
        metadata=set()
        ignore=src.get('ignore',{})
        require(isinstance(ignore,dict) and all(map(text,ignore.values())),'ignored field needs reason')
        for m in records:
            pure(m,['map','fixed','basis'])
            fields, fixed=m['map'],m['fixed']
            require(text(m['basis']) and isinstance(fields,dict) and isinstance(fixed,dict)
                    and not fields.keys()&fixed.keys() and fields.keys()|fixed.keys()==set(cols)-added
                    and fixed.keys()<={p['unit'],p['metric']} and all(map(text,fixed.values()))
                    and all(map(text,fields.values())) and len(set(fields.values()))==len(fields),
                    'ambiguous map, fixed key/value, or missing authority: '+file)
            if p['metric'] in fixed:
                require(fixed[p['metric']] in p['rules'],'unknown fixed metric')
                if p['unit'] in fixed:
                    require(fixed[p['unit']] in p['rules'][fixed[p['metric']]]['factors'],
                            'unknown fixed unit')
            if link: link.validate_mapping(m,p)
            val=fields[p['value']]
            require(val not in values,'measurement cell counted twice: '+file)
            values.add(val)
            used.update(fields.values())
            metadata.update(v for k,v in fields.items() if k!=p['value'])
        require(not values.intersection(metadata),'measurement also used as metadata')
        require(not used.intersection(ignore) and used|set(ignore)==set(names),
                'missing/unmapped source columns: '+file)
        stats={'ignored':ignore,'sha256':src['sha256'],'headers':names,'rows':0,'blank_lines':[],
               'expanded':0,'encoding':encoding,'delimiter':delim}
        index['inputs'][file]=stats
        prev=rows.line_num
        for cells in rows:
            start,prev=prev+1,rows.line_num
            if not cells:
                stats['blank_lines'].append(start)
                continue
            require(len(cells)==len(names),f'bad width: {file}:{start}')
            raw=dict(zip(names,cells));fixedrow=raw.copy()
            stats['rows']+=1
            if link:
                join_key,ref=link.match(raw,file,start)
            for field in names:
                correction=repairs.pop((file,start,field),None)
                if correction is None:
                    continue
                require(not link or field not in link.on,'repair of join key forbidden')
                require(field in used and raw[field]==correction['before'],
                        f'wrong repair preimage or unused field: {file}:{start}:{field}')
                if correction['undo']=='unicode_minus':
                    require(field in values,'minus only for measurement')
                    trace_clean.decimal(correction['after'])
                fixedrow[field]=correction['after']
                index['repairs'].append(correction)
            for idx,m in enumerate(records):
                marker_guard(p,m,raw,fixedrow,f'{file}:{start}:{m["map"][p["value"]]}')
                row={k:fixedrow[v] for k,v in m['map'].items()}
                row.update(m['fixed'])
                if link:
                    for k in p['keys']:
                        if m['map'][k] in link.on:
                            require(normalized_text(row[k],k,p)==row[k],
                                    f'join identity would change: {file}:{start}:{k}')
                    row.update(ref[2])
                ordered=[row[c] for c in cols]
                writer.writerow(ordered)
                label=m['map'][p['value']]
                index['cells'].append({'file':file,'start':start,'end':prev,'field':label,
                    'raw':raw[label],'long_start':line,'long_end':line+length(ordered)-1,
                    'mapping':idx,'basis':m['basis']})
                if link: link.link(index['cells'][-1],m,raw,join_key,ref)
                stats['expanded']+=1
                line+=length(ordered)
        if link: stats['lookup']=link.finish(stats['rows'])
        require(stats['expanded']==stats['rows']*len(records),'source accounting')
    require(not repairs,'unused or missing repair addresses')
    data=out.getvalue().encode('utf8')
    index['long_sha256']=sha(data)
    return data,index,p

def tally(folder, index, p):
    # The two original programs must first agree on all six artifacts.
    audit=read(folder/'check'/'audit.json')
    clean=read(folder/'check'/'clean.json')
    require(len(index['cells'])==len(audit),'lost origin')
    locs={r['start']:s for s,r in zip(index['cells'],audit)}
    valid={row['start'] for row in clean}
    by_file=defaultdict(Counter)
    limits=defaultdict(Counter)
    for row,s in zip(audit,index['cells']):
        require(row['start']==s['long_start'] and row['end']==s['long_end'],'line linkage')
        where,route=s['file'],row['route']
        by_file[where][route]+=1
        s['route']=route
        if route=='duplicate':
            ref=row['linked_to']
            require(ref in valid,'dangling duplicate')
            s['representative']={k:locs[ref][k] for k in ('file','start','end','field')}
        if route=='keep':
            k=row['normalized'][p['metric']]
            what=(('limit:'+row['operator']) if row['operator'] else
                  'censored_code' if row['state']=='censored' else row['state'])
            limits[k][what]+=1
    # Cross-check denominators and states from clean independently of the audit path.
    for f,s in index['inputs'].items():
        require(sum(by_file[f].values())==s['expanded'],'lost records: '+f)
    cohort=Counter()
    for r in clean:
        state=r['state']
        if state=='censored':
            state='censored_code' if r['limit'] is None else 'limit:'+r['operator']
        cohort[r['key'][-1],state]+=1
    reported=Counter({(k,state):n for k,counts in limits.items() for state,n in counts.items()})
    require(cohort==reported,'retained states')
    index['routes_by_file']=dict(by_file)
    index['retained_by_metric']=dict(limits)
    return {'expanded':len(audit),'kept':len(clean),'repairs':len(index['repairs']),
            'retained_by_metric':dict(limits)}

def execute(args):
    out=args.out
    query=getattr(args,'lookup_row',None)
    require(not query or args.mode=='verify','only verify accepts --lookup-row')
    data,index,p=project(args.inputs,args.spec,args.profile)
    long=out/'expanded.csv'
    summary=out/'origins.json'
    if args.mode=='build':
        out.mkdir(parents=True,exist_ok=False)
        long.write_bytes(data)
        trace_clean.run(long,args.profile,out/'check')
    require(long.read_bytes()==data,'expanded file differs')
    reconcile.verify(long,args.profile,out/'check')
    result=tally(out,index,p)
    if any('lookup' in info for info in index['inputs'].values()):
        lookup.independent_check(args.inputs,index,read(args.spec),read(out/'check'/'audit.json'))
        result['lookup']={k:{f:v['lookup'][f] for f in ('rows','matched_rows','matched_keys','unused_rows')}
                          for k,v in index['inputs'].items() if 'lookup' in v}
    if query:
        result['impact']=lookup.impact(index,read(out/'check'/'audit.json'),*query)
    for f,stats in index['inputs'].items():
        paths=[(f,stats['sha256'])]
        if 'lookup' in stats:paths.append((stats['lookup']['file'],stats['lookup']['sha256']))
        for name,digest in paths:
            require(not (args.inputs/name).is_symlink() and sha((args.inputs/name).read_bytes())==digest,
                    'source changed during processing: '+name)
    require(index['map_sha256']==sha(args.spec.read_bytes()) and index['profile_sha256']==sha(args.profile.read_bytes()),
            'configuration changed during processing')
    if args.mode=='build':
        summary.write_text(json.dumps(index,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
    require(reconcile.same(read(summary),index),'origin sheet differs')
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['build','verify'])
    for field in ('inputs','spec','profile','out'):
        parser.add_argument(field,type=Path)
    parser.add_argument('--lookup-row',nargs=2,metavar=('METADATA_FILE','FIRST_LINE'))
    print(json.dumps(execute(parser.parse_args()),ensure_ascii=True))
