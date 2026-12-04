"""Private offline design studies. No production imports, network, or delivery."""
from PIL import Image,ImageDraw,ImageFilter,ImageFont
from pathlib import Path
import math,random,hashlib,os
A=Path(os.getenv('PH_DRAFT_ASSETS',Path(__file__).with_name('assets')))
O=Path(os.getenv('PH_DRAFT_OUTPUT',Path(__file__).with_name('output'))); O.mkdir(parents=True,exist_ok=True)
W,H=1080,1440
G='#f3c877'; T='#f4f4f1'; M='#a7b3bb'
SHIELD=Path(os.getenv('PH_DRAFT_SHIELD',Path(__file__).resolve().parents[2] / 'assets' / 'prop_hunter_shield_logo.png'))
ONLY_BACKGROUNDS = os.getenv('PH_DRAFT_BACKGROUNDS_ONLY') == '1'
DATA={
 'mlb':dict(ton=(5,25,24),light='#7ae3bb',series='DIAMOND SERIES',prop='Hits',cut='Over 0.5 Hits',stats=('L5  4/5','L10  7/10','L15  11/15'),steps=['Over 0.5 Hits','Over 1.5 Hits','Over 2.5 Hits','Over 3.5 Hits'],players=[('Shohei Ohtani','ohtani.real','Dodgers','lad'),('Aaron Judge','judge.real','Yankees','nyy'),('Juan Soto','soto.real','Mets','nym'),('Bobby Witt Jr.','witt.real','Royals','kc')]),
 'wnba':dict(ton=(28,9,24),light='#ff9f87',series='HARDWOOD SERIES',prop='Points',cut='Over 19.5 Points',stats=('L5  4/5','L10  8/10','L15  11/15'),steps=['Over 16.5 Points','Over 19.5 Points','Over 22.5 Points','Over 25.5 Points'],players=[('Caitlin Clark','clark','Fever','ind'),('A’ja Wilson','wilson','Aces','lv'),('Sabrina Ionescu','ionescu','Liberty','ny'),('Napheesa Collier','collier','Lynx','min')]),
}
FONT='/usr/share/fonts/truetype/open-sans/OpenSans-'
def ff(n,s='Bold'):return ImageFont.truetype(FONT+s+'.ttf',n)
TELEGRAM_BADGE_BOX = (754, 1316, 1040, 1365)


