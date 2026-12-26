// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
import * as THREE from 'three';
import {state, ST} from './state.js';
import {$, $$, esc, nice, status, CLIENT} from './util.js';
import {isLen, fmtLen, applyUnit} from './units.js';
import {record, step, undos, redos, hold, act, snapshot} from './history.js';
import {setMode, schedule, renderFields, allParams, memo} from './form.js';
import {setTool, deselect} from './edit3d.js';
import {bump, syncProject} from './project.js';
import {scene, parts, renderer, camera, ray, V3, mat4, mmPerPx, applyFold} from './scene.js';
import {MATERIALS, MACHINES} from './catalog.js';
import {userMaterials, userMachines, machineOf, kind} from './presets.js';
import {draw} from './slice.js';
import * as lib from './library.js';

// ---------------------------------------------------------------- the person's AI assistant (lamina3d/web/mcp.py)
// An assistant paired with this tab reads and changes its project on the server. Here is the person's side: the box
// that pairs one, its changes as they arrive (each an undo step, with a line that says what and why), and the parts and
// points either side shows the other. A server without MCP says so once at load and nothing here shows or asks.
// As in seams.js, nothing here reaches into another module before initAssistant().
const api=(path='')=>`api/assistant${path}?client=${CLIENT}`, EVERY=2000;
let on=false, seen=null, key=null;          // on: this server has MCP; seen: seconds since its last call; key: the pairing just made, forgotten as the box closes
// base: {rev, mode, params, job} of the session as this page last sent or took it: what a change is measured against, the
// assistant's here and the person's on the server (base_rev). drawn: a merged answer's revision, its plan drawn, its settings not yet taken
let base=null, drawn=0, timer=null, asking=false, again=false;
let line=null, back=null, pointed=[];       // the assistant's last change; the way back to the person's model; its marks A1, A2…
let sel=new Set(), points=[], job=null, sent=false;   // the person's: part labels, {name, xyz, part}, the model they are on, whether the assistant has them
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
const setMemo=m=>{for(const k of Object.keys(memo))delete memo[k];Object.assign(memo,m)};

// ---------- slice.js: what goes with a slice, and what its answer means
export function sending(fd){if(!on)return; if(ST.paired)fd.append('base_rev',base.rev); return {mode:fd.get('mode'),params:JSON.parse(fd.get('params'))}}
export function answered(j,was){if(!on)return; if(j.merged){drawn=j.rev;look()} else base={rev:j.rev,...was,job:j.job}}

// ---------- the assistant's changes
// One look at a time, every 2 s while paired. A change waits until the page neither slices nor is about to: the person's
// own slice then goes first, and the server puts both together.
const idle=()=>!ST.timer&&!ST.busy;
async function look(){
  if(asking){again=true;return} clearTimeout(timer); asking=true; again=false;
  try{const was=base, n=await fetch(`${api()}&rev=${was.rev}`).then(r=>r.ok?r.json():null).catch(()=>null);
    if(n&&!n.paired)return pair(false);
    if(n){seen=n.seen; if(n.ask)run(n.ask);
      if(n.params&&base===was&&idle()&&(n.rev===drawn||n.by==='assistant'))await take(n,was);
      if(!same(n.pointed,pointed)){pointed=n.pointed;refresh();renderLine()}
      syncBox()}
  }finally{asking=false;if(ST.paired)timer=setTimeout(look,again?0:EVERY)}}
