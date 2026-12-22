"""Exact many-to-one metadata lookup. All comparisons use original text keys."""
import csv
import hashlib
import io
from collections import Counter
from bisect import bisect_left


def check(ok, error):
    if not ok:
        raise ValueError(error)


def token(v):
    return type(v) is str and bool(v.strip()) and '\ufffd' not in v


def key_at(row, fields, where):
    key = tuple(row[name] for name in fields)
    check(all(map(token, key)), 'empty or undecodable join key at '+where)
    return key


class Lookup:
    def __init__(self, folder, spec, headers, profile, columns, facts):
        must={'file','sha256','basis','on','add'}
        check(isinstance(spec, dict) and must<=spec.keys()<=must|{'encoding','delimiter','ignore'},
              'lookup needs file, sha256, basis, on and add')
        self.file=spec['file']
        check(token(self.file) and self.file not in {'.','..'} and not set('/\\:')&set(self.file),
              'lookup needs one local basename')
        path=folder/self.file
        check(not path.is_symlink() and path.is_file(),'invalid metadata source')
        for f in facts:
            check(token(f) and f not in {'.','..'} and not set('/\\:')&set(f) and not (folder/f).is_symlink(),
                  'invalid fact basename')
            check(not path.samefile(folder/f),'metadata also used as observations')
        data=path.read_bytes()
        check(hashlib.sha256(data).hexdigest()==spec['sha256'],'metadata digest mismatch: '+self.file)
        check(token(spec['basis']),'missing lookup basis')
        self.on=spec['on']
        self.add=spec['add']
        ignored=spec.get('ignore',{})
        for fields in (self.on,self.add,ignored):
            check(type(fields) is dict and all(map(token,fields.keys())) and all(map(token,fields.values())),
                  'metadata column names and ignore reasons must be explicit')
        check(self.on and self.add and self.on.keys()<=set(headers),'missing fact key or metadata attributes')
        excluded=set(profile['keys'])|{profile[k] for k in ('metric','value','unit')}
        check(self.add.keys()<=set(columns)-excluded,'metadata may supply only non-key attributes or QC')
        sep=spec.get('delimiter',',')
        enc=spec.get('encoding','utf-8-sig')
        check(sep in (',',';','\t'),'unsupported metadata separator')
        reader=csv.reader(io.StringIO(data.decode(enc,errors='strict'),newline=''),delimiter=sep,strict=True)
        names=next(reader,[])
        classified=list(self.on.values())+list(self.add.values())+list(ignored)
        check(names and all(map(token,names)) and len(names)==len(set(names))
              and len(classified)==len(set(classified)) and set(classified)==set(names),
              'metadata headers must each serve exactly one purpose')
        self.rows={}
        self.used=Counter()
        self.stats=dict(file=self.file,sha256=spec['sha256'],headers=names,basis=spec['basis'],
                        on=self.on,add=self.add,ignored=ignored,encoding=enc,delimiter=sep,blank_lines=[])
        prev=reader.line_num
        for cells in reader:
            start,prev=prev+1,reader.line_num
            if not cells:
                self.stats['blank_lines'].append(start)
                continue
            check(len(cells)==len(names),f'bad metadata width at {self.file}:{start}')
            row=dict(zip(names,cells))
            key=key_at(row,self.on.values(),f'{self.file}:{start}')
            if key in self.rows:
                raise ValueError(f'nonunique metadata key at {self.file}:{self.rows[key][0]},{start}')
            self.rows[key]=(start,prev,{dest:row[src] for dest,src in self.add.items()})

    def validate_mapping(self,mapping,p):
        # A joined ID must be present in the cleaning key, not just an ignored label.
        check(self.on.keys()<={mapping['map'][k] for k in p['keys']},
              'carry every fact join column through the sample key')

    def match(self,raw,file,start):
        key=key_at(raw,self.on,f'{file}:{start}')
        check(key in self.rows, f'no exact metadata key at {file}:{start}')
        self.used[key]+=1
        return key,self.rows[key]

    def finish(self,n):
        check(sum(self.used.values())==n,'incorrect metadata join cardinality')
        self.stats.update(rows=len(self.rows),matched_rows=n,matched_keys=len(self.used),
                          unused_rows=[v[0] for k,v in self.rows.items() if k not in self.used],
                          repeated_matches=n-len(self.used))
        return self.stats

    def link(self,cell,m,raw,key,meta):
        start,end,fields=meta
        parents={}
        for dest,src in m['map'].items():
            parents[dest]=dict(file=cell['file'],start=cell['start'],end=cell['end'],
                               field=src,raw=raw[src])
        for dest,src in self.add.items():
            parents[dest]=dict(file=self.file,start=start,end=end,field=src,raw=fields[dest])
        for dest,value in m['fixed'].items():
            parents[dest]=dict(fixed=value,basis=m['basis'])
        cell.update(parents=parents,join_key=list(key),metadata_start=start)


