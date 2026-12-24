import datetime
import html
import json
import math

from . import data as D
from . import naming as E
from . import sets as S
from . import stood_out as SO
from . import words as W

VERSION = 18

# The groups, in page order: (id, heading, heading when the stick was not on a bar, the graphs in it, in order).
# Moving a graph to another group is a change to this table only.
GROUPS = [
    ('path', 'Bar path', 'Height', ('hgt', 'side', 'front')),
    ('fatigue', 'Speed by rep', 'Speed by rep', ('bars', 'speed')),
    ('sticking', 'Sticking point', 'Sticking point', ('vh',)),
    ('reps', 'Rep by rep', 'Rep by rep', ('panel',)),
]

CSS = r"""
:root{color-scheme:light;--page:#f3f3f1;--bg:#fff;--ink:#191919;--ink2:#5f5f5f;--grid:#e7e7e7;--axis:#bdbdbd;--grey:#9c9c9c;--mark:#f47230;
 --line:#e2e2df;--acc:#2370cd;--acc-ink:#fff;--soft:#eef4fc;
 --r0:#84b9f3;--r1:#0e3d7e;--band:rgba(37,125,224,.10);--bandsel:rgba(244,114,48,.18);--s0:#f7b48a;--s1:#7a2604;--c1:#257de0;--c2:#f47230}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#101010;--bg:#1b1b1b;--ink:#efefef;--ink2:#a3a3a3;--grid:#303030;--axis:#555;
 --grey:#777;--mark:#e76624;--line:#2c2c2c;--acc:#338ced;--acc-ink:#0b0b0b;--soft:#16243a;
 --r0:#1757ac;--r1:#cce3fd;--band:rgba(51,140,237,.16);--bandsel:rgba(231,102,36,.25);--s0:#8f3d14;--s1:#ffd9bd;--c1:#338ced;--c2:#e76624}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%;--pbar:68px;scroll-padding-top:8px;scroll-padding-bottom:calc(var(--pbar) + env(safe-area-inset-bottom) + 8px)}
body{margin:0;background:var(--page);color:var(--ink);font:15px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;overflow-wrap:anywhere}
main{max-width:760px;margin:0 auto;padding:8px max(12px,env(safe-area-inset-right)) calc(var(--pbar) + env(safe-area-inset-bottom) + 24px) max(12px,env(safe-area-inset-left))}
a{color:var(--acc)}.back{display:inline-flex;align-items:center;min-height:40px;font-size:14px;text-decoration:none}
h1{font-size:22px;line-height:1.2;margin:2px 0 2px;font-weight:650}h2{font-size:17px;margin:0;font-weight:650;line-height:1.25}
h3{font-size:15px;margin:0;font-weight:650;line-height:1.25}.info h4{font-size:13px;margin:10px 0 2px;font-weight:650}
.when{color:var(--ink2);font-size:13px;margin:0 0 10px}
.sets{display:flex;gap:6px;overflow-x:auto;margin:0 -12px 12px;padding:0 12px 2px;-webkit-overflow-scrolling:touch}
.chip{flex:none;display:flex;flex-direction:column;align-items:center;justify-content:center;min-width:72px;min-height:48px;padding:4px 10px;border-radius:10px;
 border:1px solid var(--line);background:var(--bg);color:var(--ink);text-decoration:none;font-size:15px;font-weight:600;line-height:1.15;font-variant-numeric:tabular-nums}
.chip small{font-size:11px;font-weight:400;color:var(--ink2)}.chip.on{background:var(--acc);border-color:var(--acc);color:var(--acc-ink)}.chip.on small{color:var(--acc-ink)}
.card{background:var(--bg);border:1px solid var(--line);border-radius:14px;padding:12px;margin:12px 0;min-width:0}
.ch{display:flex;gap:8px;align-items:flex-start;justify-content:space-between}
.cs{color:var(--ink2);font-size:13px;margin:2px 0 8px}
.ans{font-size:14px;background:var(--soft);border-radius:8px;padding:6px 10px;margin:6px 0 4px}
.gr{margin-top:14px;padding-top:12px;border-top:1px solid var(--line);min-width:0}
.ib{flex:none;width:40px;height:40px;margin:-8px -6px 0 0;border-radius:50%;border:0;background:transparent;color:var(--acc);font:600 15px/1 Georgia,serif;
 display:flex;align-items:center;justify-content:center;cursor:pointer}
.ib span{display:flex;align-items:center;justify-content:center;width:24px;height:24px;border-radius:50%;border:1.5px solid currentColor;font-style:italic}
.ib[aria-expanded=true] span{background:var(--acc);color:var(--acc-ink);border-color:var(--acc)}
.info{background:var(--soft);border-radius:10px;padding:2px 12px 10px;margin:0 0 10px;font-size:14px}
.info p{margin:0}.ic{margin-top:10px;min-height:36px;font:inherit;font-size:13px;padding:4px 12px;border-radius:9px;border:1px solid var(--line);background:var(--bg);color:var(--ink)}
.tiles{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:0}
.tile{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:8px 10px;min-width:0}
.tile .k{font-size:12px;color:var(--ink2)}.tile .v{font-size:22px;font-weight:650;line-height:1.15;margin-top:2px}.tile .v small{font-size:13px;font-weight:500;color:var(--ink2)}
.tile .x{font-size:12px;color:var(--ink2);margin-top:1px}.tile.wide{grid-column:span 2}.tile.wide .v{font-size:19px}
.tile .v.flag::before{content:"";display:inline-block;width:10px;height:10px;border-radius:2px;background:var(--c2);margin-right:6px;vertical-align:2px}
.stood{list-style:none;margin:6px 0 0;padding:0}.stood li{border-top:1px solid var(--line)}.stood li:first-child{border-top:0}
.stood a{display:flex;gap:10px;align-items:baseline;padding:9px 0;color:var(--ink);text-decoration:none}
.stood a::before{content:"";flex:none;width:7px;height:7px;border-radius:50%;background:var(--acc);transform:translateY(-1px)}
.stood a::after{content:"\203A";margin-left:auto;color:var(--ink2);padding-left:6px}
button{font:inherit}.btn{font-size:12.5px;min-height:36px;padding:4px 12px;border-radius:9px;border:1px solid var(--line);background:transparent;color:var(--ink)}
.btn.on{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.opts{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.stat{font-size:13px;margin:6px 0 0;min-height:1.4em;color:var(--ink2);font-variant-numeric:tabular-nums}
#panel{font-variant-numeric:tabular-nums}
canvas{width:100%;display:block;touch-action:manipulation}
canvas.drag{touch-action:pan-y;cursor:ew-resize;-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
.sr{position:absolute;width:1px;height:1px;margin:-1px;padding:0;border:0;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
#hWrap{position:relative;border-radius:8px}#hWrap:focus-within{outline:2px solid var(--mark);outline-offset:2px}
.num{font-variant-numeric:tabular-nums}
.pl{margin:4px 0;font-size:14px}.pl small{color:var(--ink2)}.ph{display:flex;gap:8px;align-items:baseline}.ph span{color:var(--ink2);font-size:13px}
.tw{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:right;padding:6px;border-bottom:1px solid var(--grid);white-space:nowrap;font-variant-numeric:tabular-nums}
th{font-weight:600;color:var(--ink2);font-size:12px}th:first-child,td:first-child{text-align:left}
details.fold{background:var(--bg);border:1px solid var(--line);border-radius:14px;margin:12px 0}
details.fold>summary{cursor:pointer;font-weight:650;font-size:15px;padding:12px;min-height:44px;list-style:none;display:flex;justify-content:space-between}
details.fold>summary::after{content:"+";color:var(--ink2);font-weight:400;font-size:20px;line-height:1}details.fold[open]>summary::after{content:"\2212"}
details.fold>div{padding:0 12px 12px}.about p{font-size:13px;color:var(--ink2);margin:0 0 8px}
details.sub{margin-top:10px;border-top:1px solid var(--line)}details.sub>summary{cursor:pointer;font-size:14px;font-weight:600;padding:10px 0;min-height:40px}
.scale{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--ink2);margin:6px 0 0;flex-wrap:wrap}
.scale i{display:inline-block;width:80px;height:8px;border-radius:4px}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--ink2);margin:6px 0 0}.legend span{display:inline-flex;align-items:center;gap:6px}
.legend i{display:inline-block;width:12px;height:10px;border-radius:3px}.legend i.dash{height:0;border-top:2px dashed var(--ink);border-radius:0;width:16px}
.cmp,.times{table-layout:fixed}.cmp td,.cmp th,.times th,.times td{white-space:normal;padding:6px 4px}
.cmp th:first-child{width:38%;text-align:left;padding-left:0}.cmp thead th:not(:first-child),.cmp th[colspan]{color:var(--ink);font-size:13px}
.cmp th[colspan]{background:var(--soft);padding-left:6px}.cmp td{font-size:14px;font-weight:600}
.times caption{text-align:left;font-weight:600;padding:12px 0 4px}.times tr:has([aria-pressed=true]){background:var(--soft)}
.times tbody tr{cursor:pointer}.times th:first-child{width:22%;padding:2px 0}
.times button{width:100%;min-height:36px;padding:2px;background:none;border:1px solid var(--axis);border-radius:8px;color:var(--ink);cursor:pointer}
.times button[aria-pressed=true]{background:var(--acc);color:var(--acc-ink);border-color:var(--acc)}
.times i{display:block;background:var(--acc);height:5px;border-radius:3px;margin-top:3px}.times td:nth-child(odd) i{background:var(--ink2)}
.warn{font-size:13px;margin:8px 0;padding:8px 10px;border-radius:10px;border:1px solid var(--mark);background:var(--bg)}
.how{font-size:13px;margin:8px 0;color:var(--ink2)}
.player{position:fixed;left:0;right:0;bottom:0;z-index:10;background:var(--bg);border-top:1px solid var(--line);
 padding:8px max(12px,env(safe-area-inset-right)) calc(8px + env(safe-area-inset-bottom)) max(12px,env(safe-area-inset-left))}
.pin{max-width:760px;margin:0 auto;display:grid;grid-template-columns:auto 1fr auto 1fr auto;align-items:center}
.pin>.pg{display:flex;align-items:center;gap:4px}.pin>#play{grid-column:3}.pin>.pr{grid-column:5}
.pb{flex:none;min-width:44px;height:44px;padding:0 8px;border-radius:10px;border:1px solid var(--line);background:transparent;color:var(--ink);font-size:22px;line-height:1}
.pb:disabled{opacity:.3}#play{width:64px;min-width:64px;height:48px;background:var(--acc);border-color:var(--acc);color:var(--acc-ink);font-size:18px}
#spd{font-size:15px;width:48px;min-width:48px;padding:0;font-variant-numeric:tabular-nums}
#prev,#next{width:40px;min-width:40px;padding:0}
.repl{flex:none;width:88px;text-align:center;line-height:1.15;font-variant-numeric:tabular-nums;overflow:hidden}.repl b{display:block;font-size:14px;white-space:nowrap}.repl small{display:block;font-size:12px;color:var(--ink2);white-space:nowrap}
#clock{flex:none;width:52px;text-align:right;font-variant-numeric:tabular-nums;font-size:12px;line-height:1.25;color:var(--ink2)}
"""