// What differs between the session as this page knew it and as it is, put in the form: a setting the person has changed
// since is left alone. One undo step; the plan is the assistant's own answer, drawn and not sliced again.
async function take(n,was){
  let a=null; const here=n.rev===drawn;
  if(!here){a=await fetch(`jobs/${CLIENT}/last_answer.json`,{cache:'no-store'}).then(r=>r.ok?r.json():null).catch(()=>null);
    if(base!==was||!idle()||a?.rev>n.rev)return;   // the person or the assistant went on meanwhile: the next look takes it all
    if(a?.rev!==n.rev)a=null}
  record(); const before=snapshot(), got=[], mode=n.mode!==was.mode&&ST.mode.name===was.mode&&[was.mode,n.mode], swap=n.job!==was.job;
  if(swap){const from=modelName(was.job); back=back?.to===was.job?{...back,to:n.job}:{name:from,to:n.job,put:leave(was)};   // the way back stays the person's own model while the assistant tries several
    if(n.model)keepModel({job:n.job,id:n.model}); got.push({k:'model',o:from,v:modelName(n.job)}); deselect(); $('#file').value=''; Object.assign(ST,{job:n.job,srcFile:null,fitted:false,example:n.example||ST.example});
    for(const k of Object.keys(state))if(k!=='room'&&k!=='light_video')delete state[k];
    setMode(n.mode,false); setMemo(structuredClone(n.memo||{})); Object.assign(state,structuredClone(n.params)); syncProject()}
  else{if(mode)setMode(n.mode); const at=(d,k)=>k in d?d[k]:allParams().find(p=>p.name===k)?.default, own=mode?ST.mode.params.map(p=>p.name):[];
    for(const k of new Set([...Object.keys(was.params),...Object.keys(n.params),...own])){const o=at(was.params,k),v=at(n.params,k),its=own.includes(k);
      if(k==='material_kind'||k==='stock_kind'||/^(lights?|room|light_video)$/.test(k)||!its&&(same(o,v)||!same(at(state,k),o)))continue;   // material_kind: slice() works it out from the material; the lights never go to the server
      if(v===undefined)delete state[k];else state[k]=structuredClone(v); if(!its)got.push({k,o,v})}}
  base={rev:n.rev,mode:n.mode,params:n.params,job:n.job}; drawn=0;
  typing(()=>{if(a){ST.ghostLive=false;draw(a)}else if(!here||swap)schedule(); state.units&&state.units!==ST.unit?applyUnit(state.units):renderFields()},got);
  record();
  const why=[...new Set((n.changes||[]).map(c=>c.why).filter(Boolean))].join('; '); if(mode||got.length)line={mode,got,why,before,after:snapshot()};
  if(swap){n.model||n.changes.length>1?lib.setSaved(null):lib.baseline(); ST.trail=[]; ST.trailT0=Date.now()} else lib.changed();   // an example as it opens is nobody's revision (library.js)
  act('the assistant: '+(line?told(line):'')); renderLine()}
// The form is drawn again, and somebody may be typing in it: the same box keeps the focus and what is in it, unless it is
// the setting that changed
function typing(redraw,got){const a=document.activeElement,id=a?.id,chip=a?.dataset?.chip,v=a?.value,p=a?.closest?.('[data-p]')?.dataset.p;
  redraw(); if(!p||a.isConnected||!a.matches('input:not([type=file],[type=checkbox])'))return;
  const b=chip?$(`#tabs [data-chip="${chip}"]`):id&&document.getElementById(id); if(!b)return;
  b.focus({preventScroll:true}); if(v&&!got.some(g=>g.k===p))b.value=v}
const keepModel=m=>{try{sessionStorage.lamina_model=typeof m==='string'?m:JSON.stringify(m)}catch(e){}};   // an upload's name and size, where library.js looks for them
const modelName=j=>{if(j?.startsWith('ex_'))return nice(j.slice(3));
  try{const m=JSON.parse(sessionStorage.lamina_model);if(m.job===j)return m.id[0]}catch(e){} return 'your model'};
function leave(was){const put=hold(),m=structuredClone(memo),{example,srcFile,saved}=ST,kept=sessionStorage.lamina_model;
  return()=>{if(kept)keepModel(kept);Object.assign(ST,{example,srcFile,job:was.job,fitted:false});put();setMemo(m);lib.setSaved(saved)}}

// ---------- the line: what changed, why, and the way back
const param=k=>ST.MODES.flatMap(m=>[...m.common,...m.params]).find(p=>p.name===k);
const say=(p,v)=>v==null||v===''?'none':typeof v==='boolean'?(v?'on':'off'):typeof v==='number'?(p&&isLen(p)?fmtLen(v):+v.toPrecision(6)+(p?.unit==='deg'?'°':''))
  :typeof v==='string'&&v.length<41?p?.choice_labels?.[v]||v:Array.isArray(v)&&v.length&&v.length<4&&v.every(x=>typeof x==='number')?v.map(x=>say(p,x)).join(' × '):null;   // null: too long to read in a line
function told({mode,got,said}){if(said)return said; const title=m=>ST.MODES.find(x=>x.name===m)?.title||m, all=[...(mode?[`technique ${title(mode[0])} → ${title(mode[1])}`]:[]),
    ...got.map(({k,o,v})=>{const p=param(k),n=p?.label||nice(k),a=say(p,o),b=say(p,v);return a===null||b===null?`${n} changed`:`${n} ${a} → ${b}`})];
  return all.slice(0,4).join(' · ')+(all.length>4?` · and ${all.length-4} more`:'')}
