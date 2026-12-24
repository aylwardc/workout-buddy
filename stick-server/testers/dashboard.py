"""Signed-in workout views. The relay, History and Replay live outside the polling day."""


def shell(stick):
    return """<main><header class="brand">
<div><svg aria-hidden="true" width="44" height="40" viewBox="0 0 44 40">
<g fill="currentColor">
<rect y="18" width="44" height="4" rx="2"/>
<rect x="3" y="12" width="3" height="16" rx="1.5"/><rect x="38" y="12" width="3" height="16" rx="1.5"/>
<rect x="7" y="9" width="4" height="22" rx="2"/><rect x="33" y="9" width="4" height="22" rx="2"/>
</g>
<rect x="13" y="2" width="18" height="36" rx="3" fill="var(--acc)"/>
<rect x="15.5" y="5" width="13" height="20" rx="1.8" fill="#101b2c"/>
<path d="M19 12v2m6-2v2m-6 4q3 3 6 0" fill="none" stroke="white" stroke-width="1.8" stroke-linecap="round"/>
<rect x="17" y="29" width="10" height="2.5" rx="1.25" fill="white"/></svg>Buddy</div>
<nav aria-label="Workout"><button id="show-today" aria-pressed="true">Today</button>
<button id="show-history" aria-pressed="false">History</button></nav></header>
<div id="workout">""" + stick + """<div id="app"><p>Loading…</p></div></div>
<div id="history" hidden></div></main>
<dialog id="player" aria-label="Set replay"><button class="link" id="close-replay">‹ Back</button>
<div id="replay-status" role="status"></div></dialog>"""


