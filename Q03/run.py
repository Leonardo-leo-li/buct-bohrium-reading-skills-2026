from figure import chart
from source import main,dump
from inverse_audit import readback


def solve(out,p,meta,units):
    groups,caption=chart(out,p,units)
    inverse=readback(out)
    dump(out/'quality.json',dict(persisted_inverse=inverse,input_rows=meta['records'],status=meta['status'],
         unit_count=len(units),rechecked_svg_points=len(units),groups=len(groups),
         layout=p.get('layout','wide'),renderer_review='render and inspect the actual output at its target size; never shrink wide charts to fit single columns'))


if __name__=='__main__': main(solve,('scale','label','layout','allow_offset'))