function renderLine(){const el=$('#assistline'), bits=[], canUndo=line&&!line.said&&!line.got.some(g=>g.k==='model');
  if(line)bits.push(`${esc(told(line))}${line.why?` — <i>${esc(line.why)}</i>`:''}`);
  for(const m of pointed.slice(-3))bits.push(`<b class="mk">${esc(m.name)}</b> ${esc(m.note)}`);
  el.hidden=!bits.length&&!back; el.innerHTML=`<b>🤖 Assistant:</b> <span class="w">${bits.join(' · ')}</span>${canUndo?'<button class="small" data-assist="undo">↶ undo</button>':''}${back?`<button class="small" data-assist="back">← back to ${esc(back.name)}</button>`:''}<button class="small x" data-assist="shut" title="close this line and take its marks away" aria-label="close">×</button>`}
// The newest step is undone as any step is; under later changes of the person's only what is still the assistant's goes back
function undoLine(){const l=line; line=null; renderLine();
  if(undos.at(-1)===l.before&&snapshot()===l.after)return step(undos,redos);
  let n=0; if(l.mode&&ST.mode.name===l.mode[1]){setMode(l.mode[0]);n++}
  for(const {k,o,v} of l.got)if(same(state[k],v)){if(o===undefined)delete state[k];else state[k]=structuredClone(o);n++}
  if(!n)return status('that change is gone already'); deselect(); applyUnit(state.units); schedule()}
function goBack(){const b=back; line=back=null; b.put(); act('back to '+b.name); renderLine()}
async function shut(){line=back=null; pointed=[]; renderLine(); refresh(); await fetch(api('/pointed'),{method:'DELETE'})}

// ---------- what only this page can do, done when the assistant asks (lamina3d/web/mcp.py _in_page). The library is this page's: it
// lists, opens a version and saves a new one, and never writes onto a version or deletes one. The materials and machines
// are its lists, the person's own among them, picked as the person picks them
let pick=null;                              // {material, machine}: main.js's own
function setUp({material,machine,thickness,why}){const ms=[...Object.keys(MATERIALS),...Object.keys(userMaterials())], ks=[...Object.keys(MACHINES),...Object.keys(userMachines())], cuts=(k,m)=>machineOf(k).cuts.includes(kind(m));
  const now=()=>`${state.thickness} mm ${state.material} on ${state.machine}`;
  if(!material&&!machine&&!thickness)return `now: ${now()}\nmaterials: ${ms.join(', ')}\nmachines: ${ks.map(k=>`${k} (${machineOf(k).name})`).join(', ')}`;
  if(material&&!ms.includes(material))throw new Error(`There is no material ${material}. The materials: ${ms.join(', ')}`);
  if(machine&&!ks.includes(machine))throw new Error(`There is no machine ${machine}. The machines: ${ks.join(', ')}`);
  if(material&&machine&&!cuts(machine,material))throw new Error(`${machineOf(machine).name} does not make parts of ${material}. These do: ${ks.filter(k=>cuts(k,material)).join(', ')}`);
  record(); const before=snapshot(), was=structuredClone(state);
  if(machine&&machine!==state.machine)pick.machine(machine); if(material&&material!==state.material)pick.material(material); if(thickness)state.thickness=thickness;
  const got=[...new Set(['material','machine',...Object.keys(state)])].filter(k=>k!=='material_kind'&&k!=='stock_kind'&&!same(state[k],was[k])).map(k=>({k,o:was[k],v:state[k]}));
  if(!got.length)return `nothing to change: it is ${now()} already`;
  line={got,why,before,after:snapshot()}; renderFields(); schedule(); return `you set up ${now()}: ${told(line)}`}
