"""Extract top-level SVG fragments for press.js from a replayed draft."""
import sys,json
from series import ET,require,dump
root=ET.fromstring(sys.stdin.buffer.read())
require(not (root.text or '').strip(),'unexpected content outside layers')
root.text=None
parts=[]
for el in root:
    require(not (el.tail or '').strip(),'unexpected mixed content between layers')
    el.tail=None
    parts.append([el.get('id'),dump(el).decode().split('\n',1)[1]])
del root[:]
empty=dump(root).decode().strip().split('\n',1)[1]
require(empty.endswith('/>'),'unexpected XML')
print(json.dumps([empty[:-2]+'>',parts]))