JS = r"""
const D=__DATA__;
const $=id=>document.getElementById(id);
const N=D.t.length, fs=D.fs, BAR=D.on_bar==='yes';
let xs=1, tx=1, i=0, playing=false, mult=1, overlay=false, sel=-1, last=null, sc=true, cmp=null, fresh=false;
const css=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();
function hex(c){c=c.replace('#','');return [0,2,4].map(k=>parseInt(c.substr(k,2),16));}
function mix(a,b,f){a=hex(css(a));b=hex(css(b));return 'rgb('+a.map((x,j)=>Math.round(x+(b[j]-x)*f)).join(',')+')';}
const repCol=k=>mix('--r0','--r1',k/Math.max(1,D.reps.length-1));
const zAt=j=>D.up[j]!=null?D.up[j]:D.height[j];
const vTop=Math.max(0.3,...D.reps.map(r=>r.peak??0));
const spdCol=v=>mix('--s0','--s1',Math.max(0,Math.min(1,v/vTop)));
const M4=r=>r.m4!=null?r.m4:r.mean;
// the set's best rep (the fastest full rep, its speed sure or doubtful: 2026-12-06, lift-closed-fixes 3) and its last
const fullK=D.reps.map((r,k)=>k).filter(k=>!D.reps[k].partial);
// (2026-12-08, lift-sides) a set done one side at a time: the reps are the sides by the runs' sizes (time order), each
// side has its own best and last, and "best vs last" is the side that slowed the more (as the sheet's row)
const SIDES=(D.sides&&D.sides.length>1&&D.sides.reduce((a,b)=>a+b,0)===D.reps.length)?D.sides:null;
const sideOf=k=>{if(!SIDES)return 0;let c=0;for(let s=0;s<SIDES.length;s++){c+=SIDES[s];if(k<c)return s;}return SIDES.length-1;};
const bestOf=ks=>ks.filter(k=>M4(D.reps[k])!=null).reduce((m,k)=>m<0||M4(D.reps[k])>M4(D.reps[m])?k:m,-1);
const SB=[],SL=[];(SIDES||[0]).forEach((_,s)=>{const ks=fullK.filter(k=>sideOf(k)===s);SB.push(bestOf(ks));SL.push(ks.length?ks[ks.length-1]:-1);});
let worst=0,wl=-1;SB.forEach((b,s)=>{if(b<0||SL[s]<0||M4(D.reps[SL[s]])==null)return;const l=1-M4(D.reps[SL[s]])/M4(D.reps[b]);if(l>wl){wl=l;worst=s;}});
const bestK=SB[worst],lastK=SL[worst];
const sideW=k=>SIDES?', side '+(sideOf(k)+1):'';
const cmpCol=k=>css(k===cmp[0]?'--c1':'--c2');
const cmpName=k=>'rep '+D.reps[k].no+sideW(k)+(D.reps[k].partial?' (partial)':k===bestK?' (best)':k===lastK?' (last)':'');
const [counted,downName,upName]=__LABELS__;
const down={dir:'Down',name:downName,keys:['low','pb','low_v','low_pk']};
const up={dir:'Up',name:upName,keys:['seconds','pt','mean','peak']};
const phases=D.order==='up-first'?[up,down]:[down,up];
const metrics=['Duration (s)','Gap after (s)','Mean (m/s)','Peak (m/s)'];
const num=(v,d=2)=>v==null?'–':v.toFixed(d);
const repLabel=r=>'Rep '+r.no+(counted?' of '+D.reps.length:'');
function speedNote(r){
  const why=r.low_why;
  const reason=why==='no lowering'?'no paired downward movement':why==='height not closed'?'uncertain height':
    why==='outside the reps'?'overlaps setup, put-down or a break':why==='ends in an impact'?'ends in an impact':
    why?.startsWith('rep doubtful')?'doubtful speed':'';
  const notes=[];
  if(!r.speed_sure||!counted)notes.push('Speed doubtful');
  if(r.mean==null||r.peak==null)notes.push('Upward speed '+(r.mean==null&&r.peak==null?'unknown':'incomplete'));
  if(r.low_v==null||r.low_pk==null)notes.push('Downward speed '+(r.low_v==null&&r.low_pk==null?'unknown':'incomplete')+(reason?' ('+reason+')':''));
  return notes.join(' · ');}
// each rep's stretch of readings: its closed cycle where there is one, else its lift and as long again after it
const win=D.reps.map(r=>{let a,b;if(r.c0!=null){a=r.c0;b=r.c1;}else{a=r.start-0.3;b=r.end+(r.end-r.start)+0.3;}
  return [Math.max(0,Math.round(a*fs)),Math.min(N-1,Math.round(b*fs))];});
function repAt(j){for(let k=0;k<win.length;k++)if(j>=win[k][0]&&j<=win[k][1])return k;return -1;}
function repLift(j){const t=D.t[j];return D.reps.findIndex(r=>t>=r.start&&t<=r.end);}
const on=(id,f)=>{const e=$(id);if(e)e.onclick=f;};
if(!D.reps.length&&$('scale'))$('scale').style.display='none';
const scrub=$('scrub');scrub.max=Math.max(0,N-1);
// the two strips are the scrub bar: a sideways drag moves the time; an up-and-down swipe that starts on them still
// scrolls the page (touch-action: pan-y; nothing moves until the finger has gone 8 px sideways, and a swipe the browser
// takes for scrolling is let go); a mouse drags at once. A tap on a rep's band picks that rep; elsewhere it moves there.
const TPAD=30,tEnd=()=>Math.max(1,D.t[N-1]||1);
let dragging=false;
function goto(j){fresh=false;i=Math.max(0,Math.min(N-1,j));if(sel>=0&&(i<win[sel][0]||i>win[sel][1])){sel=-1;}last=null;draw();}
function scrubber(cv){let st=null;
  const at=e=>{const b=cv.getBoundingClientRect();return Math.round((e.clientX-b.left-TPAD)/(b.width-TPAD-6)*tEnd()*fs);};
  const end=()=>{st=null;dragging=false;};
  cv.addEventListener('pointerdown',e=>{if(e.button>0)return;st={id:e.pointerId,x:e.clientX,y:e.clientY,on:e.pointerType==='mouse'};
    if(st.on){try{cv.setPointerCapture(e.pointerId);}catch(_){}dragging=true;goto(at(e));e.preventDefault();}});
  cv.addEventListener('pointermove',e=>{if(!st||e.pointerId!==st.id)return;
    if(!st.on){const dx=Math.abs(e.clientX-st.x),dy=Math.abs(e.clientY-st.y);
      if(dx>8&&dx>dy){st.on=true;dragging=true;try{cv.setPointerCapture(e.pointerId);}catch(_){}}else if(dy>8){st=null;return;}else return;}
    goto(at(e));e.preventDefault();});
  cv.addEventListener('pointerup',e=>{if(!st||e.pointerId!==st.id)return;
    if(!st.on){const j=Math.max(0,Math.min(N-1,at(e))),t=D.t[j],k=D.reps.findIndex(r=>t>=r.start&&t<=r.end);if(k>=0){cmp=null;pick(k);}else goto(j);}end();});
  cv.addEventListener('pointercancel',end);cv.addEventListener('lostpointercapture',()=>{if(st&&st.on)end();});}
scrubber($('hgt'));scrubber($('speed'));
scrub.addEventListener('keydown',e=>{const k={ArrowLeft:-0.2,ArrowDown:-0.2,ArrowRight:0.2,ArrowUp:0.2,PageDown:-2,PageUp:2}[e.key];
  if(k!=null){goto(i+k*fs);e.preventDefault();}else if(e.key==='Home'){goto(0);e.preventDefault();}else if(e.key==='End'){goto(N-1);e.preventDefault();}});
scrub.oninput=()=>goto(+scrub.value);
const cbs=[...document.querySelectorAll('.cmpb')];
if(bestK<0||bestK===lastK)cbs.forEach(b=>b.style.display='none');
cbs.forEach(b=>b.onclick=()=>{cmp=cmp?null:[bestK,lastK];draw();});
function pick(k){fresh=false;if(cmp&&k>=0){if(!cmp.includes(k))cmp=[cmp[1],k];draw();return;}cmp=null;sel=k;if(k>=0)i=win[k][0];last=null;draw();}
// the bottom bar: play, a step back and forward through the reps ("All" is the whole set), the speed, the time
function step(d){const n=D.reps.length;if(!n)return;cmp=null;let k=sel;
  if(k<0)k=d>0?0:-1;else k+=d;if(k>=n)k=n-1;pick(k);}
on('prev',()=>step(-1));on('next',()=>step(1));
const SPEEDS=[1,2,0.5];on('spd',()=>{mult=SPEEDS[(SPEEDS.indexOf(mult)+1)%3];const b=$('spd');b.textContent=(mult===0.5?'½':mult)+'×';b.setAttribute('aria-label','Replay speed '+mult+'x; tap to change');});
function setPlay(){const b=$('play');b.textContent=playing?'❚❚':'▶︎';b.setAttribute('aria-label',playing?'Pause':'Play');}
on('play',()=>{if(fresh){fresh=false;i=sel>=0?win[sel][0]:0;}playing=!playing;if(playing&&i>=N-1)i=0;if(playing&&sel>=0&&i>=win[sel][1])i=win[sel][0];last=null;setPlay();requestAnimationFrame(tick);});
on('sc',()=>{sc=!sc;$('sc').classList.toggle('on',sc);draw();});
on('ov',()=>{overlay=!overlay;$('ov').classList.toggle('on',overlay);draw();});
on('xs',()=>{xs=xs>1?1:3;$('xs').classList.toggle('on',xs>1);$('xs').textContent=xs>1?'Forward-and-back magnified ×3 (tap for true scale)':'Magnify forward-and-back ×3';draw();});
on('tx',()=>{tx=tx>1?1:5;$('tx').classList.toggle('on',tx>1);$('tx').textContent=tx>1?'Tilt magnified ×5 (tap for true scale)':'Magnify tilt ×5';draw();});
if($('tlD'))$('tlD').addEventListener('toggle',draw);
function tick(ts){if(!playing)return;if(last!=null&&!dragging)i+=(ts-last)/1000*fs*mult;last=ts;
  const stop=sel>=0?win[sel][1]:N-1;if(i>=stop){i=stop;playing=false;setPlay();}draw();if(playing)requestAnimationFrame(tick);}
function setup(cv){if(!cv.dataset.h)cv.dataset.h=cv.getAttribute('height');const r=window.devicePixelRatio||1,w=cv.clientWidth,h=+cv.dataset.h;cv.width=w*r;cv.height=h*r;cv.style.height=h+'px';
  const g=cv.getContext('2d');g.setTransform(r,0,0,r,0,0);g.clearRect(0,0,w,h);return [g,w,h];}
function txt(g,s,x,y,al,col,sz){g.fillStyle=col||css('--ink2');g.font=(sz||11)+'px system-ui,sans-serif';g.textAlign=al||'left';g.fillText(s,x,y);}
// extents: where the reps happen (getting the bar and putting it back may go off the picture)
let hmin=1e9,hmax=-1e9,fmin=-10,fmax=10,tmax=1;
win.forEach(([a,b])=>{tmax=Math.max(tmax,(b-a)/fs);for(let j=a;j<=b;j++){const z=zAt(j);hmin=Math.min(hmin,z);hmax=Math.max(hmax,z);
  if(D.fwd[j]!=null){fmin=Math.min(fmin,D.fwd[j]);fmax=Math.max(fmax,D.fwd[j]);}}});
if(hmin>hmax){for(let j=0;j<N;j++){hmin=Math.min(hmin,D.height[j]);hmax=Math.max(hmax,D.height[j]);}}
if(hmax-hmin<20){const m=(hmax+hmin)/2;hmin=m-10;hmax=m+10;}hmin-=5;hmax+=5;
const starts=win.map(([a])=>zAt(a)).sort((a,b)=>a-b);const midStart=starts.length?starts[starts.length>>1]:0;
function gridH(g,w,Y,pad){g.strokeStyle=css('--grid');g.lineWidth=1;const st=hmax-hmin>120?20:10;
  for(let z=Math.ceil(hmin/st)*st;z<=hmax;z+=st){g.beginPath();g.moveTo(pad,Y(z));g.lineTo(w-6,Y(z));g.stroke();txt(g,z.toFixed(0),pad-3,Y(z)+4,'right');}}
function colAt(j,k,lift){if(cmp)return cmpCol(k);return sc&&lift?spdCol(D.speed[j]):repCol(k);}
function ring(g,x,y,r){g.strokeStyle=css('--bg');g.lineWidth=4;g.beginPath();g.arc(x,y,r,0,7);g.stroke();g.strokeStyle=css('--ink');g.lineWidth=2;g.beginPath();g.arc(x,y,r,0,7);g.stroke();}
const stJ=k=>{const r=D.reps[k];return r&&r.st?Math.min(N-1,Math.round(r.st.t*fs)):-1;};
function drawSideBar(){const [g,w,h]=setup($('side'));if(w<10)return;const pad=30,top=8,bot=22;
  const s=Math.min((h-top-bot)/(hmax-hmin),(w-pad-10)/(xs*(fmax-fmin)+10));
  const cx=(w+pad)/2-((fmin+fmax)/2)*s*xs;const X=f=>cx+f*s*xs,Y=z=>h-bot-(z-hmin)*s;
  g.strokeStyle=css('--grid');g.lineWidth=1;g.beginPath();g.moveTo(X(0),top);g.lineTo(X(0),h-bot);g.stroke();gridH(g,w,Y,pad);
  g.strokeStyle=css('--ink2');g.lineWidth=2;g.beginPath();g.moveTo(w-10-10*s,h-8);g.lineTo(w-10,h-8);g.stroke();
  txt(g,'10 cm'+(xs>1?' up':''),w-14-10*s,h-4,'right');if(xs>1)txt(g,'forward drawn '+xs+'x',pad,h-4,'left');
  g.save();g.beginPath();g.rect(0,top,w,h-top-bot+4);g.clip();const cur=Math.floor(i);
  function seg(j0,j1,k,alpha,align){const z0=align?zAt(j0)-midStart:0;
    for(let j=j0+1;j<=j1;j++){const a=D.fwd[j-1],b=D.fwd[j];const ok=a!=null&&b!=null;const lift=D.speed[j]>0;
      g.globalAlpha=alpha;g.lineWidth=ok?(lift?(cmp?3:2.5):1.5):1.5;g.setLineDash(ok&&lift?[]:[5,4]);
      g.strokeStyle=ok?colAt(j,k,lift):css('--grey');g.beginPath();g.moveTo(X(ok?a:0),Y(zAt(j-1)-z0));g.lineTo(X(ok?b:0),Y(zAt(j)-z0));g.stroke();}
    g.globalAlpha=1;g.setLineDash([]);}
  function stm(k,upto,align){const j=stJ(k);if(j<0||j>upto||D.fwd[j]==null)return;const z0=align?zAt(win[k][0])-midStart:0;ring(g,X(D.fwd[j]),Y(zAt(j)-z0),5);}
  if(cmp){cmp.forEach(k=>{seg(win[k][0],win[k][1],k,1,true);});cmp.forEach(k=>stm(k,N,true));
    cmp.forEach(k=>{const [a,b]=win[k];let jt=-1;for(let j=a;j<=b;j++)if(D.fwd[j]!=null&&(jt<0||zAt(j)<zAt(jt)))jt=j;if(jt>=0)txt(g,String(D.reps[k].no),X(D.fwd[jt])+(k===cmp[0]?-8:8),Y(zAt(jt)-zAt(a)+midStart)+14,k===cmp[0]?'right':'left',css('--ink'),12);});
    g.restore();$('statS').textContent=cmpName(cmp[0])+' in blue, '+cmpName(cmp[1])+' in orange, both moved to start at the same height. Tap two bars in "Speed of each rep" to compare others.';return;}
  if(overlay){win.forEach(([a,b],k)=>{if(sel<0||k===sel)seg(a,b,k,1,true);});win.forEach((w_,k)=>{if(sel<0||k===sel)stm(k,N,true);});g.restore();
    $('statS').textContent='All reps laid on one another, each moved to start at the same height.';return;}
  win.forEach(([a,b],k)=>{if(b<cur&&(sel<0||k===sel))seg(a,b,k,0.25,false);if(a<=cur&&cur<=b){seg(a,cur,k,1,false);stm(k,cur,false);}});
  const f=D.fwd[cur],z=zAt(cur);g.fillStyle=f!=null?(sc?css('--ink'):css('--mark')):css('--bg');g.strokeStyle=f!=null?css('--bg'):css('--grey');g.lineWidth=2;
  g.beginPath();g.arc(X(f!=null?f:0),Y(z),7,0,7);g.fill();g.stroke();g.restore();
  const k=repAt(cur);let st;
  if(Y(z)>h-bot||Y(z)<top)st='The bar is off the picture (being picked up or put back).';
  else if(k<0)st='Between reps.';else if(f==null)st='Rep '+D.reps[k].no+': forward-and-back not known here.';
  else st='Rep '+D.reps[k].no+(D.speed[cur]>0?' · going up':' · coming down');$('statS').textContent=st;}
function drawSideTime(){const [g,w,h]=setup($('side'));if(w<10)return;const pad=30,top=8,bot=22;const T=Math.max(1,tmax);
  const X=t=>pad+t/T*(w-pad-10),Y=z=>h-bot-(z-hmin)/(hmax-hmin)*(h-top-bot);gridH(g,w,Y,pad);
  for(let s=0;s<=T;s+=(T>8?2:1))txt(g,s+' s',X(s),h-6,'center');const cur=Math.floor(i);
  const al=k=>overlay||cmp?zAt(win[k][0])-midStart:0;
  function seg(k,j1,alpha){const [a]=win[k];const z0=al(k);g.globalAlpha=alpha;
    for(let j=a+1;j<=j1;j++){const lift=D.speed[j]>0;g.strokeStyle=colAt(j,k,lift);g.lineWidth=lift?(cmp?3:2.5):1.5;g.setLineDash(lift?[]:[5,4]);
      g.beginPath();g.moveTo(X((j-1-a)/fs),Y(zAt(j-1)-z0));g.lineTo(X((j-a)/fs),Y(zAt(j)-z0));g.stroke();}g.globalAlpha=1;g.setLineDash([]);}
  function stm(k,upto){const j=stJ(k);if(j<0||j>upto)return;ring(g,X((j-win[k][0])/fs),Y(zAt(j)-al(k)),5);}
  if(cmp){cmp.forEach(k=>seg(k,win[k][1],1));cmp.forEach(k=>stm(k,N));
    $('statS').textContent=cmpName(cmp[0])+' in blue, '+cmpName(cmp[1])+' in orange, both moved to start at the same height.';return;}
  if(overlay){win.forEach((w_,k)=>{if(sel<0||k===sel)seg(k,w_[1],1);});win.forEach((w_,k)=>{if(sel<0||k===sel)stm(k,N);});$('statS').textContent='All reps laid on one another, each moved to start at the same height.';return;}
  win.forEach(([a,b],k)=>{if(b<cur&&(sel<0||k===sel))seg(k,b,0.25);if(a<=cur&&cur<=b){seg(k,cur,1);stm(k,cur);}});
  const k=repAt(cur);if(k>=0){const a=win[k][0];g.fillStyle=sc?css('--ink'):css('--mark');g.strokeStyle=css('--bg');g.lineWidth=2;g.beginPath();g.arc(X((cur-a)/fs),Y(zAt(cur)),6,0,7);g.fill();g.stroke();}
  $('statS').textContent=k<0?'Between reps (height '+zAt(cur).toFixed(0)+' cm).':'Rep '+D.reps[k].no+(D.speed[cur]>0?' · going up':' · coming down')+', height '+zAt(cur).toFixed(0)+' cm';}
function drawFront(){if(!BAR)return;const [g,w,h]=setup($('front'));if(w<10)return;const pad=30,top=8,bot=10;const cur=Math.floor(i);
  const s=(h-top-bot)/(hmax-hmin);const Y=z=>h-bot-(z-hmin)*s;gridH(g,w,Y,pad);
  const t=D.tilt[cur],sd=D.side[cur];let z=zAt(cur);const off=z<hmin||z>hmax;z=Math.max(hmin,Math.min(hmax,z));
  const L=(w-pad-34)/2,cx=(w+pad)/2+(sd!=null?Math.max(-L/2,Math.min(L/2,sd*tx*s)):0),a=t*tx*Math.PI/180;
  g.strokeStyle=css('--ink2');g.lineWidth=1;g.setLineDash([3,4]);g.beginPath();g.moveTo(cx-L,Y(z));g.lineTo(cx+L,Y(z));g.stroke();g.setLineDash([]);
  const tt=D.tilt_trusted;g.strokeStyle=tt?css('--ink'):css('--grey');g.setLineDash(tt?[]:[8,6]);g.lineWidth=4;g.lineCap='round';
  g.beginPath();g.moveTo(cx-L*Math.cos(a),Y(z)+L*Math.sin(a));g.lineTo(cx+L*Math.cos(a),Y(z)-L*Math.sin(a));g.stroke();
  g.setLineDash([]);g.fillStyle=css('--mark');g.beginPath();g.arc(cx,Y(z),5,0,7);g.fill();
  txt(g,'A',cx+L*Math.cos(a)+6,Y(z)-L*Math.sin(a)+4,'left',css('--ink'),12);txt(g,'B',cx-L*Math.cos(a)-6,Y(z)+L*Math.sin(a)+4,'right',css('--ink'),12);
  if(tx>1)txt(g,'tilt drawn 5x',pad,h-2,'left');
  const cm=100*D.bar_m*Math.sin(t*Math.PI/180);
  let st=(tt?'':'Not to be trusted: ')+(Math.abs(cm)<0.5?'ends level (within 0.5 cm)':'end '+(cm>0?'A':'B')+' '+Math.abs(cm).toFixed(1)+' cm higher')+', tilt '+t.toFixed(1)+'°. ';
  st+=sd!=null?'Side shift '+sd.toFixed(1)+' cm.':'';if(off)st+=' (The bar is above or below the picture.)';$('statF').textContent=st;}
function bands(g,X,y0,y1,ly){let lastX=-99;D.reps.forEach((r,k)=>{g.fillStyle=k===sel?css('--bandsel'):css('--band');g.fillRect(X(r.start),y0,Math.max(1,X(r.end)-X(r.start)),y1);
    const s=r.partial?'('+r.no+')':String(r.no),cx=(X(r.start)+X(r.end))/2;g.font='11px system-ui,sans-serif';const wd=g.measureText(s).width;
    if(cx-wd/2>lastX+3||k===sel){txt(g,s,cx,ly,'center',css('--ink'),11);lastX=cx+wd/2;}});}
// where the time marker, the clock and the slider stand: the start, on the first view (the pictures then show rep 1 whole)
const tI=()=>fresh?0:Math.floor(i);
function nowLine(g,X,h,y0,y1){const x=X(D.t[tI()]||0);g.strokeStyle=css('--mark');g.lineWidth=2;g.beginPath();g.moveTo(x,y0);g.lineTo(x,h-y1);g.stroke();return x;}
function drawSpeed(){const [g,w,h]=setup($('speed'));if(w<10)return;const pad=TPAD,T=tEnd();let vm=0.2;D.speed.forEach(v=>vm=Math.max(vm,Math.abs(v)));
  const X=t=>pad+t/T*(w-pad-6),Y=v=>h/2-v/vm*(h/2-16);bands(g,X,8,h-24,19);
  g.strokeStyle=css('--axis');g.beginPath();g.moveTo(pad,Y(0));g.lineTo(w-6,Y(0));g.stroke();
  txt(g,'0',pad-3,Y(0)+4,'right');txt(g,'up',pad-3,Y(vm*0.55)+4,'right',null,10);txt(g,'dn',pad-3,Y(-vm*0.55)+4,'right',null,10);
  g.strokeStyle=css('--r1');g.lineWidth=1.5;g.beginPath();for(let j=0;j<N;j++){const x=X(D.t[j]),y=Y(D.speed[j]);j?g.lineTo(x,y):g.moveTo(x,y);}g.stroke();
  const step=T>120?30:T>50?20:10;for(let s=0;s<=T;s+=step)txt(g,s+' s',Math.min(X(s),w-14),h-3,'center');
  nowLine(g,X,h,6,16);txt(g,'±'+vm.toFixed(1)+' m/s',w-8,h-14,'right');}
const zlo=hmin,zhi=hmax;
function drawHeight(){const [g,w,h]=setup($('hgt'));if(w<10)return;const pad=TPAD,top=22,bot=14,T=tEnd();
  const X=t=>pad+t/T*(w-pad-6),Y=z=>h-bot-(z-zlo)/(zhi-zlo)*(h-top-bot);bands(g,X,4,h-bot-4,15);
  const sp=zhi-zlo,ph=h-top-bot,st=[5,10,20,25,50,100,200,500].find(v=>v/sp*ph>=15)||1000;
  for(let z=Math.ceil(zlo/st)*st;z<=zhi;z+=st){g.strokeStyle=z===0?css('--axis'):css('--grid');g.lineWidth=1;g.beginPath();g.moveTo(pad,Y(z));g.lineTo(w-6,Y(z));g.stroke();txt(g,z.toFixed(0),pad-3,Y(z)+4,'right');}
  g.save();g.beginPath();g.rect(pad,top-2,w-pad,h-top-bot+4);g.clip();
  g.strokeStyle=css('--r1');g.lineWidth=1.5;g.beginPath();for(let j=0;j<N;j++){const x=X(D.t[j]),y=Y(zAt(j));j?g.lineTo(x,y):g.moveTo(x,y);}g.stroke();g.restore();
  const step=T>120?30:T>50?20:10;for(let s=step;s<T-step/3;s+=step)txt(g,s+' s',X(s),h-2,'center');
  const x=nowLine(g,X,h,2,bot),yc=Y(zAt(tI()));if(yc>=top-2&&yc<=h-bot+2){g.fillStyle=css('--mark');g.strokeStyle=css('--bg');g.beginPath();g.arc(x,yc,4.5,0,7);g.fill();g.stroke();}}
function curRep(){const cur=Math.floor(i);if(sel>=0)return sel;let k=repLift(cur);if(k<0)k=repAt(cur);return k;}
function drawTL(){if(!BAR||!$('tlD')||!$('tlD').open)return;const [g,w,h]=setup($('tl'));if(w<10)return;const pad=30,top=8,bot=18;const tt=D.tilt_trusted;
  let k=curRep();if(k<0)k=0;const r=D.reps[k];
  if(!r||!r.ln){txt(g,'Pick a rep to see its tilt and roll.',w/2,h/2,'center');$('statT').textContent='';return;}
  const L=r.ln,T=Math.max(0.1,L.t1-L.t0);let m=0;L.tilt.forEach(v=>m=Math.max(m,Math.abs(v)));
  // the range follows the TILT only (±10° unless the tilt needs more); a spin beyond it runs off the edge and is said
  const R=m<=10?10:m<=20?20:m<=45?45:90,st=R===10?5:R===20?10:15;
  const X=t=>pad+t/T*(w-pad-34),Y=v=>top+(R-Math.max(-R,Math.min(R,v)))/(2*R)*(h-top-bot);
  for(let v=-R;v<=R;v+=st){g.strokeStyle=v===0?css('--axis'):css('--grid');g.lineWidth=1;g.beginPath();g.moveTo(pad,Y(v));g.lineTo(w-34,Y(v));g.stroke();txt(g,(v>0?'+':'')+v+'°',pad-3,Y(v)+4,'right');}
  for(let t=0;t<=T+1e-6;t+=(T>4?1:0.5))txt(g,t+' s',X(t),h-4,'center');
  const n=L.tilt.length,tx_=q=>q/(n-1)*T;
  function line(a,col,dash){g.strokeStyle=col;g.lineWidth=2;g.setLineDash(dash);g.beginPath();a.forEach((v,q)=>{q?g.lineTo(X(tx_(q)),Y(v)):g.moveTo(X(tx_(q)),Y(v));});g.stroke();g.setLineDash([]);}
  line(L.spin,tt?css('--c1'):css('--grey'),tt?[]:[3,4]);line(L.tilt,tt?css('--ink'):css('--grey'),tt?[]:[8,6]);
  let yt=Y(L.tilt[n-1])+4,ys=Y(L.spin[n-1])+4;if(Math.abs(yt-ys)<12){const m_=(yt+ys)/2,up=L.tilt[n-1]>=L.spin[n-1];yt=m_+(up?-6:6);ys=m_+(up?6:-6);}
  txt(g,'tilt',w-30,yt,'left',css('--ink'),11);txt(g,'spin',w-30,ys,'left',css('--ink'),11);
  const t=D.t[tI()]||0;if(!fresh&&t>=L.t0&&t<=L.t1){const x=X(t-L.t0);g.strokeStyle=css('--mark');g.lineWidth=2;g.beginPath();g.moveTo(x,top);g.lineTo(x,h-bot);g.stroke();}
  const lo=Math.min(...L.tilt),hi=Math.max(...L.tilt),cm=100*D.bar_m*Math.sin((hi-lo)*Math.PI/180);
  $('statT').textContent=(tt?'':'Not to be trusted: ')+'Rep '+r.no+': tilt '+lo.toFixed(1)+'° to '+hi.toFixed(1)+'° (ends up to '+cm.toFixed(1)+' cm further apart in height); rolled '+Math.min(...L.spin).toFixed(0)+'° to '+Math.max(...L.spin).toFixed(0)+'°'+(Math.max(...L.spin.map(Math.abs))>R?' (beyond ±'+R+'° it runs along the edge)':'')+'. Scale ±'+R+'°.';}
// the slowdown mark's line: one level line a side (or a set), L % under that side's best rep, from the unrounded means (m4):
// the very line the sheet's "Past limit at rep" is held against (sheet.limit_rep, since 2026-12-11 the set's best, not the
// best rep before each rep).
const LIM=+D.limit>0?+D.limit:0, PAST=+(D.past||0);
function limitAt(q){const b4=fullK.filter(k=>sideOf(k)===sideOf(q)).filter(k=>M4(D.reps[k])!=null);if(!b4.length)return null;const s=b4.filter(k=>D.reps[k].speed_sure);return Math.max(...(s.length?s:b4).map(k=>M4(D.reps[k])))*(1-LIM/100);}
function drawBars(){const [g,w,h]=setup($('bars'));if(w<10)return;const n=D.reps.length;if(!n){txt(g,'No reps were counted.',w/2,h/2,'center');return;}
  const pad=30,top=18,bot=18;let vm=0.2;D.reps.forEach(r=>vm=Math.max(vm,M4(r)??0));vm*=1.15;const slot=(w-pad-6)/n,bw=Math.max(4,Math.min(24,slot-4));
  const Y=v=>h-bot-v/vm*(h-top-bot),st=vm>1.2?0.4:vm>0.6?0.2:0.1;
  for(let v=0;v<=vm;v+=st){g.strokeStyle=css('--grid');g.lineWidth=1;g.beginPath();g.moveTo(pad,Y(v));g.lineTo(w-6,Y(v));g.stroke();txt(g,v.toFixed(1),pad-3,Y(v)+4,'right');}
  const cur=cmp?-2:curRep();let lastX=-99;
  D.reps.forEach((r,k)=>{const x=pad+slot*(k+0.5),y=Y(M4(r)??0);const col=cmp&&cmp.includes(k)?cmpCol(k):css(LIM&&!r.partial&&limitAt(k)!=null&&M4(r)<limitAt(k)?'--c2':'--c1');g.fillStyle=col;g.strokeStyle=col;g.lineWidth=1.5;
    g.beginPath();if(g.roundRect)g.roundRect(x-bw/2,y,bw,Y(0)-y,[4,4,0,0]);else g.rect(x-bw/2,y,bw,Y(0)-y);
    if(M4(r)==null)txt(g,'–',x,y-4,'center');else if(r.partial){g.setLineDash([3,2]);g.stroke();g.setLineDash([]);}else g.fill();
    if(k===cur||(cmp&&cmp.includes(k))){g.strokeStyle=css('--ink');g.lineWidth=2;g.beginPath();g.moveTo(x-bw/2,Y(0)+5);g.lineTo(x+bw/2,Y(0)+5);g.stroke();}
    const lb=r.partial?'('+r.no+')':String(r.no);if(x-8>lastX||k===cur){txt(g,lb,x,h-2,'center',k===cur?css('--ink'):css('--ink2'),11);lastX=x+8;}
    if(SB.includes(k))txt(g,'best',x,y-5,'center',css('--ink'),10);});
  if(SIDES){let c=0;SIDES.slice(0,-1).forEach(n=>{c+=n;const x=pad+slot*c;g.strokeStyle=css('--ink2');g.lineWidth=1;g.setLineDash([2,3]);g.beginPath();g.moveTo(x,top);g.lineTo(x,h-bot);g.stroke();g.setLineDash([]);});
    let c2=0;SIDES.forEach((n,s)=>{txt(g,'side '+(s+1),pad+slot*(c2+n/2),top-6,'center',css('--ink2'),10);c2+=n;});}
  if(LIM){g.strokeStyle=css('--ink');g.lineWidth=1.5;g.setLineDash([5,3]);g.beginPath();let on_=false;
    D.reps.forEach((r,k)=>{const v=limitAt(k);if(v==null){on_=false;return;}if(k&&sideOf(k)!==sideOf(k-1))on_=false;const x0=pad+slot*k,x1=x0+slot;on_?g.lineTo(x0,Y(v)):g.moveTo(x0,Y(v));g.lineTo(x1,Y(v));on_=true;});
    g.stroke();g.setLineDash([]);}
  $('bars').onclick=e=>{const b=$('bars').getBoundingClientRect();const k=Math.floor((e.clientX-b.left-pad)/slot);if(k>=0&&k<n)pick(k);};}
function drawVH(){const [g,w,h]=setup($('vh'));if(w<10)return;const has=D.reps.map((r,k)=>k).filter(k=>D.reps[k].vh);
  if(!has.length){txt(g,'No lift had a height to draw against.',w/2,h/2,'center');$('statV').textContent='';return;}
  const pad=34,top=8,bot=20;let vm=0.2;has.forEach(k=>D.reps[k].vh.forEach(v=>vm=Math.max(vm,v)));vm*=1.08;
  const X=p=>pad+p/100*(w-pad-8),Y=v=>h-bot-Math.max(0,v)/vm*(h-top-bot),st=vm>1.2?0.4:vm>0.6?0.2:0.1;
  for(let v=0;v<=vm;v+=st){g.strokeStyle=css('--grid');g.lineWidth=1;g.beginPath();g.moveTo(pad,Y(v));g.lineTo(w-8,Y(v));g.stroke();txt(g,v.toFixed(1),pad-3,Y(v)+4,'right');}
  [[0,'bottom'],[50,'half-way'],[100,'top']].forEach(([p,s])=>txt(g,s,Math.min(Math.max(X(p),pad+18),w-20),h-4,'center'));
  const cur=cmp?-2:curRep();const show=cmp?cmp.filter(k=>D.reps[k].vh):has;
  function curve(k,bold){const r=D.reps[k];g.strokeStyle=cmp?cmpCol(k):repCol(k);g.lineWidth=bold?3:1.5;g.globalAlpha=cmp||bold||cur<0?1:0.45;g.setLineDash(r.partial?[4,3]:[]);
    g.beginPath();r.vh.forEach((v,q)=>{const x=X(q*100/(r.vh.length-1));q?g.lineTo(x,Y(v)):g.moveTo(x,Y(v));});g.stroke();g.setLineDash([]);g.globalAlpha=1;}
  show.forEach(k=>{if(k!==cur)curve(k,false);});if(show.includes(cur))curve(cur,true);
  show.forEach(k=>{const r=D.reps[k];if(r.st&&(cmp||k===cur||cur<0))ring(g,X(r.st.pct),Y(r.st.v),k===cur||cmp?5:3);});
  if(cmp)cmp.forEach(k=>{const r=D.reps[k];if(!r.vh)return;let q=0;r.vh.forEach((v,j)=>{if(v>r.vh[q])q=j;});txt(g,String(r.no),X(q*100/(r.vh.length-1)),Y(r.vh[q])+(k===cmp[0]?-6:15),'center',css('--ink'),12);});
  $('vh').onclick=e=>{const b=$('vh').getBoundingClientRect(),x=e.clientX-b.left,y=e.clientY-b.top;let best=-1,bd=1e9;
    has.forEach(k=>{const r=D.reps[k];r.vh.forEach((v,q)=>{const d=Math.hypot(X(q*100/(r.vh.length-1))-x,Y(v)-y);if(d<bd){bd=d;best=k;}});});if(best>=0&&bd<30)pick(best);};
  const r=cur>=0?D.reps[cur]:null;
  $('statV').textContent=cmp?cmpName(cmp[0])+' in blue, '+cmpName(cmp[1])+' in orange.':r?(r.vh?'Rep '+r.no+' in bold: '+(r.st?'slow spot '+r.st.pct+' % of the way up ('+r.st.cm.toFixed(0)+' cm), '+r.st.v.toFixed(2)+' m/s.':'no slow spot.'):'Rep '+r.no+': no height to draw against.'):'All reps. Press play or pick a rep to bring one forward.';}
function scale(){if(!$('grad'))return;const on_=sc&&!cmp;$('grad').style.background='linear-gradient(90deg,'+css('--s0')+','+css('--s1')+')';$('grad').style.opacity=on_?1:0.25;
  $('scaleHi').textContent=vTop.toFixed(2);}
const cells=(items,f,tag='td')=>items.map((x,k)=>'<'+tag+'>'+f(x,k)+'</'+tag+'>').join('');
const row=(name,items,f)=>'<tr><th scope="row">'+name+'</th>'+cells(items,f)+'</tr>';
function repBox(r){const v=D.speed[Math.floor(i)],p=Math.abs(v)<0.02?'near zero':v>0?'going up':'coming down';
  const kk=D.reps.indexOf(r);
  let s='<div class="ph"><b>'+repLabel(r)+(r.partial?' (partial)':'')+'</b><span>'+(sel<0&&!fresh?p:'')+(SIDES?' · side '+(sideOf(kk)+1):'')+(SB.includes(kk)?' · best':SL.includes(kk)?' · last':'')+'</span></div>';
  s+='<table class="cmp"><thead><tr><th>Phase</th>'+cells(phases,p=>p.name,'th')+'</tr></thead><tbody>';
  metrics.forEach((name,j)=>{s+=row(name,phases,p=>num(r[p.keys[j]]));});
  s+='</tbody></table>';
  const note=speedNote(r);if(note)s+='<p class="pl">'+note+'</p>';
  s+='<p class="pl">Travel up '+num(r.range_cm,0)+' cm'+(r.range_cm!=null?' <small>('+num(r.range_cm/2.54,0)+' in)</small>':'')+'</p>';
  s+='<p class="pl">'+(r.st?'Slow spot: '+r.st.pct+' % of the way up ('+r.st.cm.toFixed(0)+' cm), '+r.st.v.toFixed(2)+' m/s':'No slow spot')+'</p>';
  if(BAR){const lo=D.leftover_cm;if(r.fwd_cm!=null)s+='<p class="pl">Path: '+r.fwd_cm.toFixed(0)+' cm forward-and-back, '+r.side_cm.toFixed(0)+' cm side to side <small>(±'+lo.x+' and ±'+lo.y+' cm)</small></p>';
    else s+='<p class="pl"><small>Path not drawn for this rep (its closed height disagrees with the maths’ own).</small></p>';
    if(r.tilt_change!=null)s+='<p class="pl">'+(D.tilt_trusted?'':'<small>(not to be trusted)</small> ')+'Tilt changed '+r.tilt_change.toFixed(1)+'° <small>(ends up to '+r.tilt_cm.toFixed(0)+' cm apart)</small></p>';}
  return s;}
function cmpPanel(){const reps=cmp.map(k=>D.reps[k]);
  const line=(name,f)=>row(name,reps,f);
  let s='<div class="tw"><table class="cmp"><thead><tr><th>Comparison</th>'+
    cells(cmp,(k,j)=>cmpName(k)+(j?' (orange)':' (blue)'),'th')+'</tr></thead>';
  phases.forEach(p=>{
    s+='<tbody><tr><th scope="rowgroup" colspan="3">'+p.name+'</th></tr>';
    metrics.forEach((name,j)=>{s+=line(name,r=>num(r[p.keys[j]]));});
    s+='</tbody>';});
  s+='<tbody>'+line('Travel up (cm)',r=>num(r.range_cm,0))+line('Slow spot',r=>r.st?r.st.pct+' % up<br>'+num(r.st.v)+' m/s':'none');
  if(BAR)s+=line('Forward-back (cm)',r=>num(r.fwd_cm,0))+line('Tilt change (°)',r=>(D.tilt_trusted?'':'(?) ')+num(r.tilt_change,1));
  s+='</tbody></table></div>';
  reps.forEach(r=>{const note=speedNote(r);if(note)s+='<p class="pl">Rep '+r.no+' · '+note+'</p>';});
  return s+'<p class="cs">Pick two rows below to compare other reps.</p>';}
function panel(){const cur=Math.floor(i),k=curRep(),r=D.reps[k];let s='';
  if(cmp)s=cmpPanel();
  else if(!D.reps.length)s='No rep measurements available.';
  else if(!r)s='<div class="ph"><b>Between reps</b><span class="num">'+(D.t[cur]||0).toFixed(1)+' s</span></div><p class="pl"><small>Press play or step to a rep.</small></p>';
  else s=repBox(r);
  $('panel').innerHTML=s;cbs.forEach(b=>b.classList.toggle('on',!!cmp));
  timeButtons.forEach((b,j)=>b.setAttribute('aria-pressed',cmp?cmp.includes(j):k===j));
  const n=D.reps.length,t=(D.t[tI()]||0),T=(D.t[N-1]||0);
  $('repl').innerHTML=cmp?'<b>Compare</b><small>reps '+D.reps[cmp[0]].no+' and '+D.reps[cmp[1]].no+'</small>':sel>=0?'<b>'+repLabel(r)+'</b><small>'+(r.partial?'partial':'&nbsp;')+'</small>':
    '<b>All</b><small>'+(r?repLabel(r):counted?n+' rep'+(n===1?'':'s'):'&nbsp;')+'</small>';
  $('prev').disabled=!n||sel<0;$('next').disabled=!n||sel>=n-1;
  $('clock').innerHTML=t.toFixed(1)+' s<br>of '+T.toFixed(1);scrub.value=tI();
  scrub.setAttribute('aria-valuetext',t.toFixed(1)+' of '+T.toFixed(1)+' seconds, '+(r?'rep '+r.no:'between reps')+', height '+zAt(cur).toFixed(0)+' cm');}
// Build the overview only once so the focused button survives playback and selection.
let timeButtons=[];
function table(){
  if(!D.reps.length)return;
  const keys=phases.flatMap(p=>p.keys.slice(0,2));
  const longest=Math.max(0,...D.reps.flatMap(r=>keys.map(key=>r[key]??0)));
  const bar=v=>num(v)+(v==null?'':'<i aria-hidden="true" style="width:'+(longest?100*v/longest:0)+'%"></i>');
  const label=(r,k)=>r.no+sideW(k)+(r.partial?' (partial)':'');
  let times='<table class="times"><caption>Time by rep (seconds)</caption><thead><tr><th>Rep</th>'+
    phases.map(p=>'<th>'+p.dir+'</th><th>Gap<span class="sr"> after '+p.dir+'</span></th>').join('')+'</tr></thead><tbody>';
  let all='<table><thead><tr><th>Rep</th>'+phases.map(p=>'<th colspan="4" scope="colgroup">'+p.name+'</th>').join('')+
    '<th colspan="'+(BAR?6:3)+'">Other measurements</th></tr><tr><th></th>'+phases.map(()=>cells(metrics,m=>m,'th')).join('')+
    '<th>Travel up (cm)</th><th>Slow spot</th>'+(BAR?'<th>Fwd-back (cm)</th><th>Side (cm)</th><th>Tilt Δ°</th>':'')+'<th>Speed notes</th></tr></thead><tbody>';
  D.reps.forEach((r,k)=>{
    times+=row('<button aria-label="Pick rep '+label(r,k)+'">'+label(r,k)+'</button>',keys,key=>bar(r[key]));
    const values=phases.flatMap(p=>p.keys.map(key=>num(r[key])));
    values.push(num(r.range_cm,0),r.st?r.st.pct+' % up':'–');
    if(BAR)values.push(num(r.fwd_cm,0),num(r.side_cm,0),num(r.tilt_change,1));
    values.push(speedNote(r));
    all+=row(label(r,k),values,v=>v);});
  $('times').innerHTML=times+'</tbody></table>';
  timeButtons=[...$('times').querySelectorAll('button')];
  timeButtons.forEach((b,k)=>b.closest('tr').onclick=()=>pick(k));
  $('tbl').innerHTML=all+'</tbody></table>';}
function draw(){drawHeight();if(BAR)drawSideBar();else drawSideTime();drawFront();drawTL();drawSpeed();panel();drawBars();drawVH();scale();}
// info panels: open in place under the graph's title, closed by the same button or "Close"; an opened panel is brought
// into view above the bottom bar
document.querySelectorAll('.ib').forEach(b=>{const p=$(b.getAttribute('aria-controls'));
  const set=o=>{p.hidden=!o;b.setAttribute('aria-expanded',o);if(o)p.scrollIntoView({block:'nearest'});};b.onclick=()=>set(p.hidden);p.querySelector('.ic').onclick=()=>{set(false);b.focus();};});
// "What stood out": a line jumps to its group
document.querySelectorAll('.stood a').forEach(a=>a.onclick=e=>{const c=document.querySelector(a.getAttribute('href'));if(!c)return;e.preventDefault();
  c.scrollIntoView({block:'start',behavior:'smooth'});});
// the set switcher keeps the place: the last group you were reading (kept while you scroll back up to the chips) goes
// with the link, and the other set's page opens at that group
let place='';addEventListener('scroll',()=>{let id='';document.querySelectorAll('.grp').forEach(g=>{if(g.getBoundingClientRect().top<innerHeight*0.4)id=g.id;});
  if(id)place=id;},{passive:true});
document.querySelectorAll('.sets a').forEach(a=>a.onclick=()=>{a.href=a.getAttribute('href').split('#')[0]+(place?'#'+place:'');});
// first view: the pictures and the numbers show rep 1 whole, at once; the time marker, the clock and the slider stand at
// the start (tI), where the first play begins. (Until 2026-12-09 the marker stood at the end of rep 1, which on the
// height graph is the foot of rep 2's band and read as "starts at rep 2".)
fresh=D.reps.length>0;if(fresh)i=win[0][1];
// (2026-12-05) nothing moves while a set plays or is scrubbed: every text that changes with the time or the rep keeps
// the height of its tallest state, found once by stepping through the set (and again when the width changes or the
// tilt-and-roll fold opens); picking a rep or comparing two is the person's own act and may still change the layout
const STEADY=['statS','statF','statT','statV','panel'];
function steady(){const els=STEADY.map(id=>$(id)).filter(Boolean);els.forEach(e=>e.style.minHeight='');
  const keep={i,sel,cmp,fresh,last,playing};playing=false;cmp=null;const mx=els.map(()=>0);
  const meas=()=>els.forEach((e,j)=>{mx[j]=Math.max(mx[j],e.getBoundingClientRect().height);});
  const at=(s,q)=>{sel=s;i=q;fresh=false;last=null;draw();meas();};
  for(let q=0;q<=60;q++)at(-1,Math.round((N-1)*q/60));
  D.reps.forEach((r,k)=>{const [a,b]=win[k];[a,Math.round((a+b)/2),b].forEach(q=>at(k,q));at(-1,Math.round((a+b)/2));});
i=keep.i;sel=keep.sel;cmp=keep.cmp;fresh=keep.fresh;last=keep.last;playing=keep.playing;
  els.forEach((e,j)=>{e.style.minHeight=Math.ceil(mx[j])+'px';});draw();}
let sw=innerWidth;
setPlay();table();draw();steady();addEventListener('resize',()=>{if(innerWidth!==sw){sw=innerWidth;steady();}else draw();});
if($('tlD'))$('tlD').addEventListener('toggle',()=>{if($('tlD').open)steady();});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change',draw);
"""


