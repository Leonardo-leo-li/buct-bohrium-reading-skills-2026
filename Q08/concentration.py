"""Standalone second check for an explicitly authorised molar-unit change.
Usage: python concentration.py "0.0124±0.0008 M (SD)" "12.4±0.8 mM (SD)"
"""
import re,sys
from decimal import Decimal, localcontext

def reading(s):
    m=re.fullmatch(r'(\d{1,30}(?:\.\d{1,30})?)\s*±\s*(\d{1,30}(?:\.\d{1,30})?)\s*(M|mM|[μµu]M|nM)\s*\((SD|SEM)\)',s.strip())
    if not m:raise ValueError('Unsupported notation or missing dispersion label')
    v,e,u,kind=m.groups()
    shift={'M':0,'mM':-3,'µM':-6,'μM':-6,'uM':-6,'nM':-9}[u]
    terms=(v,e)
    with localcontext() as ctx:
        ctx.prec=70
        return tuple(Decimal(t).scaleb(shift) for t in terms),kind,terms,shift

def molar(s):
    vals,kind,_,_ = reading(s)
    return vals[0],vals[1],kind

def compare(before,after):
    av,ak,at,au=reading(before)
    bv,bk,bt,bu=reading(after)
    if av!=bv or ak!=bk: return "not equivalent"
    changed=False
    ambiguous=False
    for x,y,xt,yt in zip(av,bv,at,bt):
        if xt==yt and au==bu: continue
        # A nonzero whole number ending in zero does not declare how many of
        # those zeros are significant. Do not manufacture a resolution.
        if (x and "." not in xt and xt.endswith("0")
                or y and "." not in yt and yt.endswith("0")):
            ambiguous=True
        elif x.as_tuple().exponent != y.as_tuple().exponent:
            changed=True
    if changed: return "numerically equivalent; precision_changed"
    if ambiguous: return "numerically equivalent; precision_ambiguous"
    return "equivalent"

def equal(before,after):
    return compare(before,after)=="equivalent"
if __name__=='__main__':
    if len(sys.argv)!=3:raise SystemExit(__doc__)
    try:
        status=compare(*sys.argv[1:])
    except ValueError as exc:
        print("review required: "+str(exc),file=sys.stderr)
        raise SystemExit(2)
    print(status)
    raise SystemExit(0 if status=="equivalent" else 1)