CSS = r"""
/* Inherit the shared Replay colors, type and card spacing from today_page. */
:root{--good:#08734c}
@media(prefers-color-scheme:dark){:root{--good:#73e4b4}}
body{font-variant-numeric:tabular-nums}
main{max-width:620px}
.brand,.brand div,.pair,.lineup,.recap,.mast{display:flex;align-items:center;gap:8px;justify-content:space-between}
.brand{font-size:19px;letter-spacing:-.6px;font-weight:750;margin:4px 0 10px}
.brand div{gap:5px}
.brand nav{display:flex;gap:6px}
.brand button,.link,.lineup,.lift{font:inherit;color:var(--acc);cursor:pointer;border:0;background:none;
 padding:0;font-size:14px;font-weight:650;min-height:40px;text-align:left}
.brand button{padding:0 15px;color:var(--ink);border-radius:10px;border:1px solid var(--line);background:var(--bg)}
.brand button[aria-pressed=true]{background:var(--acc);border-color:var(--acc);color:var(--acc-ink)}
#stick{margin:0 0 14px}#stick>summary{font-size:14px}#stick-status{margin-left:6px;font-size:12px}
.mast a,.pair a,.link,.lineup{text-decoration:none}
.mast a{display:inline-grid;place-items:center;min-width:36px;min-height:40px;font-size:24px}
.mast .pair{gap:4px}.muted,.detail{font-size:13px;font-weight:450;color:var(--ink2)}
.detail{display:block;margin-top:3px;line-height:1.45}
.hero{padding-bottom:0}
.kicker{font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.9px;color:var(--ink2)}
.hero .kicker{color:var(--acc)}
.hero h2{font-size:22px;margin:4px 0;letter-spacing:-.4px}
.hero .load{font-size:clamp(28px,9vw,44px);line-height:1.16;font-weight:700;letter-spacing:-1.4px}
.load small{font-size:14px;letter-spacing:0;font-weight:500}.load i{font-size:.72em;font-style:normal;color:var(--ink2)}
.hero p{margin:6px 0;font-size:14px}.hero .gear{margin-top:10px;border-top:1px solid var(--line)}
.hero .gear button{min-height:48px}.gear span{font-size:13px;color:var(--ink2)}
.hero .prescription{flex-wrap:wrap}.hero .load span{white-space:nowrap;display:inline-block}
.hero .pm{max-width:27%;flex:none}
.sync{background:var(--soft);border-radius:12px;color:var(--acc);padding:10px 14px;font-size:14px}
.recap{align-items:stretch;margin:10px 0}.recap>div{flex:1;min-width:0}
.recap strong{display:block;font-size:23px;letter-spacing:-.6px;margin-top:2px}
.recap>div:last-child{flex:1.4}.recap small{font-size:13px;font-weight:500;letter-spacing:0}
.segments{display:flex;gap:3px;margin:12px 0 6px;flex-wrap:wrap}
.segments i{flex:1;min-width:3px;height:6px;background:var(--axis);border-radius:4px}
.plan-key{display:flex;flex-wrap:wrap;gap:4px 12px}
.plan-key span:before{content:"";display:inline-block;margin-right:5px;width:11px;height:6px;
 vertical-align:middle;background:var(--axis);border-radius:4px}
.segments .filled,.plan-key .filled:before{background:var(--c1)}
.lineup{width:100%;text-align:left;padding:9px 0;border-top:1px solid var(--line);min-height:48px;color:var(--ink)}
.lineup>span:only-child{text-align:left}
.lineup:after,.lift:after{content:"›";color:var(--acc);margin-left:4px;font-size:19px}
.lineup>span:first-child{flex:1}.lineup>span+span{text-align:right;max-width:58%}
.recent{border-top:1px solid var(--line);padding-top:10px;margin-top:4px;font-size:14px}
.saved{color:var(--good);font-weight:650}
.lift{font-size:19px;color:var(--ink);min-height:36px}
.lift:after{margin-left:7px}
.bw:has(.flip){padding-top:16px}
.bw .flip{top:0;width:min(50%,164px);padding:0;font-size:clamp(12px,3.5vw,13.5px)}
.bara .cap{display:block;height:auto;min-height:36px;overflow:visible;text-wrap:balance}
.row,.row.done,.rh,.dn,.dn .ln,.dn .ln.top,.dl{height:auto}
.rh{min-height:54px;grid-template-columns:minmax(0,1fr) minmax(0,1.35fr) minmax(58px,.9fr)}
.pt{min-width:0;max-width:100%}.pt svg{max-width:100%}.w1,.w2,.lb,.pl .w1,.pl .w2,.dn .ln .l{white-space:normal}
.dn .ln{min-height:21px}.chg,.rp,.fixbtn,.delb{min-height:36px;font-size:13px}
.dn .ln.end,.dn .ln.big{align-items:center}
.done .lb span{color:var(--good)}.done .lb span:before{content:"✓ "}
.set-summary{display:flex;align-items:center}
.set-summary .rh{flex:1;min-width:0;grid-template-columns:minmax(70px,.8fr) minmax(0,1.2fr);padding-block:5px}
.set-summary .lb b{white-space:normal}
.set-summary .rp,.set-toggle{min-height:44px}
.set-summary .r{font-size:12px;color:var(--ink2);max-width:56px}
.set-toggle{width:44px;flex:none;display:grid;place-items:center;background:none;border:0;
 color:var(--acc);cursor:pointer;outline-offset:-3px}
.set-toggle:before{content:"";width:8px;height:8px;border:solid currentColor;border-width:0 2px 2px 0;
 transform:translateY(-2px) rotate(45deg)}
.set-toggle[aria-expanded=true]:before{transform:translateY(2px) rotate(225deg)}
.done>.askb{margin:0 8px 8px;min-height:40px}
.set-details .sp{flex-direction:column;align-items:flex-start;justify-content:space-around}
.set-details .ln.end{min-height:18px}
.set-details .dl{border-top:1px solid var(--line)}
.set-details .chg,.set-details .fixbtn,.set-details .delb{min-height:40px}
#history select{color:var(--ink);background:var(--page);border:1px solid var(--line);font:inherit;font-size:16px;
 max-width:72%;border-radius:10px;padding:8px}
#history summary,#figs summary{cursor:pointer;font-size:14px;font-weight:650;padding:11px 0;color:var(--acc)}
#history p,#figs p{margin:6px 0;font-size:13px}
#history .bigvalue{font-size:27px;letter-spacing:-.6px}
.month{display:grid;grid-template-columns:44px 1fr 44px;align-items:center;text-align:center;margin:6px 0 2px}
.month h3{font-size:16px}.month button{font:inherit;font-size:24px;line-height:1;border:0;background:none;
 color:var(--acc);height:44px;cursor:pointer}
.month button:disabled{color:var(--axis);cursor:default}
.calendar{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));text-align:center}
.calendar .weekday{font-size:12px;font-weight:600;color:var(--ink2);padding-bottom:5px}
.date{font:inherit;font-size:15px;color:var(--ink2);border:0;padding:0;background:none;min-height:44px;
 display:grid;place-items:center;position:relative}
.date span,.calendar-key i{display:grid;place-items:center;width:32px;height:32px;border-radius:50%}
.date.future{opacity:.52}
button.date{cursor:pointer;font-weight:650}
button.date span,.calendar-key .trained{color:var(--acc-ink);background:var(--acc)}
.date[aria-current] span,.calendar-key .today{outline:1.5px solid var(--acc);outline-offset:2px}
.date[aria-current]{font-weight:700;color:var(--acc)}
.calendar-key{display:flex;align-items:center;gap:7px;margin-left:4px}
.calendar-key i{width:10px;height:10px;margin-left:6px}
.calendar-key .today{width:8px;height:8px}
.month-foot{border-top:1px solid var(--line);margin:6px 0 -6px;padding-top:2px}
.month-foot .calendar-key{float:right;margin-top:11px}
.month-foot summary{width:fit-content}
.month-foot .link{min-height:20px;font-size:13px}
.month-foot .pair{font-size:13px;padding:5px 0}
.plot{display:block;width:100%;max-height:208px;cursor:crosshair;touch-action:pan-y}
.plot text{font:12px system-ui;fill:var(--ink2)}.plot path{fill:none;stroke:var(--line)}
.plot .curve{stroke:var(--c1);stroke-width:2.6;stroke-linejoin:round}
.plot circle{fill:var(--bg);stroke:var(--c1);stroke-width:2}
.plot .selected{fill:var(--c1)}.plot .guide{stroke:var(--ink2);stroke-dasharray:3 4}
.source{background:var(--soft);border-radius:12px;padding:6px 12px;margin:8px 0 18px}
.source button{flex:1}.source a,.recent a,#history a.rp{min-height:44px;display:flex;align-items:center}
#player{border:0;max-width:100%;max-height:100%;height:100%;width:100%;margin:0;padding:0;background:var(--page);color:var(--ink)}
#player[open]{display:flex;flex-direction:column}
#close-replay{align-self:flex-start;padding:0 16px;min-height:46px;outline-offset:-4px;border-radius:10px}
#player iframe{display:block;width:100%;flex:1;min-height:0;border:0;background:var(--page)}
/* Keep the frame sized for its charts while the browser loads the new document. */
#replay-status:not(:empty)~iframe{visibility:hidden}
#replay-status:not(:empty){position:absolute;inset:46px 0 0;display:grid;place-content:center;
 justify-items:center;gap:14px;padding:16px 24px 62px;text-align:center;font-weight:600}
#replay-status svg{width:66px;height:60px}
#replay-status:has(svg):after{content:"";width:112px;height:4px;border-radius:4px;
 background:linear-gradient(var(--acc),var(--acc)) center/40% 100% no-repeat var(--grid)}
@media(prefers-reduced-motion:no-preference){
 #replay-status:has(svg):after{animation:replay-loading .9s ease-in-out infinite alternate}
}
@keyframes replay-loading{from{background-position:left}to{background-position:right}}
body:has(#player[open]){overflow:hidden}
@media(max-width:360px){
 .brand button{padding:0 10px}.recap strong{font-size:20px}.dn .sp{width:58px}.dn .spark{width:56px}
 .set-summary .rp{width:44px;padding:0;justify-content:center;font-size:0}
 .set-summary .rp:before{content:"▶";font-size:16px}
 .set-summary .rh{grid-template-columns:74px minmax(0,1fr);gap:5px;padding-right:0}
 .row .lb b{font-size:13px}
}
"""