def esc(s):
    return html.escape(str(s), quote=True)


def _num(x, fmt):
    try:
        return fmt % float(x)
    except (TypeError, ValueError):
        return None


def _f(x):
    try:
        return float(str(x).strip().rstrip('%'))
    except (TypeError, ValueError):
        return None


def limit_pct(lab):
    """The row's slowdown limit as a number (20), or None ('Off', blank or not a number)."""
    v = _f(lab.get('limit'))
    return v if v is not None and 0 < v < 100 else None


def past_rep(lab):
    """The row's "Past limit at rep" as a number, or None."""
    v = _f(lab.get('past'))
    return int(v) if v is not None and v >= 1 else None


def nice_date(d, t=''):
    try:
        s = datetime.date.fromisoformat(str(d)).strftime('%A %-d %B %Y')
    except ValueError:
        s = str(d or '')
    return ' · '.join(x for x in (s, str(t or '')) if x)


def header(o, lab):
    """(title, h1, when, warn) as page text from the caller's labels `lab` (the sheet's row; any may be blank)."""
    ex = (lab.get('exercise') or '').strip()
    h1 = esc(ex) if ex else 'A set with no exercise name'
    when = nice_date(lab.get('date'), lab.get('time'))
    warn = ''
    if lab.get('_mismatch'):
        warn = '<p class="warn">%s</p>' % esc(lab['_mismatch'])
    if o.get('height_how'):
        warn += '<p class="%s">%s</p>' % ('how' if o.get('height_closed') else 'warn', esc(o['height_how']))
    if o.get('fell_at') is not None:
        warn += '<p class="warn">The stick moved or fell at %.1f s: nothing after it is shown.</p>' % o['fell_at']
    if lab.get('concentric') == 'down':
        warn += ('<p class="warn">For this exercise the concentric moves the stick down. Up and down describe the '
                 'stick. Best speed, slowdown and slow spots still refer to its upward movement.</p>')
    wt = _num(lab.get('weight'), '%g')
    reps = str(lab.get('reps') or '').strip()
    title = ' · '.join(x for x in ('Replay: ' + (ex or 'set'), (wt + ' lb') if wt else '',
                                   ('%s rep%s' % (reps, '' if reps == '1' else 's')) if reps else '', when) if x)
    return esc(title), h1, esc(when), warn