const still=async()=>{while(!idle())await new Promise(ok=>setTimeout(ok,100))};
const sliced=what=>{if(ST.failed){renderLine();throw new Error(`${what}, but it did not slice: ${ST.failed}. get_state still tells of the last result before it.`)}};
let doing=Promise.resolve(); const run=ask=>{doing=doing.then(()=>does(ask))};   // one after the other
async function does({id,do:what,name,rev,...set}){let text,error=false;
  try{await still(); const all=await lib.entries(), open=()=>`${state.project||modelName(ST.job)} v${state.rev||'1.0'}`;
    if(what==='open'){const p=all.find(p=>p.name===name), r=p&&(rev?p.revs.find(r=>r.rev===rev):p.revs.find(r=>!r.bad));
      if(!r||r.bad)throw new Error(!p?`There is no project ${name} in the library. library(action="list") gives the names.`:`${name} has no version ${rev} that can be opened. It has ${p.revs.filter(r=>!r.bad).map(r=>r.rev).join(', ')||'none'}.`);
      const from=state.project||modelName(ST.job), put=leave({job:ST.job}); await lib.openRevision(r.file); await still();
      back={name:from,to:ST.job,put}; line={said:`opened ${name} v${r.rev} from your library`,got:[]}; sliced(`${name} v${r.rev} is open in the page`); text=`you opened ${name} v${r.rev} from the library`}
    else if(what==='example'){const from=state.project||modelName(ST.job), put=leave({job:ST.job}); pick.example(name); await still();   // as the person picks it, with its machine's own fit and bed
      back={name:from,to:ST.job,put}; line={said:`opened the example ${nice(name)}`,got:[]}; sliced(`the example ${name} is open in the page`); text=`you opened the example ${name}`}
    else if(what==='save_version'){
      if(lib.inHand()&&!lib.unsaved())throw new Error(`Nothing changed since ${open()} was saved: there is nothing to save.`);
      if(name&&state.project&&name!==state.project)throw new Error(`This project is called ${state.project}, and is saved under that name: leave out \`name\`.`);
      if(name&&!state.project){state.project=name;syncProject();schedule()}
      const revs=lib.revsOf(state.project); if(revs.includes(state.rev||'1.0'))bump(false,revs);
      try{await lib.saveCurrent(()=>Promise.resolve('keep'))}catch(e){if(!e.saved)throw e}   // a name taken meanwhile: the next free version
      await still(); line={said:`saved ${open()} in your library`,got:[]}; text=`you saved ${open()} in the library`}
    else if(what==='set_up'){const had=line; text=setUp(set); if(line!==had){act('the assistant: '+told(line)); renderLine(); await still(); sliced('it is set in the page')}}
    else text=[`open now: ${open()}${lib.unsaved()?', with changes that are not saved':''}`,all.length?`${all.length} project${all.length>1?'s':''} in the library, versions newest first:`:'the library is empty',
      ...all.slice(0,200).map(p=>`${p.name}: ${p.revs.slice(0,20).map(r=>r.bad?'(cannot be read)':`${r.rev} (${r.saved.slice(0,10)})`).join(', ')}`),...(all.length>200?[`and ${all.length-200} more`]:[])].join('\n')
  }catch(e){error=true;text=e.message||String(e)}
  if(!error&&(what==='open'||what==='example'||what==='save_version')){act('the assistant: '+line.said);renderLine()}
  await fetch(api('/answer'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,text,error})}).catch(()=>{})}

// ---------- the box behind the top bar's button
const ago=s=>s<90?`${Math.round(s)} s`:s<5400?`${Math.round(s/60)} min`:`${Math.round(s/3600)} h`;
function syncBox(){const st=!ST.paired?'':seen===null?'waiting':'connected', say=!ST.paired?'○ not connected':seen===null?'◌ waiting for its first call':`● connected, last call ${ago(seen)} ago`;
  $('#as_mark').textContent={waiting:' …',connected:' ✓'}[st]||''; $('#as_short').textContent=st&&' '+st; $('#assist').title=`your AI assistant: ${say.slice(2)}`;
  $('#as_state').textContent=say; $('#as_cmd').hidden=!key; $('#as_go').hidden=!!key; $('#as_go').textContent=ST.paired?'new command':'connect an assistant'; $('#as_off').hidden=!ST.paired; $('#as_lost').hidden=!ST.paired||!!key;
  if(key){$('#as_code').textContent=key.command;$('#as_url').textContent=key.url;$('#as_head').textContent=`Authorization: Bearer ${key.token}`}
  const b=$('#as_brief'); if(b!==document.activeElement)b.value=state.brief||''}
function openBox(open){const box=$('#assistbox'); if(open===!box.hidden)return; if(!open){key=null;for(const i of ['code','url','head'])$('#as_'+i).textContent=''} box.hidden=!open; $('#assist').setAttribute('aria-expanded',open); syncBox(); if(!open)return;
  const r=$('#assist').getBoundingClientRect(); box.style.top=r.bottom+6+'px'; box.style.left=Math.max(10,Math.min(r.left,innerWidth-box.offsetWidth-10))+'px'}
async function connect(){const r=await fetch(api(),{method:'POST'}).catch(()=>null);
  if(!r?.ok)return status('the assistant could not be connected: the server did not answer','err');
  key=await r.json(); seen=null; pair(true); syncBox(); look()}
async function disconnect(){const r=await fetch(api(),{method:'DELETE'}).catch(()=>null); if(!r?.ok)return status('the server did not answer: the assistant is still connected','err'); pair(false)}
async function copy(b){const c=$('#as_code');
  try{await navigator.clipboard.writeText(c.textContent)}catch(e){getSelection().selectAllChildren(c);document.execCommand('copy')}   // a page over plain http on a LAN has no clipboard
  b.textContent='✓ copied'; setTimeout(()=>b.textContent='copy',2000)}
