"""Audit the final visible figure using its registered bytes and on-slide coordinates."""
def inspect(number,data,coords,canvas,pdf):
    try:
        from PIL import Image,ImageStat,ImageChops
        from io import BytesIO
        import fitz
        with fitz.open(pdf) as doc:
            page=doc[number-1]
            sx,sy=page.rect.width/canvas[0],page.rect.height/canvas[1]
            x,y,w,h=coords
            rect=fitz.Rect(x*sx,y*sy,(x+w)*sx,(y+h)*sy)
            if rect.width<36 or rect.height<28:raise ValueError('small exhibit')
            choices=[im for im in page.get_image_info() if (fitz.Rect(im['bbox']) & rect).get_area()>.5*rect.get_area()]
            if len(choices)!=1:raise ValueError('unresolved or moved exhibit')
            img=choices[0]
            drift=max(abs(a-b) for a,b in zip(rect,img['bbox']))
            pix=page.get_pixmap(matrix=fitz.Matrix(3,3),clip=rect,alpha=False,annots=True)
        rendered=Image.frombytes('RGB',(pix.width,pix.height),pix.samples)
        expected=Image.open(BytesIO(data))
        if 'A' in expected.getbands() and expected.getchannel('A').getextrema()!=(255,255):raise ValueError('Transparency requires manual review')
        size=(144,112)
        a,b=[im.convert('RGB').resize(size,Image.Resampling.LANCZOS) for im in (expected,rendered)]
        difference=sum(ImageStat.Stat(ImageChops.difference(a,b)).sum)
        ink=sum(ImageStat.Stat(ImageChops.invert(a)).sum)
        relative=difference/max(1,ink)
        # A missing point occupies very few pixels. Inspect each 8x8 cell too.
        diff=ImageChops.difference(a,b)
        density=ImageChops.invert(a)
        tiles=[]
        for i in range(0,size[0],8):
            for j in range(0,size[1],8):
                box=i,j,i+8,j+8
                num=sum(ImageStat.Stat(diff.crop(box)).sum)
                den=max(0.02*8*8*3*255,sum(ImageStat.Stat(density.crop(box)).sum))
                tiles.append((num/den,i//8,j//8))
        peak,ix,iy=max(tiles)
        reasons=[]
        if drift>1:reasons.append('placement')
        if relative>0.25:reasons.append('rendered_region')
        if peak>0.60:reasons.append('localized_difference')
        if ink<3*size[0]*size[1]:reasons.append('too little contrast to compare')
        region=[rect.x0+rect.width*(ix+t)/18 if j==0 else rect.y0+rect.height*(iy+t)/14
                for t in (0,1) for j in (0,1)]
        return dict(page=number,inspect_region_pt=[round(x,3) for x in region],expected_pt=[round(x,3)for x in rect],pdf_pt=[round(x,3)for x in img['bbox']],
          max_drift_pt=round(drift,4),pixel_error_over_ink=round(relative,5),peak_local=round(peak,5),tile0_xy=[ix,iy],issues=reasons)

    except Exception as exc:
        return dict(page=number,issues=['manual panel review: '+str(exc)])