def tiles(o, lab):
    """The figures at a glance: reps, weight, best speed, slowed, the slowdown mark."""
    reps = esc(lab.get('reps')) if str(lab.get('reps') or '').strip() != '' else '–'
    pr = str(lab.get('partials') or '').strip()
    if pr and pr != '0':
        reps += '<small> +%s partial</small>' % esc(pr)
    runs = o.get('runs') or []
    rx = ' <small>(%s)</small>' % '+'.join(map(str, runs)) if len(runs) > 1 and lab.get('reps') else ''
    said = ('you said %s' % esc(lab['actual'])) if str(lab.get('actual') or '').strip() else \
        ('no count yet' if reps == '–' else '&nbsp;')
    lim, past, slowed = limit_pct(lab), past_rep(lab), _f(lab.get('slowed'))
    w, b, l_ = _f(lab.get('weight')), _f(lab.get('best')), _f(lab.get('last'))
    t = ['<div class="tile"><div class="k">Reps</div><div class="v">%s%s</div><div class="x">%s</div></div>'
         % (reps, rx, said),
         '<div class="tile"><div class="k">Weight</div><div class="v">%s<small> lb</small></div><div class="x">&nbsp;</div>'
         '</div>' % ('%g' % w if w is not None else '–'),
         '<div class="tile"><div class="k">Best speed</div><div class="v">%s<small> m/s</small></div><div class="x">%s</div>'
         '</div>' % ('%.2f' % b if b is not None else '–', 'last %.2f' % l_ if l_ is not None else '&nbsp;'),
         '<div class="tile"><div class="k">Slowed</div><div class="v">%s<small> %%</small></div><div class="x">best to last '
         'rep</div></div>' % ('%d' % round(slowed) if slowed is not None else '–')]
    if lim and past:
        cv, cx, fl = 'Passed at rep %d' % past, 'the mark: %g %% slower than your best' % lim, ' flag'
    elif lim and slowed is None and b is None:
        cv, cx, fl = 'Unknown', 'the mark: %g %% slower than your best' % lim, ''
    elif lim:
        cv, cx, fl = 'Stayed within', 'the mark: %g %% slower than your best' % lim, ''
    else:
        cv, cx, fl = 'None set', 'no slowdown mark for this set', ''
    t.append('<div class="tile wide"><div class="k">Slowdown mark</div><div class="v%s">%s</div><div class="x">%s</div></div>'
             % (fl, cv, cx))
    return '<div class="tiles">%s</div>' % ''.join(t)


