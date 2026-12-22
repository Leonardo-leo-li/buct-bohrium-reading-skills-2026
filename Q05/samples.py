"""Stream static SVG visibility probes. No input file is modified."""
import sys,json,base64
from series import svg,dump,require,unique

if __name__=='__main__':
    if sys.argv[1:]==['map']:
        json.loads(sys.stdin.buffer.read().decode('utf-8-sig'),object_pairs_hook=unique)
        sys.exit(0)
    data=json.load(sys.stdin)
    raw=base64.b64decode(data['svg'],validate=True)
    root,ids=svg(raw)
    elements=data['elements']
    require(1<=len(elements)<=100,'check in batches of 1 to 100')
    require(len(raw)*(len(elements)+1)<=24000000,'split large visibility checks')
    def encode():return base64.b64encode(dump(root)).decode('ascii')
    result=[encode()]
    seen=set()
    for row in elements:
        k=row['id']
        require(k not in seen and k in ids,'unknown or repeated id '+k)
        seen.add(k)
        el=ids[k]
        require(row['shape'] in ('rect','path','circle','ellipse','polygon','polyline','line') and
                el.tag.split('}')[-1]==row['shape'],'require simple matching geometry')
        require('display' not in el.attrib,'explicit display needs review')
        el.set('display','none')
        result.append(encode())
        del el.attrib['display']
    require(encode()==result[0],'probe mutated drawing')
    json.dump(result,sys.stdout)
