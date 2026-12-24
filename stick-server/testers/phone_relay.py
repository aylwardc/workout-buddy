"""Signed-in Today phone relay. Only the signed stick protocol crosses the link."""
import json
import re


def render(nonce, sticks):
    ids = [sid for sid in sticks if re.fullmatch('[a-z0-9]{4,32}', sid)]
    return HTML.replace('__NONCE__', nonce).replace('__SCRIPT__', SCRIPT.replace('__STICKS__', json.dumps(ids)))


HTML = r"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Phone relay · Workout Buddy</title>
<style>
body{margin:2rem auto;padding:0 1.2rem;max-width:29rem;font:17px/1.5 system-ui;color:#162b27;background:#fafaf5}
button{font:inherit;font-weight:bold;background:#135343;color:white;padding:.75rem 1.3rem;border:0;border-radius:.7rem}
button:disabled{opacity:.55}a{color:#135343}output{display:block;margin:1.2rem 0;font-weight:600}
small{display:block;margin-top:1.3rem}li{padding:.3rem}
</style>
<a href="/today">‹ Today</a>
<h1>Phone relay</h1>
<ol><li>Open Lift. If Bluetooth is off, select Settings → Phone relay and press Front.</li>
<li>Tap Connect and select Workout Buddy. Enter the six digits shown on your stick if asked.</li>
<li>Once linked, return to Lift. Leave this page open and your phone awake.</li></ol>
<button id="connect">Connect</button>
<output id="state" role="status">Ready to connect</output>
<small>Keep this page open. It retries a dropped connection automatically. Unsent sets stay on the stick.
Use Front on the Phone relay row to turn Bluetooth off.</small>
<script nonce="__NONCE__">__SCRIPT__</script></html>"""

SCRIPT = r"""
'use strict';
const allowed = __STICKS__;
const serviceId = 'b41a0000-2d32-46a6-9011-90d28ab5202b';
const writeId = serviceId.replace('0000-', '0001-'), notifyId = serviceId.replace('0000-', '0002-');
const encode = s => new TextEncoder().encode(s);
const decode = bytes => new TextDecoder().decode(bytes);
const button = document.getElementById('connect'), state = document.getElementById('state');
const show = s => { state.textContent = s; };
let link = null;
function receive(l, frame) {
  if (frame.byteLength <= 8) throw Error('Incomplete Bluetooth packet.');
  const id = frame.getUint32(0,true), pos = frame.getUint32(4,true);
  const at = pos & 0x7fffffff, n = frame.byteLength-8;
  if (!at) {
    // A new request supersedes a reply the stick stopped waiting for.
    l.inflight=null;
    l.rx = {id, used:0, parts:[]};
  }
  const r = l.rx;
  if (!r || r.id !== id || r.used !== at || at+n > 3146240) throw Error('Transfer interrupted.');
  r.parts.push(new Uint8Array(frame.buffer,frame.byteOffset+8,n).slice());
  r.used += n;
  if (!(pos >>> 31)) return;
  l.rx = null;
  const data = new Uint8Array(r.used);
  let offset=0;
  for (const p of r.parts) {data.set(p,offset);offset+=p.length;}
  return forward(l,id,data);
}
async function write(ch, bytes) {
  if (ch.writeValueWithResponse) await ch.writeValueWithResponse(bytes);
  else await ch.writeValue(bytes);
}
async function forward(l,id,data) {
  const sep = data.indexOf(10);
  if (sep < 1 || sep > 512) throw Error('Invalid message.');
  const h = JSON.parse(decode(data.subarray(0,sep)));
  if (!allowed.includes(h.stick)) {
    if(l.device)end(l,'Sign in with the account paired to this stick.');
    throw Error('Sign in with the account paired to this stick.');
  }
  const upload = /^\/stick\/lift\/up\?n=[1-9][0-9]{0,4}$/.test(h.path);
  const post = upload || h.path === '/stick/control';
  if (!post && !['/stick/lift/plan','/stick/lift/plan?fresh=1',
                 '/stick/lift/plan?rows=64','/stick/lift/plan?rows=64&fresh=1',
                 '/stick/lift/plan?rows=64&resume=16','/stick/lift/plan?rows=64&resume=16&fresh=1',
                 '/stick/lift/profiles'].includes(h.path))
    throw Error('Unsupported request.');
  l.inflight=id;
  if (upload) show('Sending a saved set…');
  const res = await fetch(h.path,{method:post?'POST':'GET',body:post?data.subarray(sep+1):undefined,
    cache:'no-store',redirect:'error',credentials:'omit',signal:l.abort.signal,
    headers:{'X-Stick':h.stick,'X-Time':h.time,'X-Sign':h.sig,'X-Workout-Route':'phone','Content-Type':'application/octet-stream'}});
  const sig = res.headers.get('X-Reply-Sign'), time = res.headers.get('X-Time');
  if (!sig || !time) throw Error('No signed response. Try again in a minute.');
  const body = new Uint8Array(await res.arrayBuffer());
  if (body.length > 16384) throw Error('Reply too large.');
  const head = encode(JSON.stringify({code:res.status,time,sig})+'\n');
  const msg = new Uint8Array(head.length+body.length);
  msg.set(head); msg.set(body,head.length);
  for (let at=0;at<msg.length;) {
    if (link !== l || l.inflight!==id) return;
    let n = Math.min(l.chunk,msg.length-at);
    const frame = new Uint8Array(n+8), v = new DataView(frame.buffer);
    v.setUint32(0,id,true);v.setUint32(4,at+(at+n===msg.length?0x80000000:0),true);
    frame.set(msg.subarray(at,at+n),8);
    await write(l.ch,frame);
    at+=n;
  }
  if (link!==l || l.inflight!==id)return;
  l.inflight=null;
  clearTimeout(l.stall);
  if(res.ok)l.tries=0;
  if (res.ok && upload) {
    l.sent++;
    if(typeof refreshStick==='function')refreshStick();
  }
  show(res.ok ? 'Linked · '+l.sent+' upload receipts returned' : 'Service replied '+res.status+'. Waiting for retry.');
}
// One user selection per session. A fresh link object owns each GATT attempt,
// so late packets, writes and disconnects from a previous attempt are inert.
const delays = [1000,2000,4000,8000,15000,30000];
function clearAttempt(l) {
  clearTimeout(l.timer);
  clearTimeout(l.stall);
  l.abort.abort();
  l.notify?.removeEventListener?.('characteristicvaluechanged',l.packet);
  l.device?.removeEventListener?.('gattserverdisconnected',l.dropped);
  if (l.device?.gatt?.connected) {
    try { l.device.gatt.disconnect(); } catch (_) {}
  }
}
function end(l, reason) {
  if (link !== l) return;
  link = null;
  clearAttempt(l);
  releaseWake();
  show(reason);button.textContent='Connect';button.disabled=!allowed.length;
}
let wake = null;
function releaseWake(){
  const old=wake;wake=null;
  if(old)old.release().catch(()=>{});
}
async function keepAwake() {
  if(!link || document.hidden || !navigator.wakeLock || (wake && !wake.released))return;
  try {
    const lock=await navigator.wakeLock.request('screen');
    if(!link || document.hidden || (wake && !wake.released))await lock.release();
    else wake=lock;
  } catch (_) {} // screen lock is optional
}
function attempt(device, tries=0, sent=0) {
  return {device,tries,sent,chunk:12,abort:new AbortController()};
}
function retry(l,why) {
  if(link!==l)return;
  if(!l.device || l.tries>=delays.length) {
    end(l,why+' Unsent sets stay on the stick. Tap Connect to retry.');
    return;
  }
  const next=link=attempt(l.device,l.tries+1,l.sent);
  clearAttempt(l);
  const ms=delays[l.tries];
  button.textContent='Stop reconnecting';button.disabled=false;
  show(why+' Reconnecting in '+ms/1000+'s ('+next.tries+'/'+delays.length+').');
  next.waiting=true;
  next.timer=setTimeout(()=>resume(next),ms);
}
function resume(l){
  if(link!==l || !l.waiting || document.hidden)return;
  clearTimeout(l.timer);
  l.waiting=false;
  connect(l);
}
function watch(l,ms,why){
  clearTimeout(l.stall);
  l.stall=setTimeout(()=>retry(l,why),ms);
}
async function connect(l) {
  if(link!==l)return;
  if(!l.device?.gatt){end(l,'Bluetooth unavailable. Open Today in Bluefy.');return;}
  button.disabled=false;
  button.textContent=l.tries?'Stop reconnecting':'Disconnect';
  show(l.tries?'Reconnecting to Workout Buddy…':'Connecting…');
  const d=l.device;
  l.dropped=()=>retry(l,'Bluetooth disconnected.');
  d.addEventListener('gattserverdisconnected',l.dropped);
  watch(l,30000,'Connection timed out.');
  try {
    const srv=await d.gatt.connect();
    if(link!==l){
      if(link?.device!==d && d.gatt.connected)d.gatt.disconnect();
      return;
    }
    const svc=await srv.getPrimaryService(serviceId);
    if(link!==l)return;
    l.notify=await svc.getCharacteristic(notifyId);
    if(link!==l)return;
    l.ch=await svc.getCharacteristic(writeId);
    if(link!==l)return;
    l.packet=e=>{
      if(link!==l)return;
      try{
        const v=e.target.value;
        l.chunk=Math.max(l.chunk,Math.min(160,v.byteLength-8));
        const sent=receive(l,v);
        if(sent) {
          watch(l,25000,'Sync stalled.');
          const id=v.getUint32(0,true);
          sent.catch(()=>{if(l.inflight===id || (!l.inflight && !l.rx))retry(l,'Transfer interrupted.');});
        } else {
          if(l.rx.used===v.byteLength-8)show('Receiving from the stick…');
          watch(l,12000,'Bluetooth transfer stalled.');
        }
      } catch (_) {retry(l,'Bluetooth transfer interrupted.');}
    };
    l.notify.addEventListener('characteristicvaluechanged',l.packet);
    await l.notify.startNotifications();
    if(link!==l)return;
    show('Check your stick for the Bluetooth code.');
    await write(l.ch,new Uint8Array([1]));
    if(link!==l)return;
    if(!l.rx && !l.inflight)clearTimeout(l.stall);
    button.textContent='Disconnect';
    show('Linked · '+l.sent+' upload receipts returned. Waiting for your stick…');
    keepAwake();
  }catch(_){retry(l,'Could not link to the stick.');}
}
button.onclick = async () => {
  if(link){end(link,'Disconnected.');return;}
  const l=link=attempt(null);
  button.disabled=true;
  try {
    l.device=await navigator.bluetooth.requestDevice({filters:[{services:[serviceId]}]});
  } catch (_) {end(l,'No stick selected. Tap Connect to try again.');return;}
  await connect(l);
};
document.addEventListener('visibilitychange',()=>{
  if(!link || document.hidden)return;
  if(link.waiting)resume(link);
  else if(link.ch && !link.device.gatt.connected)retry(link,'Bluetooth disconnected.');
  else if(link.ch)keepAwake();
});
if (!navigator.bluetooth || !allowed.length) {
  button.disabled=true;
  show(!allowed.length?'Pair your stick first.':'Open this page in a Bluetooth browser such as Bluefy.');
}
"""

# Pairing and Today share the same public message. No account, callback URL or pairing data.
COACH_HTML = """<p>Paste this prompt into your AI chat to connect your coach.</p>
<button type="button" class="btn pri" id="copy-prompt">Copy setup prompt</button>
<output id="setup-copy-prompt" role="status"></output>
<details><summary>View prompt</summary>
<p class="copy-text" id="setup-prompt">Connect this chat to Workout Buddy via MCP at __ORIGIN__/mcp
Use an existing connection or add one.
If you can’t connect directly, walk me through this app’s setup one step at a time.
Run whoami first. Show the masked account and app code. Wait for me to confirm both before reading my workouts. Then use start_chat and setup_status if available. Check my stick and guide me through my first set and replay. Ask before making changes.</p></details>
<details><summary>Need just the MCP address?</summary>
<p class="copy-text" id="setup-url">__ORIGIN__/mcp</p>
<button type="button" class="btn" id="copy-url">Copy address</button>
<output id="setup-copy-url" role="status"></output></details>"""


COPY_JS = r"""
function bindCopy(key, message){
  const source=document.getElementById('setup-'+key);
  const status=document.getElementById('setup-copy-'+key);
  document.getElementById('copy-'+key).onclick=async ()=>{
    try{
      await navigator.clipboard.writeText(source.textContent);
      status.textContent=message;
    }catch(_){
      if(source.parentElement?.tagName==='DETAILS')source.parentElement.open=true;
      status.textContent='Select the text and copy it manually.';
    }
  };
}
bindCopy('prompt','Copied. Paste it into your coach chat.');
bindCopy('url','Address copied.');
"""


# Keep the link outside the part of Today that gets replaced on every redraw.
PANEL = """<details id="stick" class="fold"><summary><span>Stick <small id="stick-status">Checking…</small></span></summary>
<div>
<p id="stick-account">Today · <b id="setup-account">Checking…</b> ·
<a href="/signin?next=/today%3Fsetup%3D1">Switch account</a></p>
<details id="setup"><summary>Get started with your coach</summary>
<div id="setup-chat">
""" + COACH_HTML + """
<p id="setup-apps" aria-live="polite"></p>
</div>
<details name="steps" id="setup-stick"><summary>Install or set up your stick manually</summary>
<p id="setup-next" role="status">Checking your setup…</p>
<p><b>Already running Workout Buddy for this service?</b> Skip installation and go to Wi-Fi and pairing.</p>
<p>Only install on a <b>new or expendable M5Stack StickS3</b>. Confirming the erase removes everything,
including unsent sets.</p>
<p>Open this link in desktop Chrome or Edge. On a phone, copy just this address to your computer.
Sign in there privately with the same Google account.</p>
<p class="copy-text"><a id="setup-install" href="/install/">Open the USB installer</a></p>
<button type="button" class="btn pri" id="copy-install">Copy installer link</button>
<output id="setup-copy-install" role="status"></output>
<p>Check the service and case label. Connect a USB-C data cable, choose the stick’s port yourself
and cancel if unsure. Wait for verification before unplugging.</p>
<details><summary>Wi-Fi and pairing</summary>
<ol><li>Scan the stick’s Wi-Fi QR with your phone and tap Join.
Open Settings → Wi-Fi → Add a network if you need the QR again.</li>
<li>Choose a 2.4 GHz network. Enter its password only on the stick’s local page.</li>
<li>Once your phone is back online, follow the pairing link or scan Settings → Pair.</li>
<li>Choose the Google account above. Check “Paired as” on the stick.</li></ol></details>
<p>Coach permissions are optional. For one-time help, use Settings → Coach control on the stick.</p>
</details>
<p class="fine">Keep passwords, invitation links, QR codes and pairing codes out of chat.</p>
</details>
<div id="stick-reports"></div>
<div id="stick-relay" hidden>
<h3>Bluetooth relay</h3>
<button type="button" id="connect" class="btn" disabled>Connect</button>
<output id="state" role="status"></output>
<p>For Bluetooth, open Today in Bluefy. Open Lift. If Bluetooth is off, start it in Settings → Phone relay.
Tap Connect here, choose Workout Buddy and enter the code on the stick if asked.</p>
<p>Wi-Fi syncs directly when available. Keep this page awake for live Bluetooth sync.
The page retries dropped connections while open. Return here after unlocking. Unsent sets stay on the stick.</p></div>
<details><summary>Coach permissions</summary>
<p>Choose what each app can do without opening Coach control. Clear the boxes and save to revoke.
Firmware and calibration still require confirmation on the stick.</p>
<p>A dark screen can still receive commands. On battery, the stick can sleep for 15 minutes.
Press a button to check in or use Settings → Coach standby to stay reachable for 30 minutes.
Standby uses more battery.</p>
<div id="stick-access"></div></details>
<details><summary>Gym Wi-Fi</summary>
<p>Choose Settings → Wi-Fi → Add a network. Scan the QR code and enter the password only on the
local page. Leave it blank for an open network.</p>
<p>If the venue allows sharing and requires sign-in, open Settings → Gym sign-in.
Scan the new QR code. Check the venue’s login on your phone and accept its terms yourself.
Press Side to stop sharing. The hotspot closes after three minutes.</p></details>
</div></details>"""

PANEL_JS = r"""
const el=id=>document.getElementById(id);
function add(parent,tag,text=''){
  const node=document.createElement(tag);
  node.textContent=text;
  parent.append(node);
  return node;
}
const setup=el('setup');
if(location.search==='?setup=1')el('stick').open=setup.open=true;
for(const id of ['setup-url','setup-prompt']){
  const source=el(id);
  source.textContent=source.textContent.replaceAll('__ORIGIN__',location.origin);
}
""" + COPY_JS + r"""
el('setup-install').textContent=location.origin+'/install/';
bindCopy('install','Link copied. Open it on your computer in Chrome or Edge.');
let setupDevices=null;
function accountGuide(account,apps){
  el('setup-account').textContent=account||'Check sign-in';
  el('setup-apps').textContent=!apps?.length?'':'Check your coach connection · '+
    apps.map(a=>a.app+' · '+a.id.slice(-4)).join(', ')+'. Confirm only if the account and app code match.';
}
function fresh(d){return d && d.age!==null && d.age>=0 && d.age<=150;}
function guide(devices){
  const next=el('setup-next');
  const warning=el('plan-capacity');
  if(warning){
    const large=M.plan.row_count>16;
    const legacy=large && (!devices?.length || devices.some(d=>d.report.plan_rows!==64));
    const mismatch=M.is_today && devices?.length===1 && fresh(devices[0]) &&
      devices[0].report.plan_id!==undefined &&
      devices[0].report.plan_id!==M.plan.id;
    warning.hidden=!(legacy || mismatch);
    if(legacy)warning.textContent='This plan has '+M.plan.row_count+
      ' rows. Older sticks can load only 16 and will keep their previous plan. Use 64-row firmware or shorten the plan, then hold Front in Lift.';
    else if(mismatch)warning.textContent='The stick hasn’t confirmed this plan. Hold Front in Lift to refresh and check the exercise before recording.';
  }
  const message=devices?nextSetupStep(devices):'Setup unavailable. Check your sign-in and reload Today.';
  if(next.textContent!==message)next.textContent=message;
}
function nextSetupStep(devices){
  if(!devices.length)return 'Check the screen. If you see a Wi-Fi QR, scan it with your phone. If already on Wi-Fi, open Settings → Pair.';
  if(devices.length>1)return 'Match Settings → Version to a stick name below. Check its pairing ID with your coach.';
  const d=devices[0],r=d.report;
  if(d.age===null)return 'Compare Settings → Paired as with Today. Keep the stick online for its first report.';
  if(!fresh(d))return 'Wake the stick with a button. Check its name in Settings → Version if this pairing looks unfamiliar.';
  if(r.pending_sets)return 'Keep your stick connected. Check Today for the saved set before recording again.';
  if(!M.is_today)return 'Return to today’s date to check your workout.';
  if(r.calibrated===0)return 'Open Lift and press Front at Calibrate. Follow all six positions on a steady table. Wait for each beep and finish screen down. Two beeps mean saved.';
  if(M.plan.issue_count)return 'Fix the rows listed in Today, then hold Front in Lift to refresh.';
  if(M.plan.row_count>16 && r.plan_rows!==64)return 'This plan needs 64-row firmware. Verify stick support before lifting.';
  if(M.figures.sets>0)return 'Check the exercise, time and actual reps in Today. Tap Replay if available.';
  if(!M.planned_any)return 'Agree on a workout date and exercises with your coach before saving a plan.';
  if(!r.calibrated)return 'Check calibration on the stick. This report does not confirm it.';
  if(M.plan.source==='sheet' && M.plan.id && r.plan_id===M.plan.id)
    return 'Plan confirmed. Check the exercise in Lift. Front starts the countdown and Front again stops recording.';
  return 'In Lift, tap Front on No plan or Plan done. If a set is showing, hold Front to refresh. Always confirm the exercise before recording.';
}
window.addEventListener('today-rendered',()=>{if(setupDevices)guide(setupDevices);});
function permissions(parent,d){
  if(!d.apps.length) add(parent,'p','Connect a coach app first.');
  if(d.age!==null && !d.report.background) add(parent,'p','This stick needs compatible firmware for ongoing access.');
  for(const app of d.apps){
    const field=add(parent,'fieldset');
    add(field,'legend',app.app+' · '+app.since+' · '+app.id.slice(-4));
    const choices=[['sync','Sync plans and saved sets'],['settings','Adjust brightness'],
                   ['network','Control radios, scan and start Wi-Fi setup']];
    if(d.report.poll_s || app.scopes.includes('alerts'))
      choices.push(['alerts','Alerts · wake screen, show messages and beep']);
    const boxes=choices.map(([key,label])=>{
      const line=add(field,'label'), box=add(line,'input');
      box.type='checkbox';
      box.checked=app.scopes.includes(key);
      box.value=key;
      line.append(' '+label);
      return box;
    });
    const save=add(field,'button','Save permissions'), result=add(field,'output');
    save.className='btn';
    save.type='button';
    field.onchange=()=>{result.textContent='Unsaved';};
    save.onclick=async ()=>{
      field.disabled=true;
      result.textContent='Saving…';
      try{
        const scopes=boxes.filter(box=>box.checked).map(box=>box.value);
        const resp=await fetch('/today/device-access',{method:'POST',credentials:'same-origin',
          headers:{'Content-Type':'application/json','X-Today-Page':'1'},cache:'no-store',
          body:JSON.stringify({stick:d.stick,id:app.id,scopes})});
        if(!resp.ok || !(await resp.json()).ok) throw Error();
        result.textContent=scopes.length?'Permissions saved':'Ongoing access off';
      }catch(_){result.textContent='Could not save. Reload Today and try again.';}
      finally{field.disabled=false;}
    };
  }
}
let initialized=false, loading=false, appList=null;
async function refreshStick(reset=false){
  if(loading)return;
  loading=true;
  const status=el('stick-status'), reports=el('stick-reports'), access=el('stick-access');
  try{
    const resp=await fetch('/today/devices.json',{cache:'no-store',credentials:'same-origin'});
    if(resp.status===401 || resp.status===404){
      if(link)end(link,'Sign in again.');
      button.disabled=true;
      access.replaceChildren();
      reports.replaceChildren();
      initialized=false;
      allowed.length=0;
    }
    if(!resp.ok)throw Error();
    const {devices,apps:authorized,account}=await resp.json();
    accountGuide(account,authorized);
    const apps=JSON.stringify(devices.map(d=>[!!d.report.poll_s,!!d.report.background,...d.apps.map(a=>a.id)]));
    reset=reset || apps!==appList;
    appList=apps;
    const ids=devices.map(d=>d.stick);
    if(initialized && !allowed.length && ids.length)initialized=false;
    if(initialized && (ids.length!==allowed.length || ids.some(id=>!allowed.includes(id)))){
      if(link)end(link,'Pairing changed. Reload Today.');
      button.disabled=true;
      access.replaceChildren();
      reports.replaceChildren();
      status.textContent='Pairing changed. Reload Today.';
      setupDevices=null;
      el('setup-next').textContent='Reload Today to check the new pairing.';
      return;
    }
    guide(devices);
    setupDevices=devices;
    if(!initialized){
      allowed.push(...ids);
      button.disabled=!navigator.bluetooth || !ids.length;
      if(!button.disabled)show('Ready to connect');
      else if(ids.length)show('Use Bluefy for Bluetooth.');
    }
    const historyOpen=reports.querySelector?.('details[open]')!=null;
    reports.replaceChildren();
    if(reset || !initialized)access.replaceChildren();
    el('stick-relay').hidden=!ids.length;
    status.textContent=ids.length?ids.length+' pairings':'Get started · No pairings';
    for(const d of devices){
      const r=d.report, name=(d.name?d.name+' · ':'')+'Pairing …'+d.stick.slice(-4);
      const age=d.age===null||d.age<0?'No report yet':d.age<60?'Under a minute ago':Math.floor(d.age/60)+' min ago';
      const route=r.direct?'Wi-Fi verified':r.relay?'Phone linked':r.wifi?'Wi-Fi joined':'No verified link';
      const detail=name+' · '+(fresh(d)?age+' · '+route+' · '+r.pending_sets+' unsent':
        d.age>150?'Last report '+age:age);
      if(ids.length===1)status.textContent=detail;
      else add(reports,'p',detail);
      if(fresh(d) && r.poll_s){
        const mode=r.timer_wake?'Timed wake':r.plugged?'USB power':'Battery';
        const standby=r.standby_s?' · Standby '+Math.ceil(r.standby_s/60)+' min':'';
        add(reports,'p','At last check · '+mode+(r.screen_on?' · Screen on':' · Screen dark')+standby);
      }
      if(d.uploads?.length){
        const hist=add(reports,'details');
        hist.open=historyOpen;
        const label=u=>({phone:'Bluetooth',wifi:'Wi-Fi'})[u.route]||'Route unknown';
        const last=d.uploads[d.uploads.length-1];
        add(hist,'summary','Recent uploads · Last via '+label(last));
        for(const u of d.uploads.slice().reverse()){
          const when=new Date(u.at*1000).toLocaleTimeString([],{hour:'numeric',minute:'2-digit',second:'2-digit'});
          add(hist,'p',when+' · #'+u.recording.split('-')[0]+' · '+label(u)+(u.duplicate?' · Already saved':''));
        }
      }
      if(reset || !initialized){
        add(access,'b',name);
        permissions(access,d);
      }
    }
    initialized=true;
  }catch(_){
    status.textContent='Could not refresh. Check sign-in.';
    reports.replaceChildren();
    accountGuide(null,null);
    setupDevices=null;
    guide(null);
  }
  finally{loading=false;}
}
refreshStick();
window.addEventListener('stick-apps-changed',()=>refreshStick(true));
setInterval(()=>{if(!document.hidden)refreshStick();},30000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshStick();});
"""


def dashboard_js():
    return '\n;(()=>{\n' + SCRIPT.replace('__STICKS__', '[]') + PANEL_JS + '\n})();'