def notes(o):
    n = [o['bar_words']]
    if o['fell_at'] is not None:
        n.append('The stick moved or fell at %.1f s: nothing after it is shown.' % o['fell_at'])
    if o['on_bar'] == 'yes':
        lo = o['leftover_cm']
        if lo.get('x') is not None:
            n.append('Forward-and-back has no compass: + is one fixed side of the bar; which side the lifter faced is not '
                     'recorded. Each rep is closed on itself (it ends where it began); worked out twice, half a rep apart, '
                     'the paths agree to about %s cm forward and %s cm sideways (median).' % (lo['x'], lo['y']))
        rt = o.get('rest_tilt') or []
        chk = (' Where the bar lay on something it read %s° (a rack or the floor is level, so near 0 is right).'
               % ', '.join('%+.1f' % t for t in rt)) if rt and o['axis_how'].startswith('from the gyroscope') else ''
        n.append(E.words('notes.tilt', 'Tilt: end A is the end the stick\'s own x axis points to; which end that is in '
                         'the room is not recorded.', o.get('ends')) +
                 ' The bar\'s axis was found %s.%s The bar\'s length, %.1f m, is assumed (it only turns a '
                 'tilt into centimetres).' % (o['axis_how'], chk, o['bar_m']))
        bad = [r['no'] for r in o['reps'] if r.get('trusted') is False]
        if bad:
            n.append('Grey dashed: no path drawn for rep%s %s (the closed rep\'s height disagrees with the maths\' own '
                     'by more than a fifth, for example a touch on the floor).' % ('s' if len(bad) > 1 else '',
                                                                                  ', '.join(map(str, bad))))
    n.append('Speed colours run from light (slow) to dark (fast) on the way up. The way down is dashed. A ring '
             'marks the deepest dip in upward speed between 5 %% and 95 %% of the way up, if at least %.2f m/s and '
             'a tenth of the speed either side (speed smoothed over %.1f s).' % (D.DIP_MIN, D.SMOOTH_S))
    n.append('The timed part around each peak uses 10% of its speed or 0.02 m/s, whichever is higher. The gap after the '
             'downward phase is at the bottom, and the gap after the upward phase is at the top. A gap can '
             'include slow movement. A dash means unknown, including a gap that runs into a break or the end.')
    n.append('Downward speed can be unknown if the movement overlaps setup, put-down or a break, ends in an '
             'impact, or the height or speed is uncertain. Its duration can still be available.')
    n.append('The dashed line in "Speed of each rep" is your slowdown mark: one level line, that many % under '
             'the best rep of the set (of each side, when done one side at a time). The sheet\'s "Past limit at rep" '
             'is the first rep under it, worked out once the set is complete (a slow rep before the best one counts '
             'too, and so does a single slow rep). "What stood out" and the line under each heading are worked out by the page\'s own '
             'rules from these numbers (no AI).')
    sd = o.get('sides') or []
    if len(sd) > 1:
        n.append('Done one side at a time (%s): the reps are the sides in the order done, the first %d being side 1, by '
                 'the count a side and not by the movement. Each rep is compared with the best of its own side (the '
                 'slowdown mark too), and "Best vs last" shows the side that slowed the more, as the sheet\'s row does.'
                 % ('+'.join(map(str, sd)), sd[0]))
    n.append(('Heights and speeds are worked out over the movements shown here'
              if o.get('height_closed') else 'Heights and speeds are the maths\' own') +
             '. The estimates on this page come from the stick. A few filmed sets provided a limited check.')
    return ''.join('<p>%s</p>' % esc(x) for x in n)