function pair(yes){ST.paired=yes; $('#tools [data-tool=assist]').hidden=!yes; $('#tools').hidden=!$$('#tools button').some(b=>b.dataset.tool&&!b.hidden);
  if(!yes){clearTimeout(timer);key=line=back=null;pointed=[];sel.clear();points=[];if(ST.tool==='assist')setTool('')}
  syncBox(); renderLine(); refresh()}

// ---------- parts and points: the mode of the 3D view and the sheets
// While the mode is on, a click on a part adds it or takes it out, Alt+click (a long press) puts a point on it and a click
// on a point takes that away, on the model and on the sheets. Off, no click comes here.
const pieces=()=>(ST.plan?.slices||[]).flatMap(s=>s.pieces.map(pc=>[s,pc])), find=l=>pieces().find(([,pc])=>pc.label===l);
const unfolded=()=>+$('#fold').value<1&&parts.children.some(m=>m.userData.fold);   // a half folded panel: no place on it is the model's
export function setAssistMode(m){$('#sheets').classList.toggle('assisting',m); if(m){deselect();if(unfolded()){$('#fold').value=1;applyFold()}} renderBar()}
function toggle(l){sel.delete(l)||sel.add(l);changed()}
function addPoint(xyz,part){if(points.length>49)return status('50 points is the most an assistant gets');
  points.push({name:'P'+(Math.max(0,...points.map(p=>+p.name.slice(1)))+1),xyz:xyz.map(v=>+v.toFixed(2)),part});changed()}
function dropPoint(name){points=points.filter(p=>p.name!==name);changed()}
const changed=()=>{sent=false;refresh()}, refresh=()=>{if(ST.plan&&!ST.partial)renderMarks();sheetMarks();renderBar()};   // early parts are not the plan's yet: the whole plan draws the marks (scene.js)
// a click in the 3D view, `held` by a long press: true when it was for the assistant
export function assistClick(ev,held){if(ST.tool!=='assist')return false;
  const r=renderer.domElement.getBoundingClientRect(), x=ev.clientX-r.left, y=ev.clientY-r.top, q=new THREE.Vector3();
  const near=marks.children.filter(o=>o.visible&&o.userData.pt).map(o=>{q.copy(o.position).project(camera);return [Math.hypot((q.x+1)/2*r.width-x,(1-q.y)/2*r.height-y),o.userData.pt]}).sort((a,b)=>a[0]-b[0])[0];
  if(near?.[0]<15){dropPoint(near[1]);return true}
  ray.setFromCamera(new THREE.Vector2(x/r.width*2-1,1-y/r.height*2),camera); const h=ray.intersectObjects(parts.children.filter(m=>m.visible&&m.userData.group!=='B'))[0]; if(!h)return true;
  if(!ev.altKey&&!held)toggle(h.object.userData.piece);
  else if(unfolded())status('fold the model up first: a point is a place on the folded model');
  else addPoint(h.point.sub(h.object.position).toArray(),h.object.userData.piece);   // exploded or not, the part's own place
  return true}
function sheetClick(ev,held){const dot=ev.target.closest('[data-pt]'), p=ev.target.closest('path[data-label]'), l=p?.dataset.label;
  if(dot)return dropPoint(dot.dataset.pt); if(!p)return; if(!ev.altKey&&!held)return toggle(l);
  const svg=p.ownerSVGElement, q=new DOMPoint(ev.clientX,ev.clientY).matrixTransform(svg.getScreenCTM().inverse()), at=toModel(l,q.x,svg.viewBox.baseVal.height-q.y);
  at?addPoint(at,l):status(`${l} is no flat part of the model: put the point on it in the 3D view`)}