def draw_telegram_footer(im, sport):
 x0,y0,x1,y1=TELEGRAM_BADGE_BOX
 d=ImageDraw.Draw(im)
 ink=DATA[sport]['light']
 d.rounded_rectangle(TELEGRAM_BADGE_BOX,radius=18,fill='#0a121b',outline=ink,width=2)
 x,y=x0+19,y0+12
 d.polygon([(x,y+9),(x+29,y),(x+23,y+23),(x+14,y+17),(x+10,y+21),(x+10,y+13)],fill=ink)
 d.line([(x+10,y+13),(x+23,y+5),(x+14,y+17)],fill='#0a121b',width=2)
 d.text((x0+62,(y0+y1)//2),'@prophunter',font=ff(25,'BoldItalic'),fill=T,anchor='lm')


def stadium(sport,c):
 rgb=Image.new('RGB',(W,H)); d=ImageDraw.Draw(rgb); base=c['ton']; rnd=random.Random(741 if sport=='mlb' else 897)
 for y in range(H):
  f=.45+1.12*math.exp(-((y-790)/485)**2)
  d.line((0,y,W,y),tuple(round(z*f) for z in base))
 # sweeping stadium grandstands with light banks
 for n,y in enumerate((290,370,474,588,705)):
  d.arc((-370,y-260,1450,y+520),19,161, fill=tuple(min(255,b+19+n*3) for b in base),width=3)
 for i in range(2200):
  x=rnd.randrange(W); y=rnd.randrange(215,790)
  if (y-505)**2/340**2 + (x-540)**2/990**2 > .26:
   k=rnd.randrange(7,38);d.point((x,y),tuple(min(255,b+k) for b in base))
 glow=Image.new('RGBA',(W,H)); g=ImageDraw.Draw(glow)
 for x in (93,988):
  for j in range(6):
   k=x+(j-2.5)*15
   g.ellipse((k-14,383,k+14,409),fill=c['light'])
 rgb=Image.alpha_composite(rgb.convert('RGBA'),glow.filter(ImageFilter.GaussianBlur(24)));d=ImageDraw.Draw(rgb)
 for x in (93,988):
  for j in range(6):
   k=x+(j-2.5)*15;d.ellipse((k-2,394,k+2,398),fill=c['light'])
 if sport=='mlb':
  d.polygon([(0,918),(540,757),(1080,918),(1080,1440),(0,1440)],fill='#0e2d27')
  for x in range(-400,1300,155):d.polygon([(540,775),(x,1440),(x+40,1440)],fill='#133a2d')
  d.polygon([(540,854),(806,1025),(540,1238),(274,1025)],fill='#473525')
  d.polygon([(540,907),(734,1026),(540,1182),(346,1026)],fill='#0f3128')
  d.line([(540,1238),(81,943)],fill='#777865',width=3); d.line([(540,1238),(1001,943)],fill='#777865',width=3)
  for x,y in [(540,854),(806,1025),(540,1238),(274,1025)]:d.polygon([(x,y-8),(x+11,y),(x,y+8),(x-11,y)],fill='#b6ae90')
  d.ellipse((516,1013,564,1038),fill='#554335')
 else:
  court=[(280,810),(800,810),(1150,1440),(-70,1440)];d.polygon(court,fill='#42221e')
  for i in range(19):
   u=i/18;d.line((280+520*u,810,-70+1220*u,1440),fill='#563027',width=3)
  for y in range(836,1440,33): d.line((280-(y-810)*.55,y,800+(y-810)*.55,y),fill='#361a20',width=1)
  d.line([(301,820),(778,820),(1042,1439)],fill='#9d6755',width=4);d.line([(301,820),(38,1439)],fill='#9d6755',width=4)
  d.ellipse((442,1020,637,1131),outline='#a06453',width=4);d.line((175,1074,905,1074),fill='#a06453',width=4)
 return Image.alpha_composite(rgb,Image.new('RGBA',(W,H),(0,0,9,58)))
def get(name):
 im=Image.open(A/f'{name}.png').convert('RGBA')
 if im.getchannel('A').getextrema()[0]>=250:raise ValueError(f'No alpha on {name}')
 if im.getbbox() is None:raise ValueError(f'No visible asset {name}')
 return im.crop(im.getbbox())
def render(sport,kind):
 c=DATA[sport]; light=c['light']; p=c['players']; im=stadium(sport,c);d=ImageDraw.Draw(im)
 def t(x,y,s,n,color=T,a='mm',style='Bold'):
  d.text((x,y),s,font=ff(n,style),fill=color,anchor=a)
 def art(sprite,x,y,w,h,top=False):
  o=sprite.copy(); o.thumbnail((w,h),Image.Resampling.LANCZOS)
  im.alpha_composite(o,(x-o.width//2,y if top else y-o.height//2))
 def panel(x,y,u,v,col=light):
  q=[(x+17,y),(u-17,y),(u,y+15),(u,v-15),(u-17,v),(x+17,v),(x,v-15),(x,y+15)]
  d.polygon(q,fill='#0a121b',outline=col,width=2)
  d.line(q[:2],fill=col,width=3)
 def crest(i,x,y,s):
  art(get(sport+p[i][3]),x,y,s,s)
 def portrait(i,x,y,w,h,top=False):
  art(get(p[i][1]),x,y,w,h,top)
 sh=Image.open(SHIELD).convert('RGBA'); sh.thumbnail((452,144)); im.alpha_composite(sh,((W-sh.width)//2,14))
 panel(53,38,172,140); art(get(sport),112,89,85,70)
 panel(850,49,1027,114,G); t(938,80,'ENTWURF',20,G)
 t(540,168,c['series']+({'Cross':'  /  MEHRERE SPIELE','Lottery':'  /  LONGSHOTS'}.get(kind,'')),20,light,style='ExtraBold')
 panel(145,188,935,273,G);t(540,228,kind.upper(),53,G,style='ExtraBoldItalic')
 t(540,307,'OFFLINE QA  ·  BEISPIELDATEN  ·  KEIN TIPP',23,M,style='ExtraBold')
 if kind in ('Single','Ladder','Builder'):
  panel(42,339,1038,506,light)
  crest(0,218,402,90);crest(1,862,402,90)
  if kind=='Builder':
   t(540,400,'SAME GAME',27,G);t(540,451,'BEISPIEL-MATCHUP',19,M)
  else:
   t(540,415,'VS',56,G,style='ExtraBoldItalic')
  t(218,473,p[0][2],22);t(862,473,p[1][2],22)
 if kind=='Single':
  panel(35,548,1045,1032)
  portrait(0,254,588,448,379,True)
  d.line((494,570,494,1008),fill=light,width=2)
  t(525,623,p[0][0],44,T,'lm','ExtraBoldItalic')
  t(526,706,c['prop'].upper(),24,light,'lm')
  panel(520,748,838,847);t(679,796,c['cut'],28)
  panel(857,748,1015,847,G);t(936,796,'1.84',40,G)
  for i,v in enumerate(c['stats']): t(610+(i%2)*230,894+(i//2)*47,v,27,light,'lm')
  panel(44,1061,1035,1163,G);t(83,1110,'EINSATZ · BEISPIEL',27,M,'lm');t(988,1110,'1.00u',40,G,'rm')
 elif kind=='Ladder':
  panel(35,548,480,1162)
  portrait(0,257,610,434,410,True)
  panel(52,1048,463,1145,G); t(257,1098,p[0][0],35,G,style='ExtraBoldItalic')
  for i,(market,odd) in enumerate(zip(c['steps'],(1.71,2.14,3.10,4.35))):
   y=548+i*157;panel(505,y,1045,y+138)
   t(530,y+34,f'STUFE {i+1}',21,light,'lm');t(530,y+90,market,31,T,'lm')
   t(1015,y+88,f'{odd:.2f}',40,G,'rm')
 else:
  ix=(0,1) if kind=='Builder' else (0,1,2,3)
  odds=([2.62,2.93,3.15,3.78] if kind=='Lottery' else [1.82,1.94,2.09,2.27])[:len(ix)]
  top=541 if len(ix)==2 else 365; pitch=215 if len(ix)==2 else 164
  for i,ai in enumerate(ix):
   y=top+i*pitch; ht=pitch-17
   panel(39,y,1041,y+ht)
   h=ht-22; portrait(ai,166,y+ht//2,182,h)
   crest(ai,291,y+ht//2,57)
   d.line((340,y+16,340,y+ht-16),fill=light,width=2)
   t(369,y+ht*.34,p[ai][0],32,T,'lm','ExtraBoldItalic')
   title=c['steps'][2+i%2] if kind=='Lottery' else c['cut'] if i%2==0 else c['steps'][1]
   t(369,y+ht*.69,title,26,light,'lm')
   t(1003,y+ht*.53,f'{odds[i]:.2f}',42,G,'rm')
  panel(44,1059,1035,1163,G)
  t(77,1094,'BERECHNETE BEISPIELQUOTE',24,light,'lm')
  t(77,1135,'KEINE BUCHMACHERQUOTE',19,M,'lm')
  t(992,1108,f'{math.prod(odds):.2f}',45,G,'rm')
 panel(40,1194,1040,1274,G);t(78,1232,'AUSWERTUNG',22,G,'lm');t(1000,1232,'NICHT FREIGEGEBEN  /  OFFLINE QA',23,T,'rm')
 t(540,1340,'PROP HUNTER  //  DESIGNSTUDIE',22,M,style='ExtraBold')
 draw_telegram_footer(im,sport)
 path=O/f'PROP_HUNTER_{sport.upper()}_{kind}_MASTER_ENTWURF.png'
 tmp=path.with_suffix('.tmp'); im.convert('RGB').save(tmp,format='PNG',optimize=True); tmp.replace(path)
 print(path,flush=True)
def main():
 if not ONLY_BACKGROUNDS and hashlib.sha256(SHIELD.read_bytes()).hexdigest() != 'd1776d7d2660910b562864e55928a5b533ce0bb3a51e65df1209bf0f794c509c':
  raise ValueError('The authentic approved Prop Hunter shield must be supplied locally')
 for sport,conf in DATA.items():
  try:
   stadium(sport,conf).convert('RGB').save(O.parent/f'{sport}_master_base.png',optimize=True)
   if ONLY_BACKGROUNDS: continue
   seen={hashlib.sha256((A/f'{r[1]}.png').read_bytes()).digest() for r in conf['players']}
   if len(seen)!=4: raise ValueError('duplicate portrait bytes')
   for r in conf['players']: get(r[1]);get(sport+r[3])
   for k in ('Single','Ladder','Builder','Cross','Lottery'):render(sport,k)
  except Exception as e: raise RuntimeError(f'{sport} draft failed') from e


if __name__ == '__main__':
 main()