# Keep the USB mark inside the collars, even at the ends of the slide.
USB_LABEL = r"""
  s+=`<text x="${x+dir*L*.33}" y="${y0-5}" text-anchor="middle" font-size="10" fill="${css('--ink2')}">USB</text></g>`;
"""

# The signed-in drawing exaggerates plate thickness on the existing sleeves.
# Never change the stick, collar or drag coordinates to fit a load.
PLATE_RECTS = r"""
function plateRects(side,sd,ink){
  const edge=COLLAR_X(sd),room=Math.abs(cx(sd*110)-edge)-6;
  const width=p=>16+(TH[p]||2)*1.6;
  const gap=6,total=side.reduce((n,p)=>n+width(p)+gap,0);
  const scale=Math.min(1,room/total);
  const labels=[];
  let out='',offset=0;
  for(const {p,n} of runs(side)){
    const w=width(p)*scale,h=23+(DI[p]||20)*1.3,from=offset;
    for(let i=0;i<n;i++){
      offset+=gap*scale;
      const left=edge+sd*offset-(sd<0?w:0);
      out+=`<rect class="plate" x="${left}" y="${BY-h/2}" width="${w}" height="${h}"
        rx="${Math.min(4,w/4)}" fill="${pcol(p)}" stroke="${pline()}" stroke-width=".7"/>`;
      offset+=w;
    }
    const text=(n>1?n+'×':'')+g(p),x=edge+sd*(from+gap*scale+offset)/2;
    labels.push({x,h,text,half:text.length*5.6});
  }
  // Work inward from the outermost plate. Keep a full gap between adjacent
  // numbers and point back to their groups when the weights are crowded.
  let limit=MID-2;
  for(const label of labels.reverse()){
    const d=Math.min(Math.abs(label.x-MID),limit-label.half);
    label.center=MID+sd*d;
    limit=d-label.half-10;
  }
  // A very mixed stack can need the full width. List it once, heaviest first.
  // The caption below always includes the unabridged load and any shortfall.
  if(limit<0){
    if(sd<0)return out;
    const line=labels.reverse().map(l=>l.text).join(' + ');
    if(line.length<=30)out+=`<text x="${MID}" y="${BY+64}" text-anchor="middle" font-size="16"
      fill="${ink}" font-weight="650">${line}</text>`;
    return out;
  }
  const guide=css('--axis');
  for(const {x,h,text,center} of labels){
    const y=BY+h/2+3;
    out+=`<path d="M${x} ${y} V${Math.max(y,BY+36)} L${center} ${BY+51}" fill="none" stroke="${guide}" stroke-width="1.4"/>
      <text class="plate-label" x="${center}" y="${BY+68}" text-anchor="middle" font-size="16" fill="${ink}" font-weight="650">${text}</text>`;
  }
  return out;
}
"""