// ---------- a place on the model and the same place on the sheet (render.py on_sheet is the twin of toSheet)
const turn=deg=>{const a=deg*Math.PI/180,c=Math.cos(a),s=Math.sin(a);return([x,y])=>[c*x-s*y,s*x+c*y]};
const inside=(r,x,y)=>{let c=false;for(let i=0,j=r.length-1;i<r.length;j=i++){const [a,b]=r[i],[d,e]=r[j];if((b>y)!==(e>y)&&x<(d-a)*(y-b)/(e-b)+a)c=!c}return c};
const toEdge=(r,x,y)=>Math.min(...r.map(([a,b],i)=>{const [c,d]=r[(i+1)%r.length],u=c-a,v=d-b,t=Math.max(0,Math.min(1,((x-a)*u+(y-b)*v)/(u*u+v*v||1)));return Math.hypot(a+t*u-x,b+t*v-y)}));
const away=(fc,x,y)=>Math.min(...fc.rings.map(([ext,...holes])=>inside(ext,x,y)&&!holes.some(h=>inside(h,x,y))?0:Math.min(...[ext,...holes].map(r=>toEdge(r,x,y)))));   // mm from the facet's material
const flat=pc=>pc.facets.length>1?pc.facets.filter(f=>f.net):pc.facets;   // the facets with a place in the part's outline
function on3d(facets,xyz){let best=null;for(const fc of facets){const q=V3(xyz).applyMatrix4(mat4(fc.M).invert()),off=away(fc,q.x,q.y)+Math.abs(q.z);if(!best||off<best.off)best={off,fc,x:q.x,y:q.y}}return best}
// how the part lies on its sheet: turned, then its outline's lowest corner at the place it was given
function nest(pc){const [i,px,py,rot]=pc.place,t=turn(rot),c=[1/0,1/0];
  for(const [ext] of pc.kerfed||pc.facets[0].rings)for(const q of ext){const p=t(q);c[0]=Math.min(c[0],p[0]);c[1]=Math.min(c[1],p[1])}
  return {sheet:i,on:q=>{const [x,y]=t(q);return [x-c[0]+px,y-c[1]+py]},off:([x,y])=>turn(-rot)([x+c[0]-px,y+c[1]-py])}}
function toSheet(l,xyz){const pc=find(l)?.[1],s=pc&&on3d(flat(pc),xyz); if(!s)return null;
  const [a,b,c,e,tx,ty]=s.fc.net||[1,0,0,1,0,0],n=nest(pc); return [n.sheet,...n.on([a*s.x+b*s.y+tx,c*s.x+e*s.y+ty])]}
function toModel(l,x,y){const [s,pc]=find(l)||[]; if(!pc)return null; const q=nest(pc).off([x,y]); let best=null;
  for(const fc of flat(pc)){const [a,b,c,e,tx,ty]=fc.net||[1,0,0,1,0,0],u=q[0]-tx,v=q[1]-ty,p=[a*u+c*v,b*u+e*v],d=away(fc,...p);if(!best||d<best.d)best={d,fc,p}}   // the net only turns or mirrors a facet: its transpose is the way back
  return best&&new THREE.Vector3(...best.p,(best.fc.t||s.thickness)/2).applyMatrix4(mat4(best.fc.M)).toArray()}
// the part a place is on now: the one it was put on while it still is there, else the nearest within the sheet's thickness
function partAt(xyz,was){let best=null;for(const [s,pc] of pieces()){const off=on3d(pc.facets,xyz)?.off;if(off<=s.thickness/2+1&&(pc.label===was||!best||off<best.off&&best.l!==was))best={off,l:pc.label}}return best?.l||null}

// ---------- the marks, never colour alone: yours are hatched and dashed with a name tag, the assistant's hatched the
// other way and dotted; your points have a whole ring, its points (A1, A2…) a dashed one
export const marks=new THREE.Group(); const HATCH=dir=>`void main(){gl_FragColor=vec4(${dir>0?'.90,.62,.0':'.34,.71,.91'},mod(gl_FragCoord.x${dir>0?'+':'-'}gl_FragCoord.y,12.0)<6.0?0.9:0.25);}`;
const hatch=[1,-1].map(d=>new THREE.ShaderMaterial({transparent:true,side:THREE.DoubleSide,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-1,polygonOffsetUnits:-1,
  vertexShader:'void main(){gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.0);}',fragmentShader:HATCH(d)}));
function sprite(w,h,paint){const c=document.createElement('canvas'),k=3;c.width=w*k;c.height=h*k;const g=c.getContext('2d');g.scale(k,k);g.textAlign='center';g.textBaseline='middle';paint(g);
  const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;const s=new THREE.Sprite(new THREE.SpriteMaterial({map:t,depthTest:false,transparent:true})),v=new THREE.Vector3();s.renderOrder=11;s.frustumCulled=false;
  s.onBeforeRender=(r,_,cam)=>{const u=mmPerPx(-v.copy(s.position).applyMatrix4(cam.matrixWorldInverse).z,r.domElement.clientHeight);s.scale.set(w*u,h*u,1);s.updateMatrixWorld()};   // the same size on the screen from any distance
  return s}