def about(o, lab):
    from . import count_from
    first = count_from(lab) if lab.get('reps') else 'This set has no count yet.'
    return ('<details class="fold about" id="about"><summary>About these numbers</summary><div><p>%s</p>%s</div></details>'
            % (esc(first), notes(o)))


def info(key, w, bar, deg_cm, en=None):
    pick = lambda k: w.get(k + ('_nobar' if not bar and (k + '_nobar') in w else ''))  # noqa: E731
    named = lambda k, t: E.words(key + '.' + k, t, en) if (key + '.' + k) in E.WORDS else t  # noqa: E731
    return ''.join('<h4>%s</h4><p>%s</p>' % (h, esc(named(k, pick(k)).replace('{deg_cm}', deg_cm)))
                   for h, k in (('How to read it', 'read'), ('What to compare', 'look')))


def graph(key, inner, bar, deg_cm, sub=None, en=None):
    w = W.REPLAY[key]
    nb = '_nobar' if not bar else ''
    title = w.get('title' + nb) or w['title']
    sub = sub or w.get('sub' + nb) or w['sub']
    iid = 'info-' + key
    return ('<div class="gr" id="card-%s"><div class="ch"><div><h3>%s</h3><p class="cs">%s</p></div><button class="ib" '
            'aria-expanded="false" aria-controls="%s" aria-label="How to read: %s"><span>i</span></button></div>'
            '<div class="info" id="%s" hidden>%s<button class="ic">Close</button></div>%s</div>'
            % (key, esc(title), esc(sub), iid, esc(title), iid, info(key, w, bar, deg_cm, en), inner))


