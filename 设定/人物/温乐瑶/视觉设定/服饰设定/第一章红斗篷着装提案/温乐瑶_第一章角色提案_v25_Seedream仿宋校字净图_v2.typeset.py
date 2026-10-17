from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = Path(__file__).resolve().parent
SOURCE = HERE / '历史版本/温乐瑶_第一章角色提案_v25_Seedream用户原图.png'
CLEAN = HERE / '历史版本/温乐瑶_第一章角色提案_v25_Seedream去水印中间稿.png'
OUT = HERE / '温乐瑶_第一章角色提案_v25_Seedream仿宋校字净图_v2.png'
base = Image.open(SOURCE).convert('RGB')
original = np.array(base)
allowed = Image.new('L', base.size, 0)
a = ImageDraw.Draw(allowed)
# Restore only the watermark area using the first imagegen cleanup, with soft edges.
box = (2260, 1603, 2558, 1679)
mask = Image.new('L', base.size, 0)
ImageDraw.Draw(mask).rectangle(box, fill=255)
mask = mask.filter(ImageFilter.GaussianBlur(5))
clean = Image.open(CLEAN).convert('RGB').resize(base.size, Image.Resampling.LANCZOS)
base = Image.composite(clean, base, mask)
a.rectangle((2235,1578,2576,1696),fill=255)

# Exact typesetting is authorized by the user; preserve the original calligraphic title.
FONT=str(HERE.parents[5] / '创作工作台/工具资源/字体/fandol/FandolFang-Regular.otf')
def font(sz): return ImageFont.truetype(FONT,sz)
assert font(30).getname()[0] == 'FandolFang'
# 2026-10-11 user correction: use FangSong instead of Song; preserve title.
labels = [
 ((240,178,300,290),'外披',38,'vertical','#151515'),
 ((807,178,867,290),'内搭',38,'vertical','#151515'),
 ((1590,127,1640,419),'回眸·柔顺披发',37,'vertical','#151515'),
 ((1223,374,1498,419),'桃花刺绣',31,'left','#151515'),
 ((1223,660,1498,704),'交领厚衣',31,'left','#151515'),
 ((1223,950,1498,998),'软褶搭接裙',31,'left','#151515'),
 ((1223,1234,1498,1277),'绯边短靴',31,'left','#151515'),
 ((1223,1576,1498,1620),'桃夭铃',39,'left','#8d1114'),
 ((1223,1623,1505,1664),'粉玉浅雕·红绳系左踝',27,'left','#151515'),
 ((2302,422,2530,471),'白玉桃花梳',31,'left','#151515'),
 ((2300,1006,2530,1058),'背面发式',31,'left','#151515'),
 ((1577,1578,1717,1618),'绯红',31,'center','#151515'),
 ((1725,1578,1865,1618),'暖白',31,'center','#151515'),
 ((1875,1578,2015,1618),'深青',31,'center','#151515'),
 ((2025,1578,2165,1618),'枣红',31,'center','#151515'),
 ((2180,1578,2330,1618),'暖白玉',31,'center','#151515'),
]
arr=np.array(base)
ink=np.zeros(arr.shape[:2],np.uint8)
for (x0,y0,x1,y1),text,size,align,color in labels:
    region=arr[y0:y1,x0:x1]
    local=(region.min(axis=2)<220).astype(np.uint8)*255
    local=cv2.dilate(local,np.ones((3,3),np.uint8),iterations=1)
    ink[y0:y1,x0:x1]=local
    a.rectangle((x0,y0,x1,y1),fill=255)
arr=cv2.inpaint(arr,ink,4,cv2.INPAINT_TELEA)
base=Image.fromarray(arr)
d=ImageDraw.Draw(base)
for (x0,y0,x1,y1),text,size,align,color in labels:
    f=font(size)
    if align=='vertical':
        step=(y1-y0)/len(text)
        for i,ch in enumerate(text):
            d.text(((x0+x1)/2,y0+step*(i+.5)),ch,font=f,fill=color,anchor='mm')
    else:
        while d.textlength(text,font=f)>x1-x0-3:
            size-=1; f=font(size)
        w=d.textlength(text,font=f)
        x=(x0+x1-w)/2 if align=='center' else x0+1
        bounds=d.textbbox((0,0),text,font=f)
        y=(y0+y1-(bounds[3]-bounds[1]))/2-bounds[1]
        d.text((x,y),text,font=f,fill=color)
base.save(OUT)
changed=np.any(np.array(base)!=original,axis=2)
assert not np.any(changed & (np.array(allowed)==0)), 'Unexpected changes outside edit regions'
assert base.size==(2576,1696)
print(OUT)
print('Pixels changed:',int(changed.sum()),'; untouched:',round(100*(1-changed.mean()),2),'%')