const disc=(name,its)=>sprite(34,34,g=>{g.beginPath();g.arc(17,17,16,0,7);g.fillStyle='#fff';g.fill();g.beginPath();g.arc(17,17,13.5,0,7);g.lineWidth=3;g.strokeStyle='#000';g.setLineDash(its?[6.5,4.1]:[]);g.stroke();g.fillStyle='#000';g.font='bold 12px system-ui,sans-serif';g.fillText(name,17,17.5)});
const FONT='bold 12px system-ui,sans-serif';
const tag=name=>{const g=document.createElement('canvas').getContext('2d');g.font=FONT;const w=Math.ceil(g.measureText(name).width)+14;
  return sprite(w,20,g=>{g.beginPath();g.roundRect(1,1,w-2,18,4);g.fillStyle='#E69F00';g.fill();g.lineWidth=1.5;g.strokeStyle='#000';g.stroke();g.fillStyle='#000';g.font=FONT;g.fillText(name,w/2,10.5)})};
const mesh=l=>!ST.partial&&parts.children.find(m=>m.userData.piece===l);
function middle(m){const p=m.geometry.attributes.position,c=m.geometry.boundingBox||(m.geometry.computeBoundingBox(),m.geometry.boundingBox),C=c.getCenter(new THREE.Vector3()),q=new THREE.Vector3();let best=C,d=1/0;   // its box's middle, or the part's own point nearest that: a ring has nothing in the middle
  const [s,pc]=find(m.userData.piece); if(on3d(pc.facets,C.toArray()).off<s.thickness)return C;
  for(let i=0;i<p.count;i++){const e=q.fromBufferAttribute(p,i).distanceToSquared(C);if(e<d){d=e;best=q.clone()}}return best}
export function renderMarks(){   // after a plan is drawn and after each change: what still is on this model
  if(job!==ST.job){job=ST.job;sel.clear();points=[];sent=false;line=null;if(back&&ST.job!==back.to)back=null;renderLine()}
  const all=new Set(pieces().map(([,pc])=>pc.label)); for(const l of sel)if(!all.has(l))sel.delete(l); for(const p of points)p.part=partAt(p.xyz,p.part);
  for(const o of marks.children)if(o.isSprite){o.material.map.dispose();o.material.dispose()} marks.clear();
  const put=(o,at,of,pt)=>{o.userData={at,of,pt};marks.add(o)}, shade=(l,k)=>{const m=mesh(l);if(m){const o=new THREE.Mesh(m.geometry,hatch[k]);o.renderOrder=2;put(o,new THREE.Vector3(),m)}return m};
  for(const l of sel){const m=shade(l,0);if(m){const t=tag(l);t.center.set(.5,-.3);t.renderOrder=10;put(t,middle(m),m)}}   // over its spot, so a point there is seen
  for(const p of points)put(disc(p.name),V3(p.xyz),mesh(p.part),p.name);
  for(const a of pointed){const m=a.parts.map(l=>shade(l,1)).find(Boolean);if(a.xyz||m)put(disc(a.name,true),a.xyz?V3(a.xyz):middle(m),a.xyz?mesh(partAt(a.xyz)):m)}
  showMarks()}
export function showMarks(){const half=unfolded(); marks.visible=!ST.partial&&!ST.recording;   // a mark rides with its part, exploded, and is hidden with it
  for(const o of marks.children){const {at,of}=o.userData;o.position.copy(at);if(of)o.position.add(of.position);o.visible=(!of||of.visible)&&!(half&&o.isSprite)} ST.dirty=true}
export function sheetMarks(){for(const g of $$('#sheets g.assist'))g.remove(); if(!sel.size&&!points.length&&!pointed.length)return;
  const svgs=$$('#sheets svg'), px=svgs.map(s=>s.viewBox.baseVal.width/s.clientWidth), out=svgs.map(()=>''), H=svgs.map(s=>s.viewBox.baseVal.height);
  const rim=(l,c)=>svgs.forEach((s,i)=>{for(const p of s.querySelectorAll('g.OUTER path[data-label]'))if(p.dataset.label===l)out[i]+=`<path class="${c}" d="${p.getAttribute('d')}"/>`});
  const dot=(name,at,its)=>{if(!at||!isFinite(px[at[0]]))return;const [i,x,y]=at,u=px[i];out[i]+=`<g class="pt${its?' its':''}" ${its?'':`data-pt="${name}"`} transform="translate(${x},${H[i]-y}) scale(${u})"><circle r="16" class="bg"/><circle r="13.5"/><text y="4">${esc(name)}</text></g>`};
  for(const l of sel)rim(l,'mine'); for(const a of pointed)for(const l of a.parts)rim(l,'its');
  for(const p of points)dot(p.name,p.part&&toSheet(p.part,p.xyz)); for(const a of pointed){const m=mesh(a.parts[0]),xyz=a.xyz||m&&middle(m).toArray(),l=a.xyz?partAt(a.xyz):a.parts[0];dot(a.name,l&&xyz&&toSheet(l,xyz),true)}
  svgs.forEach((s,i)=>out[i]&&s.insertAdjacentHTML('beforeend',`<g class="assist">${out[i]}</g>`))}