def independent_check(folder,index,spec,audit):
    """Re-read both CSVs by physical location. Cross-check via sorted keys, not row order."""
    def rows(info,name):
        with (folder/name).open(encoding=info['encoding'],newline='') as f:
            it=csv.reader(f,delimiter=info['delimiter'],strict=True)
            names=next(it)
            end=it.line_num
            result={}
            for vals in it:
                start,end=end+1,it.line_num
                if vals:result[start]=(end,dict(zip(names,vals)))
        return result
    links=0
    staged={}
    for src in spec['inputs']:
        if 'lookup' not in src:continue
        name=src['file']
        info=index['inputs'][name]
        meta=info['lookup']
        left=rows(info,name)
        right=rows(meta,meta['file'])
        keys=sorted((tuple(r[c] for c in meta['on'].values()),n) for n,(_,r) in right.items())
        staged[name]=(src,left,right,meta,keys)
    if not staged:return
    fixes={(fix['file'],fix['line'],fix['field']):fix['after'] for fix in index['repairs']}
    for cell,entry in zip(index['cells'],audit):
        name=cell['file']
        if name not in staged:continue
        src,left,right,meta,keys=staged[name]
        end,obs=left[cell['start']]
        key=tuple(obs[k] for k in meta['on'])
        slot=bisect_left(keys,(key,0))
        check(slot<len(keys) and keys[slot]==(key,cell['metadata_start']) and end==cell['end'],
              'source or metadata location changed')
        mend,details=right[cell['metadata_start']]
        m=src['records'][cell['mapping']]
        want=dict(m['fixed'])
        for dest,field in m['map'].items():
            raw=obs[field]
            want[dest]=fixes.get((name,cell['start'],field),raw)
            check(raw==cell['parents'][dest]['raw'],'wrong raw observation')
        for dest,field in meta['add'].items():
            want[dest]=details[field]
            check(mend==cell['parents'][dest]['end'] and details[field]==cell['parents'][dest]['raw'],
                  'wrong metadata parent')
        check(want==entry['raw'],'incorrect metadata or expanded record')
        links+=1
    check(links==sum(len(left)*len(src['records']) for src,left,*_ in staged.values()),
          'lost joined entries')

def impact(index,audit,file,first):
    """Direct dependencies plus other members of the affected duplicate groups."""
    first=int(first)
    matched={k:v['lookup'] for k,v in index['inputs'].items()
             if v.get('lookup',{}).get('file')==file}
    check(matched,'unknown metadata file')
    found=any(first in info['unused_rows'] for info in matched.values())
    affected=set()
    direct=set()
    for cell,a in zip(index['cells'],audit):
        if cell['file'] in matched and cell['metadata_start']==first:
            direct.add(a['start'])
            if all(k.strip() for k in a['key']):affected.add(tuple(a['key']))
    check(found or direct,'not the first line of a metadata record')
    records=[]
    for cell,a in zip(index['cells'],audit):
        if a['start'] in direct or tuple(a['key']) in affected:
            records.append(dict(source=cell['file'],line=cell['start'],field=cell['field'],
                long_start=a['start'],route=a['route'],key=a['key'],reasons=a['reasons'],
                relation='direct' if a['start'] in direct else 'same_cleaning_key'))
    return dict(file=file,start=first,direct=len(direct),additional=len(records)-len(direct),
                records=records,scope='current keys only; changing identity or rules requires a full rerun')
