"""Sample-level descriptive profiles, computed once per clean dataset."""
from collections import defaultdict
from fractions import Fraction
from statistics import mean
from source import dump, exact_unit, finite_display, materialize, standard_deviation


def profile(name,pairs,empty):
    if not pairs:
        return dict(group=name,n=0,status=empty[name],mean=None,mean_exact=None,
                    sd=None,sd_ratio=None,min=None,q1=None,median=None,q3=None,
                    max=None,flagged_ids=[],fences=None)
    pairs.sort()
    xs=[x for x,_ in pairs]
    n=len(xs)
    def quartile(k):
        i,r=divmod((n-1)*k,4)
        return xs[i]+(xs[i+1]-xs[i])*r/4 if r else xs[i]
    q1,med,q3=map(quartile,(1,2,3))
    half=Fraction(3,2)*(q3-q1)
    bounds=[q1-half,q3+half]
    flags=[s for x,s in pairs if x<bounds[0] or x>bounds[1]]
    mu=mean(xs)
    sd=standard_deviation(xs) if n>1 else None
    def display(x):
        try:
            return finite_display(x)
        except ValueError:
            return None
    return dict(group=name,n=n,mean=finite_display(mu),mean_exact=str(mu),
                sd=finite_display(sd) if sd is not None else None,
                sd_ratio=str(sd) if sd is not None else None,
                min=finite_display(xs[0]),q1=display(q1),median=display(med),
                q3=display(q3),max=finite_display(xs[-1]),flagged_ids=flags,
                fences=list(map(display,bounds)),quartiles_exact=list(map(str,(q1,med,q3))))


def analyse(out,p,meta,audit,units):
    materialize(out,audit,units)
    buckets=defaultdict(list)
    for u in units:
        buckets[u['group']].append((exact_unit(u),u['sample']))
    stats=[profile(g,buckets[g],meta.get('empty_group_reasons',{})) for g in p['groups']]
    dump(out/'distribution.json',stats)
    return stats