// ---------- the send bar, under the 3D view (and over the sheets when they are alone)
function renderBar(){const m=ST.tool==='assist', n=points.length, any=sel.size||n, list=[...sel];
  $('#assistbar').hidden=!ST.paired||!(m||any||$('#viewmode').value==='only2d'); $('#as_mode').setAttribute('aria-pressed',m);
  for(const e of $$('#assistbar .with'))e.hidden=!(m||any);
  $('#as_what').textContent=any?[list.length&&`${list.slice(0,5).join(', ')}${list.length>5?` and ${list.length-5} more`:''} selected`,n&&`${n} point${n>1?'s':''}`].filter(Boolean).join(' · '):'click a part to select it · Alt+click (or a long press) puts a point';
  $('#as_send').disabled=!any&&!$('#as_note').value.trim(); $('#as_clear').disabled=!any&&!$('#as_note').value&&!sent; $('#as_sent').hidden=!sent}
async function post(body){const r=await fetch(api('/sent'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).catch(()=>null);
  if(!r?.ok)status('that could not be sent to the assistant','err'); return !!r?.ok}
async function send(){if($('#as_send').disabled)return; sent=await post({parts:[...sel],points,note:$('#as_note').value.trim()}); renderBar()}
async function clear(){const told=sent; sel.clear();points=[];$('#as_note').value='';changed(); if(told)await post({})}   // what was sent goes with it

export const assistNow=()=>({paired:ST.paired,base,sel:[...sel],points,pointed,marks:marks.children,toSheet,toModel});   // for the tests
export function initAssistant(picks){pick=picks;
  scene.add(marks); const does={box:()=>openBox($('#assistbox').hidden),close:()=>openBox(false),connect,copy,off:disconnect,undo:undoLine,back:goBack,shut,send,clear,mode:()=>setTool(ST.tool==='assist'?'':'assist')};
  document.addEventListener('click',e=>{const b=e.target.closest('[data-assist]');if(b)does[b.dataset.assist](b)});
  $('#assistbox').addEventListener('keydown',e=>{if(e.key==='Escape'){openBox(false);$('#assist').focus()}});
  $('#as_brief').onchange=e=>{state.brief=e.target.value.trim();schedule();lib.changed()}; lib.onChange(()=>{if(on)syncBox()});
  $('#as_note').oninput=()=>{sent=false;renderBar()}; $('#as_note').onkeydown=e=>{if(e.key==='Enter')send()};
  $('#viewmode').addEventListener('change',renderBar); new ResizeObserver(sheetMarks).observe($('#sheets'));
  document.addEventListener('visibilitychange',()=>{if(!document.hidden&&ST.paired)look()});   // behind another tab a browser slows the looking down to once a minute
  let down=null; $('#sheets').addEventListener('pointerdown',e=>{down=e.button===0&&ST.tool==='assist'?e:null});
  $('#sheets').addEventListener('pointerup',e=>{const d=down;down=null;if(d&&Math.hypot(e.clientX-d.clientX,e.clientY-d.clientY)<=10)sheetClick(e,longPress(d,e))});
  $('#sheets').addEventListener('contextmenu',e=>{if(down&&down.pointerType!=='mouse')e.preventDefault()})}   // a long press is a point, not the browser's menu
export const longPress=(d,e)=>e.pointerType==='touch'&&e.timeStamp-d.timeStamp>450;
// the server has MCP (api/project says so): the button shows, and one question tells whether an assistant is paired with
// this tab already. `sess`: the session the form was made from
export async function startAssistant(sess){on=true; base={rev:sess.rev||0,mode:sess.mode,params:sess.params||{},job:sess.job}; $('#assist').hidden=false;
  const n=await fetch(`${api()}&rev=${base.rev}`).then(r=>r.ok?r.json():null).catch(()=>null);
  if(n?.paired){seen=n.seen; if(n.ask)run(n.ask); if(n.sent.job){const s=n.sent;job=s.job;sel=new Set(s.parts);points=s.points;$('#as_note').value=s.note;sent=!!(s.parts.length||s.points.length||s.note)}   // a page loaded again: what the assistant has is what shows here
    pair(true);timer=setTimeout(look,EVERY)} else syncBox()}