JS = r"""
const dashboard=(()=>{
  const count=(n,word)=>n+' '+word+(n===1?'':'s');
  const short=d=>new Date(d+'T12:00:00').toLocaleDateString('en-US',
    {day:'numeric',month:'short',...(d.slice(0,4)!==M.today.slice(0,4)?{year:'numeric'}:{})});
  const dateValue=d=>Date.parse(d+'T00:00:00Z');
  const source=s=>s.done_reps==null?'No count yet':s.source==='plan'?'From plan':s.source==='said'?'Your count':'Source unknown';
  const replay=s=>s?.replay?`<a class="rp" href="${esc(s.replay)}">▶ Replay</a>`:'';
  const fmt=n=>n.toLocaleString('en-US',{maximumFractionDigits:1});
  const result=(s,on)=>wText(s.weight,(s.setup?.stick_on||on)==='body')+
    (s.done_reps==null?'':' × '+(s.runs?.length?aSide(s.runs):s.done_reps));
  function heading(e,cnt){
    const id='ex-'+e.key;
    return `<div class="ch"><h2><button class="lift" data-history="${esc(e.key)}"
      aria-label="${esc(e.name)} history">${esc(e.name)}</button><span class="cnt">${esc(cnt)}</span></h2>
      ${ibtn(id,e.name)}</div>${ipanel('exercise',id)}<div data-previous="${esc(e.key)}"></div>`;
  }
  // Keep the existing bar selection, Replay and correction handlers on their
  // original elements. Only the optional details fold away after a set saves.
  const expandedSets=new Set();
  function compactSets(){
    for(const head of document.querySelectorAll('#app .row.done > .rh')){
      const row=head.parentElement,rec=row.dataset.rec;
      const summary=document.createElement('div'),details=document.createElement('div');
      summary.className='set-summary';
      details.className='set-details';
      details.id='set-details-'+rec;
      summary.append(head);
      details.append(...row.children);
      // Keep the pending label in the same spot as the link it will replace.
      const play=details.querySelector('.rp,.ln.end .r,.ln.big .r');
      if(play?.matches('a'))play.setAttribute('aria-label','Replay '+head.querySelector('.lb b').textContent);
      if(play)summary.append(play);
      const ask=details.querySelector('.askb');
      if(ask)ask.closest('.ln').remove();
      details.querySelector('.sp').prepend(head.querySelector('.pt'));
      const toggle=document.createElement('button');
      toggle.className='set-toggle';
      toggle.setAttribute('aria-controls',details.id);
      toggle.setAttribute('aria-label','Details for '+head.querySelector('.lb b').textContent+' · '+head.querySelector('.lb span').textContent);
      function show(open){
        details.hidden=!open;
        toggle.setAttribute('aria-expanded',String(open));
      }
      show(expandedSets.has(rec));
      toggle.onclick=()=>{
        if(details.hidden)expandedSets.add(rec);else expandedSets.delete(rec);
        show(details.hidden);
      };
      summary.append(toggle);
      row.append(summary);
      if(ask)row.append(ask);
      row.append(details);
    }
  }
  window.addEventListener('today-rendered',compactSets);
  function next(){
    const n=M.next_set;
    if(!M.is_today||!M.planned_any)return '';
    if(!n)return `<section class="card" id="next"><h2>Plan done</h2><span class="detail">Every planned set is saved.</span></section>`;
    const e=M.exercises.find(x=>x.key===n.key),r=e.rows.find(x=>isNext(e,x)),ld=M.loads[n.load];
    const cue=isMachine(e.on)?movementCue(e):'',note=noteText(n.note);
    const weight=n.weight!=null&&e.on!=='body'?g(n.weight)+'<small> '+U()+'</small>':esc(wText(n.weight,e.on==='body'));
    return `<section class="card hero" id="next"><div class="pair">
      <span class="kicker">Up next · ${esc(rowName(r))}</span>${ibtn('next','Up next')}</div>${ipanel('next','next')}
      <h2>${esc(n.exercise)}</h2>${n.variation?'<span class="variation">'+esc(n.variation)+'</span>':''}
      <div class="pair prescription"><div class="load">${weight}${n.reps?' <span><i>×</i> '+esc(n.reps)+'<small> '+(e.sides?'a side':n.reps===1?'rep':'reps')+'</small></span>':''}</div>
      ${e.on==='bar'?plateMini(ld,1.35):''}</div>
      ${cue?'<p>'+esc(cue)+'</p>':''}${note?'<p>'+esc(note)+'</p>':''}
      ${ld?.short||ld?.state==='below'?'<p>'+esc(ld.words)+'</p>':''}
      <div class="gear pair"><span>${esc(e.placement?FL.on[e.on]:'Check stick placement')}</span>
      <button class="link" data-go="${esc(e.key)}" data-slot="${esc(slotId(e,r))}">Setup &amp; sets ›</button></div></section>`;
  }
  const fromOtherPlan=r=>r.kind==='extra'&&M.plan.id&&r.done?.label?.plan_id&&r.done.label.plan_id!==M.plan.id;
  function breakdown(e){
    const planned=e.rows.filter(r=>r.kind!=='extra'),done=e.rows.filter(r=>r.done);
    const matched=planned.filter(r=>r.done).length,extras=done.length-matched;
    const progress=[planned.length?matched+' of '+planned.length+' matched':'',
      extras?extras+' extra':''].filter(Boolean);
    const line=(rows,saved)=>{
      let reps=0,lb=0,missing=false;
      for(const r of rows){
        const n=saved?r.done.done_reps:r.reps,w=saved?r.done.weight:r.weight;
        if(n==null)missing=true;
        else {reps+=n;if(w!=null)lb+=n*w;else missing=true;}
      }
      return count(rows.length,'set')+' · '+count(reps,'rep')+
        (e.on==='bar'||e.on==='body'?' · '+fmt(lb)+' '+U()+(e.on==='body'?' added':''):'')+(missing?' (partial)':'');
    };
    return `<button class="lineup" data-go="${esc(e.key)}"><span>${esc(e.name)}
      ${M.figures.sets&&M.planned_any?'<span class="detail">'+progress.join(' · ')+'</span>':''}
      ${planned.length?'<span class="detail">Plan · '+line(planned,false)+'</span>':''}
      ${done.length?'<span class="detail">Saved · '+line(done,true)+'</span>':''}</span></button>`;
  }
  function recap(){
    const f=M.figures,p=f.planned;
    if(!f.sets&&!p.sets)return '';
    const rows=M.exercises.flatMap(e=>e.rows),saved=rows.map(r=>r.done).filter(Boolean);
    const last=saved.sort((a,b)=>(a.time||'').localeCompare(b.time||'')||a.rec.localeCompare(b.rec)).at(-1);
    const lastExercise=last&&M.exercises.find(e=>e.rows.some(r=>r.done===last));
    const metric=(label,key,unit='')=>`<div><span class="muted">${label}</span>
      <strong>${fmt((last?f:p)[key])}${unit?'<small> '+unit+'</small>':''}</strong>
      ${last&&p.sets?'<span class="muted">Plan '+fmt(p[key])+'</span>':''}</div>`;
    const minutes=t=>Number(t.slice(0,2))*60+Number(t.slice(3,5));
    const span=f.first&&f.last?minutes(f.last)-minutes(f.first):0;
    const assumed=saved.filter(fromPlan).length,unknown=saved.filter(s=>s.done_reps==null).length;
    const extras=f.sets-f.plan_done,otherPlan=rows.filter(fromOtherPlan).length;
    const plan=rows.filter(r=>r.kind!=='extra');
    const body=f.body.reduce((n,x)=>n+x.lb,0);
    return `<section class="card" id="figs">
      <div class="pair"><h2>${last?'Saved':'Planned'}</h2><span class="muted">${span>0?span+' min · ':''}${esc(f.first||'')}${span>0?' – '+esc(f.last):''}</span>${ibtn('figs','Workout totals')}</div>
      ${ipanel('figures','figs')}
      ${plan.length?'<div class="segments" aria-hidden="true">'+plan.map(r=>'<i class="'+(r.done?'filled':'')+'"></i>').join('')+'</div>':''}
      ${last&&plan.length?`<div class="plan-key muted"><span class="filled">${f.plan_done} matched plan</span>
        <span>${plan.length-f.plan_done} unmatched</span>${extras?'+'+extras+' extra':''}</div>
        ${otherPlan?'<p class="muted">For '+count(otherPlan,'extra set')+', the stick’s plan differed from the workout shown here.</p>':''}`:''}
      <div class="recap">${metric('Sets','sets')}${metric('Reps','reps')}${metric('Bar tonnage','tonnage',U())}</div>
      ${body||p.body_added?'<p>Added on body · '+(last?fmt(body)+' '+U():'')+(last&&p.sets?' · ':'')+(p.sets?fmt(p.body_added)+' '+U()+' planned':'')+'</p>':''}
      ${assumed||unknown?'<p class="muted">'+[assumed?count(assumed,'count')+' from plan':'',unknown?count(unknown,'set')+' awaiting a count':''].filter(Boolean).join(' · ')+'</p>':''}
      ${p.reps_unknown?'<p class="muted">'+count(p.reps_unknown,'set')+' without planned reps</p>':''}
      <details data-fold="breakdown" ${ui.folds.breakdown?'open':''}><summary>Plan by exercise</summary>
      ${plan.length?'<p class="muted">Each dot is a planned set. A matching upload turns it blue. Extra sets count toward your saved total.</p>':''}
      ${M.exercises.map(breakdown).join('')}
      ${f.with_mark?'<p>'+f.past+' of '+f.with_mark+' sets past the slowdown mark</p>':''}
      ${f.no_weight?'<p>'+count(f.no_weight,'set')+' without a load</p>':''}
      <p class="muted">${esc(M.plan.short||M.plan.words)}</p></details>
      ${last?`<div class="pair recent"><div><span class="saved">✓ Last saved</span> · ${esc(last.exercise||'Set')}
        <span class="detail">${esc(result(last,lastExercise.on))} · ${source(last)}</span></div>
        ${replay(last)||'<span class="muted">Replay pending</span>'}</div>`:''}</section>`;
  }
  function overview(){
    const arrow=(d,prev)=>d?`<a href="/today${d===M.today?'':'?day='+d}" aria-label="${prev?'Previous':'Next'} · ${esc(niceDay(d,true))}">${prev?'‹':'›'}</a>`:'';
    const title=M.is_today?'Today':M.future?'Plan':'Workout';
    return `<div class="mast"><h1>${title}</h1><div class="pair">${arrow(M.prev,true)}
      <span class="muted">${esc(niceDay(M.day))}</span>${arrow(M.next,false)}</div></div>
      ${waitingCard()}${planWarning()}${M.plan.issue_count?'':M.planned_any?next():noPlan()}
      ${(M.pending||[]).map(s=>`<p class="sync" role="status">Syncing… · ${esc(s.exercise||'Set')} · ${esc(s.time)}</p>`).join('')}
      ${recap()}${notesCard()}<div class="pair"><h2>${M.exercises.length?'Exercises':''}</h2><a href="/replay/">All sets ›</a></div>`;
  }


  // Keep one in-memory snapshot for drill-downs. Every visit and explicit refresh reads anew.
  let log=null, byDay, byRec, exercise, selected, month, request, dayOpen;
  const historyBox=()=>$('history');
  // ISO dates belong to the workout log. Use UTC arithmetic so travel and DST never move a set.
  const monthOf=d=>d.slice(0,7);
  const iso=t=>new Date(t).toISOString().slice(0,10);
  const DAY=86400000;
  function calendar(){
    const first=dateValue(month+'-01'), start=new Date(first);
    const next=Date.UTC(start.getUTCFullYear(),start.getUTCMonth()+1,1);
    const label=start.toLocaleDateString('en-US',{month:'long',year:'numeric',timeZone:'UTC'});
    const before=(start.getUTCDay()+6)%7;
    let cells='',days=0,sets=0;
    for(let t=first;t<next;t+=DAY){
      const d=iso(t),n=byDay.get(d)?.sets.length||0;
      const current=d===log.today?' aria-current="date"':'';
      const number='<span>'+Number(d.slice(-2))+'</span>';
      if(n){
        days++;sets+=n;
        cells+=`<button class="date" data-day="${d}"${current} aria-label="${niceDay(d,true)}, ${count(n,'set')}">${number}</button>`;
      }else cells+=`<div class="date${d>log.today?' future':''}"${current}>${number}</div>`;
    }
    const weekdays=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map(d=>'<span class="weekday">'+d+'</span>').join('');
    // A week crossing a month boundary keeps its full coach total.
    const firstMonday=iso(first-before*DAY),until=iso(next);
    const weeks=log.weeks.filter(([d])=>d>=firstMonday&&d<until).map(([d,n,k])=>{
      const end=iso(dateValue(d)+6*DAY),partial=end>log.today;
      return `<div class="pair"><span>${short(d)} – ${short(partial?log.today:end)}${partial?' · so far':''}</span>
        <span>${count(n,'day')} · ${count(k,'set')}</span></div>`;
    }).join('');
    const prev=monthOf(iso(first-DAY)),after=monthOf(until);
    return `<section class="card" id="training"><div class="pair"><h2>Training days</h2>
      <span class="muted">${count(days,'day')} · ${count(sets,'set')}</span></div>
      <div class="month">
        <button data-month="${prev}" aria-label="Previous month" ${prev<monthOf(log.days[0].day)?'disabled':''}>‹</button>
        <h3 tabindex="-1" aria-live="polite">${label}</h3>
        <button data-month="${after}" aria-label="Next month" ${after>monthOf(log.today)?'disabled':''}>›</button>
      </div>
      <div class="calendar">${weekdays}${'<span aria-hidden="true"></span>'.repeat(before)}${cells}</div>
      ${days?'':'<p class="muted">No sets recorded this month.</p>'}
      <div class="month-foot">
        <span class="calendar-key muted">${month===monthOf(log.today)?
          '<i class="trained"></i>Workout<i class="today"></i>Today':
          '<button class="link" data-month="'+monthOf(log.today)+'">This month</button>'}</span>
        <details><summary>Weekly totals</summary>${weeks}</details>
      </div></section>`;
  }
  function sessionSet(s){return byRec.get(s.estimate_rec);}
  function topSet(s){return byRec.get(s.top_rec);}
  function topText(s,e){
    if(!s.top)return 'No top set';
    const [weight,reps]=s.top.split('x'),set=topSet(s);
    return wText(+weight,(set?.setup?.stick_on||e.on)==='body')+' × '+reps+(set?.runs?.length?' per side':'');
  }
  function previous(){
    document.querySelectorAll('[data-previous]').forEach(el=>{
      const e=log?.exercises.find(x=>x.key===el.dataset.previous);
      const s=e?.sessions.slice().reverse().find(x=>x.day<M.day&&x.top);
      el.innerHTML=s?`<button class="link" data-history="${esc(e.key)}">Last time · ${short(s.day)} · ${esc(topText(s,e))}${topSet(s)?.source==='plan'?' · From plan':''}</button>`:'';
    });
  }
  function setupTag(s){
    const set=sessionSet(s),f=set?.setup;
    return [f?.machine,set?.actual_variation].filter(Boolean).join(' · ');
  }
  function comparable(a,b){
    const x=sessionSet(a),y=sessionSet(b);
    if(!x||!y||x.setup?.uncertain||y.setup?.uncertain)return false;
    const fx=x.setup||{},fy=y.setup||{};
    if(fx.stick_on!==fy.stick_on||fx.machine!==fy.machine||fx.concentric_is!==fy.concentric_is)return false;
    if(isMachine(fx.stick_on||exercise.on)&&!fx.machine)return false;
    if((x.planned_variation&&!x.actual_variation)||(y.planned_variation&&!y.actual_variation))return false;
    return x.actual_variation===y.actual_variation&&!!x.sides===!!y.sides;
  }
  function graph(){
    const a=exercise.sessions, values=a.map(s=>s.e1rm).filter(x=>x!=null);
    if(!values.length)return `<p class="muted">${exercise.on==='body'?'Only added load is known. No body-weight max estimate.':'No eligible working set for an estimate yet.'}</p>`;
    const lo=Math.min(...values),hi=Math.max(...values),start=dateValue(a[0].day),span=dateValue(a.at(-1).day)-start;
    const x=s=>span?44+264*(dateValue(s.day)-start)/span:176;
    const y=v=>hi===lo?66:112-92*(v-lo)/(hi-lo);
    const s=a[selected], set=sessionSet(s);
    const lines=[...new Set([lo,Math.round((hi+lo)/2),hi])].map(v=>
      `<path d="M44 ${y(v)}H308"/><text x="37" y="${y(v)+4}" text-anchor="end">${v}</text>`).join('');
    const path=a.map((p,i)=>p.e1rm==null?'':(i&&comparable(a[i-1],p)?'L':'M')+x(p)+' '+y(p.e1rm)).join(' ');
    const points=a.map((p,i)=>p.e1rm==null?'':`<circle cx="${x(p)}" cy="${y(p.e1rm)}" r="${i===selected?5:3.5}" class="${i===selected?'selected':''}"/>`).join('');
    const value=s.e1rm==null?'No estimate':'At least '+s.e1rm+' '+U();
    return `<h3>Estimated one-rep max</h3>
      <div class="pair"><div aria-live="polite">${s.e1rm==null?'No estimate':'At least <strong class="bigvalue">'+s.e1rm+' '+U()+'</strong>'}</div>
        <span class="muted">${short(s.day)}</span></div>
      <svg class="plot" viewBox="0 0 320 144" role="slider" tabindex="0" aria-label="Estimate by session"
        aria-valuemin="1" aria-valuemax="${a.length}" aria-valuenow="${selected+1}" aria-valuetext="${short(s.day)}, ${value}">
        ${lines}<path class="guide" d="M${x(s)} 10V119"/><path class="curve" d="${path}"/>${points}
        <text x="44" y="139">${short(a[0].day)}</text>${span?'<text x="308" y="139" text-anchor="end">'+short(a.at(-1).day)+'</text>':''}
      </svg>
      <div class="source pair"><button class="link" data-day="${s.day}">${set?'Based on '+esc(result(set,exercise.on)):'See this session'}
        <span class="detail">${set?source(set)+' · ':''}${esc(setupTag(s))} View sets ›</span></button>${replay(set)}</div>`;
  }
  function choosePoint(i,focus=false){
    selected=Math.max(0,Math.min(exercise.sessions.length-1,i));
    $('trend').innerHTML=graph();
    if(focus)$('trend').querySelector('.plot')?.focus({preventScroll:true});
  }
  function strength(){
    const list=log.exercises;
    if(!list.length)return '';
    const options=list.map(e=>`<option value="${esc(e.key)}" ${exercise===e?'selected':''}>${esc(e.name)}</option>`).join('');
    return `<section class="card" id="strength"><div class="pair"><h2>Exercise</h2>
      <select id="exercise" aria-label="Exercise">${!exercise?'<option disabled selected>Choose a lift</option>':''}${options}</select></div>
      <div id="exercise-results">${exerciseResults()}</div></section>`;
  }
  function exerciseResults(){
    if(!exercise)return '<p>No saved sets for this exercise yet.</p>';
    const a=exercise.sessions;
    const rows=a.slice().reverse().map(s=>{
      const top=topSet(s),estimate=sessionSet(s);
      const differs=estimate&&top&&estimate.source!==top.source;
      return `<button class="lineup" data-day="${s.day}"><span>${short(s.day)}
        <span class="detail">${top?source(top):'View sets'}</span></span>
        <span>${esc(topText(s,exercise))}<span class="detail">${s.e1rm!=null?'Est. max · at least '+s.e1rm+' '+U()+(differs?' · '+source(estimate):''):'No estimate'}</span></span></button>`;
    }).join('');
    return `<p class="muted">${a.length===1?'First session · baseline':count(a.length,'session')}${isMachine(exercise.on)?' · Compare only on the same machine.':''}</p>
      <div id="trend">${graph()}</div><p class="kicker">Heaviest working sets</p>${rows}
      <details><summary>How to read this</summary><p>The heaviest working set wins, then the most reps at that load.
      A count can come from your plan. For two sides we use the smaller count.</p>
      <p>Each point uses the best eligible working set that day, which may be lighter. One rep uses the load.
      Otherwise the estimate is load × (1 + reps ÷ 30), rounded down. We skip warm-ups, body weight,
      missing loads and sets waiting for your count. Gaps can also mean different setups or variations.</p></details>`;
  }
  function showDay(day){
    const item=byDay.get(day);
    if(!item){draw();return;}
    dayOpen=day;
    const sets=item.sets.map(s=>{
      const on=log.exercises.find(e=>e.key===s.key)?.on;
      const meta=[s.time,s.warm?'Warm-up':'',source(s),variationText({done:s}),s.setup&&setupLine(s.setup)].filter(Boolean);
      return `<div class="recent pair"><div><b>${esc(s.exercise||'Unnamed set')}</b><br>${esc(result(s,on))}
        <span class="detail">${esc(meta.join(' · '))}</span></div>${replay(s)||'<small class="muted">No replay</small>'}</div>`;
    }).join('');
    historyBox().innerHTML=`<button class="link" id="back-history">‹ History</button>
      <h1>${niceDay(day,true)}</h1><section class="card"><h2>${count(item.sets.length,'saved set')}</h2>${sets}</section>`;
  }
  function draw(){
    dayOpen=null;
    historyBox().innerHTML=`<div class="pair"><h1>History</h1><button class="link" id="refresh-history">Refresh</button></div>
      ${!log.days.length?'<section class="card"><h2>No workouts saved yet</h2><p>Your first saved set will appear here.</p></section>':
       `<span class="muted">${count(log.days.length,'training day')} · ${count(log.weeks.reduce((sum,w)=>sum+w[2],0),'set')} since ${short(log.days[0].day)}</span>
        ${calendar()}${strength()}`}`;
  }
  function pick(key){
    exercise=log.exercises.find(e=>e.key===key);
    selected=(exercise?.sessions.length||1)-1;
  }
  async function load(key,refresh=false){
    request?.abort();
    const current=request=new AbortController();
    const timeout=setTimeout(()=>current.abort(),35000);
    historyBox().innerHTML='<h1>History</h1><p role="status">Loading saved workouts…</p>';
    log=null;dayOpen=null;byDay=null;byRec=null;
    previous();
    try{
      const r=await fetch('/today/history.json',{cache:'no-store',credentials:'same-origin',signal:current.signal});
      if(!r.ok)throw Error(r.status);
      const data=await r.json();
      if(request!==current)return;
      log=data;
      byDay=new Map(log.days.map(d=>[d.day,d]));
      byRec=new Map(log.days.flatMap(d=>d.sets.map(s=>[s.rec,s])));
      if(!refresh||!log.days.length||!month||month<monthOf(log.days[0].day)||month>monthOf(log.today))
        month=monthOf(log.today);
      log.exercises.sort((a,b)=>a.name.localeCompare(b.name));
      pick(key||log.exercises.find(e=>e.key===M.next_set?.key)?.key||
        log.days.at(-1)?.sets.find(s=>s.key)?.key||log.exercises[0]?.key);
      if(views[index].view==='day')showDay(views[index].detail);
      else draw();
      previous();
      if(!refresh&&key&&views[index].view==='history')$('strength')?.scrollIntoView();
    }catch(e){
      if(request!==current)return;
      historyBox().innerHTML='<h1>History</h1><p role="alert">'+(e.message==='401'?
        '<a href="/signin?next=/today">Sign in again to see your workouts</a>':
        'Couldn’t load your workouts. <button class="link" id="refresh-history">Try again</button>')+'</p>';
    }finally{clearTimeout(timeout);}
  }


  // Browser Back unwinds the replay, then the day, then History. Keep workout data out
  // of the URL and browser state. The document (and its Bluetooth connection) stays live.
  const views=[{view:'today'}];
  let index=0;
  const replayPath=/^\/replay\/\d{1,5}(?:-\d{8}-\d{4})?(?:-[a-z0-9]{1,8})?\.html$/;
  function frame(path,hash=''){
    const player=$('player');
    player.querySelector('iframe')?.remove();
    const f=document.createElement('iframe');
    f.title='Workout replay';
    f.setAttribute('sandbox','allow-scripts');
    const status=$('replay-status');
    status.replaceChildren(document.querySelector('.brand svg').cloneNode(true),'Loading replay…');
    f.onload=()=>setTimeout(()=>{
      if(f.isConnected&&status.textContent)status.textContent='Replay unavailable. Return to your workout and try again.';
    },1500);
    f.src=path+'?inline=1'+hash;
    player.append(f);
  }
  function navigate(view,detail){
    dayRequest++;
    views[index].scroll=scrollY;
    views.splice(++index,Infinity,{view,detail});
    history.pushState({buddy:index},'');
    display();
  }
  function display(){
    const {view,detail,scroll}=views[index], player=$('player');
    if(view==='replay'){
      $('close-replay').textContent='‹ Back to '+(historyBox().hidden?'Today':'History');
      player.showModal();
      frame(detail);
      return;
    }
    if(player.open){
      player.querySelector('iframe')?.remove();
      player.close();
    }
    const today=view==='today';
    if(today){
      request?.abort();request=null;
    }
    const opening=historyBox().hidden&&!today;
    $('workout').hidden=!today;
    historyBox().hidden=today;
    $('show-today').setAttribute('aria-pressed',today);
    $('show-history').setAttribute('aria-pressed',!today);
    if(opening)load(detail);
    else if(view==='day'&&log&&dayOpen!==detail)showDay(detail);
    else if(view==='history'&&dayOpen)draw();
    window.scrollTo(0,scroll||0);
  }
  // Date arrows use the same day model as the live poll. A response may never
  // replace a correction or placement save that started while it was loading.
  let dayRequest=0;
  async function changeDay(day){
    if(writes.length||dragging){err('Finish saving before changing days.');return;}
    const id=++dayRequest, started=revision;
    try{
      const r=await fetch('/today/data.json?day='+encodeURIComponent(day),{cache:'no-store',credentials:'same-origin'});
      if(!r.ok)throw Error();
      const model=await r.json();
      if(id!==dayRequest||index!==0)return;
      if(started!==revision||dragging||model.day!==day)throw Error();
      revision++;
      M=model;
      for(const k of ['sel','info','ask','endq','fx','del','fix','machines'])ui[k]={};
      history.replaceState({buddy:0},'',M.is_today?'/today':'/today?day='+M.day);
      render();
      window.scrollTo(0,0);
    }catch(_){if(id===dayRequest)err('Couldn’t open that day. Try again.');}
  }
  function start(){
    history.scrollRestoration='manual';
    history.replaceState({buddy:0},'');
    window.addEventListener('popstate',ev=>{
      const next=ev.state?.buddy;
      if(!views[next]||index===next)return;
      views[index].scroll=scrollY;index=next;display();
    });
    $('show-today').onclick=()=>{
      if(index)history.go(-index);
      else if(!M.is_today)changeDay(M.today);
      else window.scrollTo(0,0);
    };
    $('show-history').onclick=()=>{
      if(historyBox().hidden)navigate('history');
      else if(dayOpen)history.back();
      else window.scrollTo(0,0);
    };
    $('close-replay').onclick=()=>history.back();
    $('player').oncancel=ev=>{ev.preventDefault();history.back();};
    window.addEventListener('message',ev=>{
      const f=$('player').querySelector('iframe');
      if(!f||ev.source!==f.contentWindow)return;
      if(ev.data==='replay-ready')$('replay-status').textContent='';
      else if(ev.data==='close-replay')history.back();
      else if(replayPath.test(ev.data?.path)){
        views[index].detail=ev.data.path;
        frame(ev.data.path,/^#g-[\w-]+$/.test(ev.data.hash)?ev.data.hash:'');
      }
    });
    document.addEventListener('click',ev=>{
      if(ev.target.closest('a[href="#stick"],a[href="/today?setup=1"]')){
        ev.preventDefault();
        $('stick').open=true;
        if(ev.target.closest('a[href="/today?setup=1"]'))$('setup').open=true;
        $('stick').scrollIntoView();return;
      }
      const date=ev.target.closest('.mast a');
      if(date&&!ev.ctrlKey&&!ev.metaKey&&!ev.shiftKey){
        ev.preventDefault();changeDay(new URL(date.href).searchParams.get('day')||M.today);return;
      }
      const a=ev.target.closest('a.rp');
      if(a&&!ev.ctrlKey&&!ev.metaKey&&!ev.shiftKey&&a.origin===location.origin&&replayPath.test(a.pathname)){
        ev.preventDefault();navigate('replay',a.pathname);return;
      }
      const b=ev.target.closest('button');
      if(!b)return;
      const d=b.dataset;
      if('history' in d)navigate('history',d.history);
      if('day' in d)navigate('day',d.day);
      if(b.id==='back-history')history.back();
      if(b.id==='refresh-history')load(exercise?.key,true);
      if('month' in d){
        month=d.month;
        $('training').outerHTML=calendar();
        $('training').querySelector('.month h3').focus({preventScroll:true});
      }
    });
    historyBox().onchange=ev=>{
      if(ev.target.id!=='exercise')return;
      // Replacing and refocusing a select can reopen the native iPhone picker.
      pick(ev.target.value);
      $('exercise-results').innerHTML=exerciseResults();
    };
    historyBox().onclick=ev=>{
      const plot=ev.target.closest('.plot');
      if(!plot)return;
      const a=exercise.sessions,pt=plot.createSVGPoint();
      pt.x=ev.clientX;pt.y=ev.clientY;
      const x=pt.matrixTransform(plot.getScreenCTM().inverse()).x;
      const first=dateValue(a[0].day),t=first+(x-44)/264*(dateValue(a.at(-1).day)-first);
      choosePoint(a.reduce((k,s,j)=>Math.abs(dateValue(s.day)-t)<Math.abs(dateValue(a[k].day)-t)?j:k,0));
    };
    historyBox().onkeydown=ev=>{
      if(!ev.target.matches('.plot'))return;
      const n={ArrowLeft:selected-1,ArrowRight:selected+1,Home:0,End:exercise.sessions.length-1}[ev.key];
      if(n!=null){ev.preventDefault();choosePoint(n,true);}
    };
    window.addEventListener('today-rendered',()=>{
      previous();
      if(!historyBox().hidden&&log&&$('refresh-history')&&M.day===log.today){
        const recorded=byDay.get(M.day)?.sets||[];
        if(M.figures.sets!==recorded.length||recorded.some(s=>findSet(s.rec)?.done_reps!==s.done_reps))
          $('refresh-history').textContent='Workout changed · Refresh';
      }
    });
  }
  return {heading,overview,start};
})();
"""


# This runs inside the sandboxed replay. Only the parent can navigate to another
# recording. It checks the sending window and accepts only local recording paths.
REPLAY_NAV = """
<style>a.back{display:none}</style>
<script>
parent.postMessage('replay-ready','*');
document.addEventListener('click',event=>{
  const chip=event.target.closest('.sets a');
  if(!chip)return;
  event.preventDefault();
  parent.postMessage({path:chip.pathname,hash:chip.hash},'*');
});
document.addEventListener('keydown',event=>{
  if(event.key==='Escape')parent.postMessage('close-replay','*');
});
</script>
"""
