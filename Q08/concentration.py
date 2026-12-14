"""Standalone second check for an explicitly authorised molar-unit change.
Usage: python concentration.py "0.0124±0.0008 M (SD)" "12.4±0.8 mM (SD)"
"""
import re,sys
from decimal import Decimal, localcontext

def molar(s):
    m=re.fullmatch(r'(\d{1,30}(?:\.\d{1,30})?)\s*±\s*(\d{1,30}(?:\.\d{1,30})?)\s*(M|mM|[μµu]M|nM)\s*\((SD|SEM)\)',s.strip())
    if not m:raise ValueError('Unsupported notation or missing dispersion label')
    v,e,u,kind=m.groups()
    shift={'M':0,'mM':-3,'µM':-6,'μM':-6,'uM':-6,'nM':-9}[u]
    with localcontext() as ctx:
        ctx.prec=70
        return Decimal(v).scaleb(shift),Decimal(e).scaleb(shift),kind

def equal(before,after):
    return molar(before)==molar(after)
if __name__=='__main__':
    if len(sys.argv)!=3:raise SystemExit(__doc__)
    ok=equal(*sys.argv[1:])
    print('equivalent' if ok else 'not equivalent')
    raise SystemExit(0 if ok else 1)