def pieces(o, lab, bar, deg_cm, en=None):
    """Each graph's own HTML (inside its titled block), by key."""
    p = {}
    p['hgt'] = ('<div id="hWrap"><canvas id="hgt" class="drag" height="96" aria-hidden="true"></canvas><input type="range" '
                'id="scrub" class="sr" min="0" value="0" step="1" aria-label="Time in the set (the height strip; arrow '
                'keys move 0.2 s, Page Up and Page Down 2 s)"></div>')
    p['side'] = ('<canvas id="side" height="%d"></canvas><div class="stat" id="statS"></div>' % (340 if bar else 240) +
                 ('<div class="scale" id="scale"><span>speed going up: slow</span><i id="grad"></i><span>fast</span>'
                  '<span class="num">(0 to <span id="scaleHi"></span> m/s)</span></div>' if o['reps'] else '') +
                 '<div class="opts"><button id="sc" class="btn on">Speed colours</button>' +
                 ('<button id="ov" class="btn">All reps on one another</button>' if o['reps'] else '') +
                 '<button class="btn cmpb">Best vs last</button>' +
                 ('<button id="xs" class="btn">Magnify forward-and-back ×3</button>' if bar else '') + '</div>')
    if bar:
        tw = W.REPLAY['tl']
        p['front'] = ('<canvas id="front" height="240"></canvas><div class="stat" id="statF"></div><div class="opts">'
                      '<button id="tx" class="btn">Magnify tilt ×5</button></div><details class="sub" id="tlD"><summary>'
                      '%s</summary><div class="ch"><p class="cs">%s</p><button class="ib" aria-expanded="false" '
                      'aria-controls="info-tl" aria-label="How to read: %s"><span>i</span></button></div><div class="info" '
                      'id="info-tl" hidden>%s<button class="ic">Close</button></div><canvas id="tl" height="160"></canvas>'
                      '<div class="stat" id="statT"></div></details>'
                      % (esc(tw['title']), esc(tw['sub']), esc(tw['title']), info('tl', tw, True, deg_cm, en)))
    p['speed'] = '<canvas id="speed" class="drag" height="150" aria-hidden="true"></canvas>'
    lim, past = limit_pct(lab), past_rep(lab)
    leg = '<span><i style="background:var(--c1)"></i>each rep</span>'
    if lim and past:
        leg += '<span><i style="background:var(--c2)"></i>past the mark (rep %d the first)</span>' % past
    if lim:
        leg += '<span><i class="dash"></i>your %g %% slowdown mark</span>' % lim
    if any(r['partial'] for r in o['reps']):
        leg += '<span><i style="border:1.5px dashed var(--c1)"></i>partial rep</span>'
    p['bars'] = '<canvas id="bars" height="150"></canvas><div class="legend">%s</div>' % leg
    p['vh'] = '<canvas id="vh" height="190"></canvas><div class="stat" id="statV"></div>'
    order = {'up-first': 'Up first, then down', 'down-first': 'Down first, then up'}.get(o.get('order'))
    if order:
        order += ' (the order stated for this exercise).' if o.get('order_stated') else ' (from movement).'
    else:
        order = 'Phase order unknown. Columns show directions only.'
    if not lab.get('reps'):
        order += ' No count yet. Rep numbers identify movements only. Speeds are doubtful.'
    elif lab.get('_mismatch'):
        order += ' The movements do not match the count. Speeds are doubtful.'
    p['panel'] = ('<p class="pl">%s Each gap follows its phase. – means unknown.</p>' % order if o['reps'] else '')
    p['panel'] += '<div id="panel" aria-live="off"></div>'
    if o['reps']:
        p['panel'] += ('<div class="opts"><button class="btn cmpb">Best vs last</button></div><div id="times"></div>'
                       '<details class="sub"><summary>All reps as a table</summary><div class="tw" id="tbl"></div>'
                       '</details>')
    return p


