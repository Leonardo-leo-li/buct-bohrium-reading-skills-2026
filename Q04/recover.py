"""Local, single-writer checkpoints, not signatures or a replacement for replay."""
import hashlib
import json
import sys
import re
import shutil
import sqlite3
import time
import os
from pathlib import Path
from source import dump, read_json, sha


def fingerprint(v):
    # Distinguish Decimal("0.1") from the string "0.1" and from integers.
    # The validated JSON plan contains no user-defined object instances.
    return hashlib.sha256(repr(v).encode('utf8')).hexdigest()


def signatures(p,digest,code):
    rules={k:v for k,v in p.items() if k not in ('label','scale')}
    env=[sys.implementation.name,sys.version,sys.platform,
         sqlite3.sqlite_version]
    shared=dict(snapshot=digest,rules=fingerprint(rules),environment=env,
                reader=code['source.py'],driver=code['run.py'],cache=code['recover.py'])
    return shared,dict(summary=code['distribution.py']),dict(
        renderer=code['figure.py'],style=fingerprint([p.get('scale','linear'),p.get('label',p.get('value'))]))


def atomic(path,obj):
    tmp=path.with_name('.'+os.urandom(16).hex()+'.tmp')
    dump(tmp,obj)
    tmp.replace(path)


def regular(file):
    return file.is_file() and not file.is_symlink() and file.stat().st_size>0


class Run:
    labels=('prepare','ingest_clean','analyse','plot','report','publish')
    def __init__(self,work):
        self.work=work
        self.data=dict(run_id=os.urandom(16).hex(),status='running',events=[])
        self.started=time.perf_counter()
        self.chain={}
        self.files={}
        self.invalid=False
        if work is not None:
            if work.is_symlink():
                raise ValueError('use a dedicated directory, not a symlink')
            work.mkdir(parents=True,exist_ok=True)
            marker=work/'workflow-v1'
            if not any(work.iterdir()):
                with marker.open('x',encoding='ascii') as f:
                    f.write('sqlite-report-v1')
            if not regular(marker) or marker.read_text(encoding='ascii')!='sqlite-report-v1':
                raise ValueError('WORK must be new or a dedicated v1 checkpoint directory')
            self.path=work/('run-'+self.data['run_id']+'.json')
            self.log=self.path.with_suffix('.jsonl')
        self.start('prepare')

    def start(self,name):
        self.last=time.perf_counter()
        self.data['events'].append(dict(stage=name,state='running'))
        if self.work is not None:
            # A killed process leaves a readable prefix; the final .json is authoritative.
            with self.log.open('a',encoding='utf8') as stream:
                stream.write(json.dumps(dict(stage=name,elapsed_s=self.last-self.started))+'\n')

    def end(self,state='computed',**extra):
        self.data['events'][-1].update(state=state,seconds=round(time.perf_counter()-self.last,6),**extra)

    def finish(self,exc=None):
        if exc is None:
            self.data['status']='complete'
        else:
            event=self.data['events'][-1]
            event['state']='failed'
            stage=event['stage']
            self.data.update(status='failed',failed_stage=stage,
                             unavailable=list(self.labels[self.labels.index(stage):]),
                             error=type(exc).__name__+': '+str(exc)[:360])
        self.data.update(elapsed_s=round(time.perf_counter()-self.started,6))
        if self.work is not None:
            atomic(self.path,self.data)

    def load(self,name,files,out,inputs):
        if self.invalid:
            return 'upstream rebuilt'
        receipt=self.work/(name+'.json')
        if not regular(receipt):
            return 'no checkpoint'
        try:
            meta=read_json(receipt)
            old=meta['inputs']
            changed=[k for k,v in inputs.items() if old.get(k)!=v]
            if changed or old!=inputs:
                return 'changed: '+(', '.join(changed) or 'dependency list')
            if not re.fullmatch(name+'-[a-f0-9]{32}',meta['version']):
                return 'invalid version'
            loc=self.work/meta['version']
            if not loc.is_dir() or loc.is_symlink() or set(meta['hashes'])!=set(files):
                return 'incomplete artifact list'
            payload={}
            for f in files:
                if not regular(loc/f):
                    return 'damaged: '+f
                payload[f]=(loc/f).read_bytes()
                if hashlib.sha256(payload[f]).hexdigest()!=meta['hashes'][f]:
                    return 'damaged: '+f
        except (ValueError,KeyError,TypeError,AttributeError,OSError,OverflowError,RecursionError):
            return 'unreadable checkpoint'
        for f in files:
            (out/f).write_bytes(payload[f])
        return meta['hashes']

    def stage(self,name,files,out,inputs,calculate,restore):
        self.start(name)
        if self.work is None:
            value=calculate()
            self.end(files=list(files))
            return value
        deps=dict(inputs,upstream=self.chain)
        result=self.load(name,files,out,deps)
        reason=None if isinstance(result,dict) else result
        self.data['events'][-1].update(reason=reason,inputs=deps)
        value=calculate() if reason else restore()
        hashes={f:sha(out/f) for f in files} if reason else result
        if reason:
            self.invalid=True
            version=name+'-'+os.urandom(16).hex()
            dest=self.work/version
            dest.mkdir()
            for f in files:
                shutil.copyfile(out/f,dest/f)
            atomic(self.work/(name+'.json'),dict(version=version,inputs=deps,hashes=hashes))
        self.files.update(hashes)
        self.chain=dict(self.chain,**{name:fingerprint((inputs,hashes))})
        self.end('computed' if reason else 'reused',files=hashes)
        return value
