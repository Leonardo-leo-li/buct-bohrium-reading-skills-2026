"""Optional, explicit template copy without a single unreferenced printer preference."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys,hashlib,json,re
from seminar import xml,need
from native_talk import save
def digest(data):return hashlib.sha256(data).hexdigest()

def copy(src,dst):
    need(src.suffix.lower()==dst.suffix.lower()=='.pptx' and not dst.exists(),'new PPTX required')
    raw=src.read_bytes()
    from io import BytesIO
    with ZipFile(BytesIO(raw)) as z:
        parts={n:z.read(n) for n in z.namelist()}
        need(len(parts)==len(z.namelist()),'duplicate part')
    printers=[n for n in parts if n.lower().endswith('.bin')]
    need(len(printers)==1 and re.fullmatch(r'ppt/printerSettings/printerSettings[0-9]+\.bin',printers[0]),
         'only a single standard printer settings part is supported')
    printer=printers[0]
    rel='ppt/_rels/presentation.xml.rels'
    types='[Content_Types].xml'
    ct=xml(parts[types])
    need(b'macroenabled' not in parts[types].lower() and b'vbaproject' not in parts[types].lower(),'use a macro-free template')
    fmt=[x for x in ct if x.get('Extension')=='bin' and x.get('ContentType')==
         'application/vnd.openxmlformats-officedocument.presentationml.printerSettings']
    need(len(fmt)==1,'unrecognized printer content')
    ct.remove(fmt[0])
    rels=xml(parts[rel])
    matches=[x for x in rels if x.get('Type','').endswith('/printerSettings') and x.get('Target')==printer[4:]]
    need(len(matches)==1 and not matches[0].get('TargetMode'),'unrecognized printer link')
    root=xml(parts['ppt/presentation.xml'])
    need(not any(matches[0].get('Id') in e.attrib.values() for e in root.iter()),'linked printer settings')
    need(not any(n.endswith('.rels') and n!=rel and b'printerSettings' in v for n,v in parts.items()),'shared printer settings')
    rels.remove(matches[0])
    parts[rel]=save(rels)
    parts[types]=save(ct)
    del parts[printer]
    with ZipFile(dst,'x',ZIP_DEFLATED) as z:
        for n,b in parts.items():z.writestr(n,b)
    with ZipFile(dst) as z:
        need(set(parts)==set(z.namelist()) and all(z.read(n)==b for n,b in parts.items()),'copy mismatch')
    print(json.dumps(dict(original=digest(raw),copy=digest(dst.read_bytes()),removed=printer,updated=[types,rel])))
if __name__=='__main__':copy(*map(Path,sys.argv[1:]))