def body(o, lab):
    bar = o['on_bar'] == 'yes'
    deg_cm = '%.0f' % (100 * o['bar_m'] * math.sin(math.radians(1)))
    en = o.get('ends')
    p = pieces(o, lab, bar, deg_cm, en)
    # The summary compares full reps by their upward mean. Keep the measurements available without that comparison.
    if any(r.get('mean') is None for r in o['reps'] if not r['partial']):
        ans = {'reps': 'Some upward speeds are unknown.'}
        lines = [(ans['reps'], 'reps')]
    else:
        ans, lines = SO.answers(o, lab), SO.lines(o, lab)
    if o['reps'] and all(r['partial'] for r in o['reps']):
        ans['reps'] = 'Only partial reps are available.'
    subs = {'bars': None if limit_pct(lab) else W.REPLAY['bars']['sub_nolimit']}
    out = []
    for gid, head, head_nobar, keys in GROUPS:
        gs = ''.join(graph(k, p[k], bar, deg_cm, subs.get(k), en) for k in keys if k in p)
        if not gs:
            continue
        answer = '<p class="ans">%s</p>' % esc(ans[gid]) if gid in ans else ''
        out.append('<section class="card grp" id="g-%s"><h2>%s</h2>%s%s</section>'
                   % (gid, esc(head if bar else head_nobar), answer, gs))
    stood = ''.join('<li><a href="#g-%s">%s</a></li>' % (g, esc(t)) for t, g in lines)
    return ('<section class="card" id="stood"><h2>What stood out</h2><ul class="stood">%s</ul></section>' % stood
            + ''.join(out))


def player():
    return ('<div class="player" id="player" role="group" aria-label="Replay controls"><div class="pin">'
            '<div class="pg"><button id="prev" class="pb" aria-label="Previous rep (before rep 1: the whole set)">‹</button>'
            '<div class="repl" id="repl"></div><button id="next" class="pb" aria-label="Next rep">›</button></div>'
            '<button id="play" class="pb" aria-label="Play"></button><div class="pg pr">'
            '<button id="spd" class="pb" aria-label="Replay speed 1x; tap to change">1×</button>'
            '<span class="num" id="clock"></span></div></div></div>')


def render(o, lab):
    title, h1, when, warn = header(o, lab)
    o = dict(o, limit=limit_pct(lab), past=past_rep(lab))
    names = ['Down', 'Up'] if lab.get('concentric') == 'down' else ['Lowering (eccentric)', 'Lift (concentric)']
    counted = bool(lab.get('reps') and not lab.get('_mismatch'))
    js = E.script(JS, o.get('ends')).replace('__LABELS__', json.dumps([counted, *names]))
    data = json.dumps(o, separators=(',', ':')).replace('</', '<\\/')
    head = ('<a class="back" href="./">‹ All sets</a><h1>%s</h1><p class="when">%s</p>%s%s%s'
            % (h1, when, S.START + S.END, warn, tiles(o, lab)))
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n<meta name="viewport" content="width=device-'
            'width, initial-scale=1, viewport-fit=cover">\n<meta name="robots" content="noindex">\n<title>%s</title>\n'
            '<style>%s</style></head><body><main>\n%s\n%s\n%s\n</main>\n%s\n<script>%s</script></body></html>\n'
            % (title, CSS, head, body(o, lab), about(o, lab), player(), js.replace('__DATA__', data, 1)))
