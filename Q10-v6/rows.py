"""Connect a plotted category and its printed value to the same PDF table row."""
import re, unicodedata

def words(text):
    # A spacing acute is sometimes extracted separately from its base letter.
    s=unicodedata.normalize('NFKC',text.replace('´','\u0301')).strip()
    return ' '.join(s.split())

def row_name(display,full):
    label=words(display)
    raw=words(full)
    return bool(label and (label==raw or raw.startswith(label+' ')))

def basis(line):
    x,y,w,h=line['bbox']
    dx,dy=line['dir']
    return (dx*(x+w)+dy*(y+h))/2,(dx*(y+h)-dy*(x+w))/2

def bind(page,spec):
    """Only complete, one-line PDF cells. Preserve the exact row reference on each point."""
    cells=[]
    for block in page.get_text('dict',flags=0)['blocks']:
        for item in block.get('lines',[]):
            label=''.join(s['text'] for s in item['spans']).strip()
            cells.append(dict(text=label,bbox=item['bbox'],dir=item['dir']))
    bindings=[]
    for name,value in spec['points']:
        pairs=[]
        for h in cells:
            if not row_name(name,h['text']):continue
            x,y=basis(h)
            for v in cells:
                if v['text']!=value+spec['unit'] or h['dir']!=v['dir']:continue
                a,b=basis(v)
                if a>x and abs(b-y)<=2:
                    pairs.append(dict(label=name,heading=h,cell=v,column=a,row=b))
        if len(pairs)!=1:
            raise ValueError(f'{name}: {len(pairs)} row matches on p.{page.number+1}. Review the table; use native editing if ambiguous.')
        bindings.append(pairs[0])
    if not bindings:raise ValueError('at least one point required')
    if len({tuple(x['heading']['bbox']) for x in bindings})!=len(bindings):
        raise ValueError('different categories resolve to the same row')
    if len({tuple(x['cell']['dir']) for x in bindings})!=1:
        raise ValueError('mixed reading directions')
    cols=[x['column'] for x in bindings]
    if max(cols)-min(cols)>8:
        raise ValueError('confirm all values belong to one column')
    return bindings
