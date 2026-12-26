// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
import * as THREE from 'three';
import {OrbitControls} from '../vendor/OrbitControls.js';
import {STLLoader} from '../vendor/STLLoader.js';
import {state, ST} from './state.js';
import {COLORS, LOOKS, PLANE_IDX, STRIPED} from './catalog.js';
import {$, status, ls, lsSet} from './util.js';
import {highlight, deselect, drawGizmo, chosen} from './edit3d.js';
import {matOf, kind} from './presets.js';
import {renderSeams, showSeamLines} from './seams.js';
import {renderFaces, showFaces, hatched} from './faces.js';
import {marks, renderMarks, showMarks} from './assistant.js';
export {hatched};

// ---------------------------------------------------------------- 3D view
export const view=$('#v3d'), renderer=new THREE.WebGLRenderer({antialias:true}); renderer.setPixelRatio(devicePixelRatio); view.appendChild(renderer.domElement);
export const scene=new THREE.Scene(); scene.background=new THREE.Color(0x141517);
// Two cameras, one in use (`camera`, a live binding): the perspective one, or an orthographic one that frames what the
// perspective one would at the target's distance and zooms by its frustum, as OrbitControls does for it. It has a fov
// and an aspect too, for the code that sizes things on the screen from them.
const persp=new THREE.PerspectiveCamera(40,1,1,100000), ortho=new THREE.OrthographicCamera(-1,1,1,-1,1,100000), HALF=500;   // HALF: the frustum's half height at zoom 1
export let camera=persp; camera.position.set(300,-400,250); camera.up.set(0,0,1); ortho.up.set(0,0,1); ortho.fov=persp.fov;
const zoomAt=d=>HALF/(d*Math.tan(persp.fov*Math.PI/360));   // the zoom that shows what the perspective camera shows at distance d
export const mmPerPx=(dist,h)=>(camera.isOrthographicCamera?2*HALF/camera.zoom:2*dist*Math.tan(camera.fov*Math.PI/360))/h;   // the length one pixel covers at a point `dist` in front of the camera
export const controls=new OrbitControls(camera,renderer.domElement); controls.enableDamping=true;
controls.zoomToCursor=true;   // the wheel zooms toward what is under the pointer, as a CAD program does, not into the model's middle
// One wheel event is one notch at most. A free-spinning wheel, a touchpad fling or Windows' "lines per notch" sends
// deltas of a thousand and more: five of them put the camera 1.5 mm from the model's centre, inside it and past the
// clipping plane, a hundred notches from the way back (reported). Firefox counts in lines: made pixels first.
view.addEventListener('wheel',e=>{if(e.target!==renderer.domElement||e.lamina)return;
  const px=e.deltaY*[1,33,800][e.deltaMode],y=Math.max(-100,Math.min(100,px)); if(y===e.deltaY)return;
  e.stopPropagation();e.preventDefault();
  const w=new WheelEvent('wheel',{deltaY:y,clientX:e.clientX,clientY:e.clientY,ctrlKey:e.ctrlKey,metaKey:e.metaKey,shiftKey:e.shiftKey,bubbles:true,cancelable:true});
  w.lamina=true;renderer.domElement.dispatchEvent(w)},{capture:true,passive:false});
export const hemi=new THREE.HemisphereLight(0xffffff,0x334455,1.1); scene.add(hemi); export const dl=new THREE.DirectionalLight(0xffffff,1.2); dl.position.set(1,-1,2); scene.add(dl);
export const parts=new THREE.Group(), ghost=new THREE.Group(), guides=new THREE.Group(), gizmo=new THREE.Group(), axes=new THREE.Group(), rings=new THREE.Group(); scene.add(parts,ghost,guides,gizmo,axes,rings);
rings.visible=true;   // turn rings belong to the Model tab; showTab() hides them elsewhere
export const ray=new THREE.Raycaster(); export let ghostUrl=null;
export const V3=a=>new THREE.Vector3(a[0],a[1],a[2]);
function resize(w=view.clientWidth,h=view.clientHeight){renderer.setSize(w,h,false);persp.aspect=ortho.aspect=w/h;ortho.left=-HALF*ortho.aspect;ortho.right=HALF*ortho.aspect;ortho.top=HALF;ortho.bottom=-HALF;persp.updateProjectionMatrix();ortho.updateProjectionMatrix();ST.dirty=true}
new ResizeObserver(()=>ST.recording||resize()).observe(view); resize();   // a window resized while a video records keeps the video Full HD
let orbited=false; controls.addEventListener('change',()=>orbited=true);   // the camera alone: the lamp's shadows stay as they are
// view cube: a small cube in the corner that turns with the camera; click a face for a flat view (top, front, right …)
const CUBE={size:92,pad:10}, cubeScene=new THREE.Scene(), cubeCam=new THREE.PerspectiveCamera(32,1,0.1,20), cubeRoot=new THREE.Group(); cubeCam.position.set(0,0,5.2); cubeScene.add(cubeRoot);
function faceTex(text){const c=document.createElement('canvas');c.width=c.height=128;const g=c.getContext('2d');g.fillStyle='#2a2c33';g.fillRect(0,0,128,128);g.strokeStyle='#62656f';g.lineWidth=5;g.strokeRect(3,3,122,122);
  g.fillStyle='#e6e6e3';g.font='bold 24px system-ui,sans-serif';g.textAlign='center';g.textBaseline='middle';g.fillText(text,64,66);const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;return t}
// each face: outward normal, which world direction reads as "up" on it (z for the sides, y from above and below), and the
// camera direction for its flat view — tilted a hair toward that up so the orbit never degenerates on top / bottom
for(const [name,n,up,dir] of [['TOP',[0,0,1],[0,1,0],[0,-1e-3,1]],['BOTTOM',[0,0,-1],[0,1,0],[0,1e-3,-1]],['FRONT',[0,-1,0],[0,0,1],[0,-1,0]],['BACK',[0,1,0],[0,0,1],[0,1,0]],['RIGHT',[1,0,0],[0,0,1],[1,0,0]],['LEFT',[-1,0,0],[0,0,1],[-1,0,0]]]){
  const f=new THREE.Mesh(new THREE.PlaneGeometry(1.7,1.7),new THREE.MeshBasicMaterial({map:faceTex(name)})),N=V3(n),U=V3(up);
  f.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(U.clone().cross(N),U,N));f.position.copy(N).multiplyScalar(0.85);f.userData.dir=dir;cubeRoot.add(f)}
cubeRoot.add(new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(1.7,1.7,1.7)),new THREE.LineBasicMaterial({color:0x9a9ba3})));
const cubeRect=()=>({x:view.clientWidth-CUBE.size-CUBE.pad,y:CUBE.pad,s:CUBE.size});   // viewport coordinates, y from the bottom
function drawCube(){const z=renderer.getSize(new THREE.Vector2()),r={...cubeRect(),x:z.x-CUBE.size-CUBE.pad};   // the drawing buffer's corner, which is the screen's but while a video is recorded
  cubeRoot.quaternion.copy(camera.quaternion).invert();renderer.clearDepth();renderer.setScissorTest(true);renderer.setViewport(r.x,r.y,r.s,r.s);renderer.setScissor(r.x,r.y,r.s,r.s);
  renderer.render(cubeScene,cubeCam);renderer.setScissorTest(false);renderer.setViewport(0,0,z.x,z.y)}
export function cubeHit(ev){const b=renderer.domElement.getBoundingClientRect(),r=cubeRect(),x=ev.clientX-b.left-r.x,y=(b.bottom-ev.clientY)-r.y;if(x<0||y<0||x>r.s||y>r.s)return null;
  ray.setFromCamera(new THREE.Vector2(x/r.s*2-1,y/r.s*2-1),cubeCam);const h=ray.intersectObjects(cubeRoot.children.filter(o=>o.isMesh));return h.length?h[0].object.userData.dir:null}
export function viewFrom(dir){ // swing the camera round to look along -dir at the current target, keeping its distance
  const t=controls.target.clone(),d=camera.position.distanceTo(t),from=camera.position.clone(),to=t.clone().addScaledVector(V3(dir).normalize(),d),t0=performance.now();
  (function step(){const k=Math.min(1,(performance.now()-t0)/220),s=k*k*(3-2*k);camera.position.lerpVectors(from,to,s).sub(t).setLength(d).add(t);camera.lookAt(t);controls.update();ST.dirty=true;if(k<1)requestAnimationFrame(step)})()}
// Render only when something changed. The orbit's damping is a step per frame (5 % of what is left of the drag), so at
// a few frames a second — a model of hundreds of parts on a laptop, a headless CI browser — the view lagged the drag
// by seconds and glided on long after it: "rotating the model is difficult" (reported from a Mac). Steps per time
// instead: a slow frame takes as many as the frames it stood for, ten at most
let lastFrame=performance.now();
(function loop(t=lastFrame){requestAnimationFrame(loop);const n=Math.max(1,Math.min(10,Math.round((t-lastFrame)/16.7)));lastFrame=t;let moved=false;for(let i=0;i<n;i++)moved=controls.update()||moved;
  if(moved||orbited||ST.dirty){renderer.shadowMap.needsUpdate=ST.dirty;renderer.render(scene,camera);drawCube();ST.dirty=orbited=false}})();
export function mat4(M){return new THREE.Matrix4().set(...M[0],...M[1],...M[2],...M[3])}
function shape(rings){const s=new THREE.Shape(rings[0].map(([x,y])=>new THREE.Vector2(x,y)));for(const h of rings.slice(1))s.holes.push(new THREE.Path(h.map(([x,y])=>new THREE.Vector2(x,y))));return s}
const ONE=0xc8c8c2;   // the one colour of every slice, a light neutral; with it no stripes and no lightness step
export function applyLook(){const k=$('#look').value,op=+$('#opacity').value,stock=Object.fromEntries((ST.plan?.slices||[]).filter(s=>s.stock).map(s=>[s.label,s.stock]));for(const m of parts.children){if(m.userData.group==='B')continue;   // a lobe boundary is a guide, not material: it keeps its own look
  const one=$('#onecolour').checked,own=!one&&stock[m.userData.slice],   // a slice of another material looks like that material in every look
    [c,r,me]=own?LOOKS[kind(own)]||LOOKS[matOf(own).look]:k==='group'?[one?ONE:COLORS[m.userData.group]||0xaaaaaa,.7,.05]:LOOKS[k],col=m.material.color.set(m.userData.bad?0xff5555:c);m.material.roughness=r;m.material.metalness=me;
  // a material look gives every part one colour: the striped family moves .3 in lightness away from it (lighter on a
  // dark look, darker on a light one), so it differs even on a cut edge seen end-on, where no stripe shows
  if(k!=='group'&&!one&&!own&&!m.userData.bad&&STRIPED.includes(m.userData.group)){const h={};col.getHSL(h,THREE.SRGBColorSpace);col.setHSL(h.h,h.s,h.l>.5?h.l-.3:h.l+.3,THREE.SRGBColorSpace)}
  const map=one?null:stripesOf(m.userData.group);if(m.material.map!==map){m.material.map=map;m.material.needsUpdate=true}   // one colour: the stripes go too
  const tr=m.userData.group==='F'&&op<1;m.material.transparent=tr;m.material.opacity=tr?op:1;m.material.depthWrite=!tr}ST.dirty=true}
// rotation rings (OrcaSlicer-style): drag a ring to turn the whole model about that axis
function renderRings(plan){
  rings.clear();
  const L=Math.max(...plan.bbox)*0.62;
  for(const [i,col] of [[0,0xff5c5c],[1,0x5cff7a],[2,0x5c9cff]]){const r=new THREE.Mesh(new THREE.TorusGeometry(L,L*0.012,8,96),new THREE.MeshBasicMaterial({color:col,transparent:true,opacity:.55,depthTest:false}));
    if(i===0)r.rotation.y=Math.PI/2;else if(i===1)r.rotation.x=Math.PI/2; r.userData.ring=i;r.renderOrder=9;rings.add(r)}
}
function label3d(text,color,mid){const c=document.createElement('canvas');c.width=64;c.height=32;const g=c.getContext('2d');g.font='bold 26px sans-serif';g.fillStyle=color;g.textAlign=mid?'center':'left';g.fillText(text,mid?32:6,26);const s=new THREE.Sprite(new THREE.SpriteMaterial({map:new THREE.CanvasTexture(c),depthTest:false}));return s}
function renderAxes(plan){ // world axes at the model's corner with X/Y/Z labels + dowel rods (stacked)
  axes.clear(); const L=Math.max(...plan.bbox)*0.6, o=new THREE.Vector3(-plan.bbox[0]/2,-plan.bbox[1]/2,-plan.bbox[2]/2).multiplyScalar(1.15);
  for(const [i,col,name] of [[0,0xff5c5c,'X'],[1,0x5cff7a,'Y'],[2,0x5c9cff,'Z']]){const dir=new THREE.Vector3(i===0?1:0,i===1?1:0,i===2?1:0);
    axes.add(new THREE.ArrowHelper(dir,o,L,col,L*.12,L*.06));const s=label3d(name,'#'+col.toString(16).padStart(6,'0'));s.position.copy(o).addScaledVector(dir,L*1.12);s.scale.set(L*.16,L*.08,1);axes.add(s)}
  // a rod is its hole's own section (round, square, hexagon, cross, slot) swept from end to end, turned as its slice is
  const rod=(A,z,x,sec,len,color)=>{const m=new THREE.Mesh(new THREE.ExtrudeGeometry(new THREE.Shape(sec.map(([u,v])=>new THREE.Vector2(u,v))),{depth:len,bevelEnabled:false}),new THREE.MeshStandardMaterial({color,roughness:.6}));
    m.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(x,z.clone().cross(x),z));m.position.copy(A);axes.add(m)};
  for(const [a,b,,sec,xa] of plan.rods||[]){const A=V3(a),z=V3(b).sub(A),len=z.length();rod(A,z.normalize(),V3(xa),sec,len,0xc8b48a)}
  // a printed standoff: a pin into each layer (a flush one where the hole is its own), and the body that keeps the two apart
  const so=plan.standoffs, pin=f=>f?so.flush:so.pin;
  for(const e of so?.items||[]){const A=V3(e.at),z=V3(e.z),x=V3(e.x),at=d=>A.clone().addScaledVector(z,d);
    rod(at(-e.pins[0]),z,x,pin(e.flush[0]),e.pins[0],0xe8e8ee); rod(at(e.gap),z,x,pin(e.flush[1]),e.pins[1],0xe8e8ee); if(e.gap>0)rod(A,z,x,so.body,e.gap,0xe8e8ee)}
  // where a connector that was asked for found no room (the warning says how many): a crossed ring, seen through the parts
  for(const q of plan.left_out||[]){const s=label3d('⊗','#f5b642',true);s.position.copy(V3(q));s.scale.set(L*.2,L*.1,1);s.renderOrder=10;axes.add(s)}
  renderRings(plan);
}
export function placeRod(rod,A,B){rod.position.copy(A).lerp(B,.5);rod.scale.set(1,Math.max(A.distanceTo(B),1e-3),1);rod.quaternion.setFromUnitVectors(new THREE.Vector3(0,1,0),B.clone().sub(A).normalize())}
function renderGuides(plan){
  guides.clear(); renderAxes(plan);
  // the curve and its control points run through the middle of the model, so they draw on top of it (like the gizmo):
  // otherwise the ribs hide the very thing alt-click edits
  const onTop=o=>{o.material.depthTest=false;o.renderOrder=2;return o};
  // radial's fan axes where they pass through the model, curve's branches — a rod you can drag whole, a handle at each end. The
  // plan sends the axes it actually used, so the single default one can be taken hold of before `axes` has ever
  // been filled in
  const hr=Math.max(...plan.bbox)*0.014+1;
  (plan.axes3d||[]).forEach((seg,i)=>{
    const A=V3(seg[0]),B=V3(seg[1]);
    const rod=onTop(new THREE.Mesh(new THREE.CylinderGeometry(hr*.35,hr*.35,1,8),new THREE.MeshBasicMaterial({color:0x4fd1ff,transparent:true,opacity:.8})));
    rod.userData.axline=i; placeRod(rod,A,B); guides.add(rod);
    for(const [e,P] of [[0,A],[1,B]]){
      const s=onTop(new THREE.Mesh(new THREE.SphereGeometry(hr,12,8),new THREE.MeshBasicMaterial({color:0x4fd1ff})));
      s.userData.ax={i,e}; s.position.copy(P); guides.add(s);
    }
  });
  if(!plan.curve3d)return;
  guides.add(onTop(new THREE.Line(new THREE.BufferGeometry().setFromPoints(plan.curve3d.map(V3)),new THREE.LineBasicMaterial({color:0xff9a3c}))));
  const idx=PLANE_IDX[state.plane||'xz'], mid=V3(plan.mid), r=Math.max(...plan.bbox)*0.012+1;
  const wi=3-idx[0]-idx[1];   // the plane's normal axis: the point sits where the body's centre is across the plane
  (plan.curve_pts||[]).forEach(([u,v,w=0],i)=>{const s=onTop(new THREE.Mesh(new THREE.SphereGeometry(r*1.5,12,8),new THREE.MeshBasicMaterial({color:0x4f8cff})));s.userData.cp=i;   // a handle: drag it in the curve's plane
    s.position.copy(mid).addScaledVector(V3(plan.axes[idx[0]]),u).addScaledVector(V3(plan.axes[idx[1]]),v).addScaledVector(V3(plan.axes[wi]),w);guides.add(s)})
}
// Diagonal stripes on the second family of a technique (STRIPED): two families differ by pattern, not only by colour
// (the owner is colour-blind, and the old red rings between green half-slices were one colour to him). On the faces'
// own mm coordinates, about 20 stripes across the model whatever its size, so they read at the library's 320 × 240
// too. sRGB, so the band is the dark it is drawn as (read as linear it came out a light grey). The band lattice has a
// third family (Z): its stripes run the other way, as X and Z differ by hue only (and not at all under a material look)
const stripes=turn=>{const c=document.createElement('canvas');c.width=c.height=16;const g=c.getContext('2d');g.fillStyle='#fff';g.fillRect(0,0,16,16);g.fillStyle='#555';g.fillRect(0,0,16,8);
  const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;t.wrapS=t.wrapT=THREE.RepeatWrapping;t.rotation=turn;return t};
const STRIPES=stripes(Math.PI/4), ACROSS=stripes(-Math.PI/4), stripesOf=g=>g==='Z'?ACROSS:STRIPED.includes(g)?STRIPES:null;
// The light (a lamp inside the model, a spot beside it: js/light.js) is set again when the parts move or change.
// The paper of the panes that close a folded panel's windows: one look for them all (js/light.js gives it its colour and its glow)
export const paper=new THREE.MeshLambertMaterial({color:0xfff1d0});
// The window a paper part goes in, hatched on its pane (null: none). Its pane's triangles are drawn in the second material
export function markPane(label){for(const m of parts.children){const p=m.userData.pane;if(!p)continue;p.geometry.clearGroups();
  p.userData.ranges.forEach(([o,n],j)=>p.geometry.addGroup(o,n,label&&p.userData.labels[j]===label?1:0))}ST.dirty=true}
// `plan`: what to draw, ST.plan unless it is a slice's parts before they are nested (`partial`, from slice.js). Then
// only the scene is the new slice's: ST.plan, which the report, the sheets and every tool read, is still the last
// whole plan, so picking is off (ST.partial: edit3d.js) and the selection's handles, the seams and the faces wait for
// it. Without a plan (the first slice failed after its parts were drawn) the scene goes back to the model alone.
// Each solid is built once: a slice draws its parts early (before nesting), then again with the whole plan, and a re-slice
// that moves only the sheets draws the same parts again. Earcut and the extrusion are what costs, so a solid whose rings,
// depth, offset and frame are the same as one drawn by the render before is that one (mergeGeos copies it, nothing edits it).
let extrudedBefore=new Map(), extrudeKept=new Map();
function extruded(rings,depth,z,M){
  const key=JSON.stringify([rings,depth,z,M]); let g=extrudedBefore.get(key)||extrudeKept.get(key);
  if(!g){g=new THREE.ExtrudeGeometry(shape(rings),{depth,bevelEnabled:false});g.translate(0,0,z);g.applyMatrix4(mat4(M))}
  extrudeKept.set(key,g); return g}
export function render3D(modelUrl,plan=ST.plan){
  parts.clear(); extrudeKept=new Map(); ST.partial=!!plan?.partial;
  if(!plan){guides.clear();axes.clear();rings.clear();ST.dirty=true;return}
  let i=0; for(const t of [STRIPES,ACROSS])t.repeat.setScalar(20/Math.max(...plan.bbox));
  for(const s of plan.slices)for(const pc of s.pieces){
    const geos=[],own=[],panes=[],pown=[],plab=[];   // own: the facet each solid was extruded from, for the fold slider (pown: each pane's; plab: its paper part)
    pc.facets.forEach((fc,fi)=>{for(const r of fc.rings){
      // a printed panel's face is drawn as it is exported: in layers, each set in from its grooved edges by what the V takes at that height
      const t=fc.t||s.thickness,n=fc.bevel?6:1,skin=plan.params.hinge||0;   // fc.t: a thin printed tab
      for(let j=0;j<n;j++){const z=-t/2+(j+.5)*t/n;let ext=r[0];
        for(const [x0,y0,x1,y1,w,side] of fc.bevel||[]){const d=w*Math.min(1,Math.max(0,(side>0?t/2-skin-z:z+t/2-skin)/(t-skin)));if(d>1e-6)ext=clipEdge(ext,x0,y0,x1,y1,d)}
        if(ext.length<3)continue;
        geos.push(extruded([ext,...r.slice(1)],t/n,-t/2+j*t/n,fc.M));own.push(fi)}}
      // the pane over its window (fc.paper: rings in the facet's frame, t, z = its outer face from the facet's): a solid of
      // its own, in paper, that folds with its facet
      for(const r of fc.paper?.rings||[]){const T=s.thickness;panes.push(extruded(r,fc.paper.t,T/2+fc.paper.z-fc.paper.t,fc.M));pown.push(fi);plab.push(fc.paper.part||null)}});
    if(!geos.length)continue;
    const m=new THREE.Mesh(mergeGeos(geos),new THREE.MeshStandardMaterial({color:COLORS[s.group]||0xaaaaaa,roughness:.7,metalness:.05,map:stripesOf(s.group)}));
    m.userData={slice:s.label,piece:pc.label,group:s.group,i:i++,origin:new THREE.Vector3(s.M[0][3],s.M[1][3],s.M[2][3]),normal:new THREE.Vector3(s.M[0][2],s.M[1][2],s.M[2][2]),bad:s.errors.length>0};
    // a part with errors is red and netted with dark lines (the ✗ of the results list): red alone is lost on a colour-blind
    // eye. The net shares the part's geometry, so it folds with it; it takes no clicks, the part does; the faces sit a
    // step back in depth so the net never fights them
    if(m.userData.bad){const net=new THREE.Mesh(m.geometry,new THREE.MeshBasicMaterial({color:0x111111,wireframe:true}));net.raycast=()=>{};m.add(net);
      Object.assign(m.material,{polygonOffset:true,polygonOffsetFactor:1,polygonOffsetUnits:1})}
    // a folded panel: where each facet's vertices are, to swing them about their fold lines
    const folds=(geo,gs,of)=>{let o=0;return {base:geo.attributes.position.array.slice(),ranges:gs.map((g,j)=>{const n=g.index?g.index.count:g.attributes.position.count,r=[o,n,of[j]];o+=n;return r})}};
    if(pc.facets.some(f=>f.hinge))m.userData.fold={...folds(m.geometry,geos,own),hinges:pc.facets.map(f=>f.hinge||null)};
    // the panes of the panel: one mesh in the paper's look, that moves, shows and folds with the panel; a click goes through to the panel
    if(panes.length){const p=new THREE.Mesh(mergeGeos(panes),[paper,hatched]);p.raycast=()=>{};p.userData={...folds(p.geometry,panes,pown),labels:plab};p.userData.ranges.forEach(([o,n])=>p.geometry.addGroup(o,n,0));m.add(p);m.userData.pane=p}
    parts.add(m);
  }
  // the plane between two lobes, or at a branch's joint, is a part too — translucent, outside the build order (i = -1 keeps it on every
  // step) — so the one select / arrow / shift / ctrl-drag and the sliders move and tilt it, and the plan's per-slice
  // offset / tilt / roll carry the edit under its label
  for(const b of plan.bounds3d||[]){
    // Into the geometry, exactly like the slices above — never onto the mesh. Everything that moves a part (the
    // gizmo, the sliders, the live preview) starts by clearing the mesh's own position and rotation, because for a
    // slice those hold nothing but the explode offset. A lobe plane that kept its frame there lost it at the first
    // drag: it snapped to the middle of the model, flat, and came back only when the re-slice rebuilt it.
    const g=new THREE.PlaneGeometry(b.size,b.size); g.applyMatrix4(mat4(b.M));
    const m=new THREE.Mesh(g,new THREE.MeshStandardMaterial({color:COLORS.B,transparent:true,opacity:.22,depthWrite:false,side:THREE.DoubleSide,roughness:.9}));
    m.renderOrder=1;
    m.userData={slice:b.label,piece:b.label,group:'B',i:-1,origin:new THREE.Vector3(b.M[0][3],b.M[1][3],b.M[2][3]),normal:new THREE.Vector3(b.M[0][2],b.M[1][2],b.M[2][2]),bad:false};
    parts.add(m);
  }
  extrudedBefore=extrudeKept;
  applyLook(); renderGuides(plan);
  // a folded job folds up at the end of its build order: FOLD_STEPS more steps after the last part is in
  nParts=i; const max=i+(parts.children.some(m=>m.userData.fold)?FOLD_STEPS:0);
  $('#steps').max=max; $('#steps').value=max; applyExplode(); applyFold();
  if(!ST.ghostLive)showGhost(modelUrl);   // already shown mid-build: the same mesh, and fetching it again is not free
  clipGhost(plan);
  ghost.visible=$('#ghost').checked; ST.light();
  if(ST.partial){gizmo.clear();for(const c of parts.children)if(chosen().includes(c.userData.slice))c.material.emissive.set(0x664400)}   // still lit as selected
  else{if(ST.selected){const m=parts.children.find(c=>c.userData.slice===ST.selected);m?highlight(m):deselect()}
    renderSeams(); renderFaces(); renderMarks()}
  if(!ST.fitted){fitView(plan);ST.fitted=true}
}
// The translucent model behind the parts, loaded on its own: the build finishes with the mesh a second or two in and
// says so, so the 3D view fills with your model while the slices are still being worked out instead of staying empty
// until the last sheet is nested. Until there are parts, the view frames the model itself.
// A plaque leaves out what is behind its plate: the ghost is cut at the plate's front face (plan.clip = [point, normal]).
function clipGhost(plan=ST.plan){const c=plan?.clip, pl=c?[new THREE.Plane(new THREE.Vector3(...c[1]),-(c[0][0]*c[1][0]+c[0][1]*c[1][1]+c[0][2]*c[1][2]))]:null;
  renderer.localClippingEnabled=true; for(const m of ghost.children){m.material.clippingPlanes=pl;m.material.needsUpdate=true} ST.dirty=true}
export function showGhost(modelUrl){
  if(!modelUrl||modelUrl===ghostUrl)return;
  if(ghostUrl?.startsWith('blob:'))URL.revokeObjectURL(ghostUrl);   // the browser build hands over the mesh itself
  ghostUrl=modelUrl; ghost.clear();
  new STLLoader().load(modelUrl,g=>{
    smoothNormals(g);
    ghost.clear(); ghost.add(new THREE.Mesh(g,new THREE.MeshStandardMaterial({color:0x8899aa,transparent:true,opacity:.18,depthWrite:false})));
    ghost.visible=$('#ghost').checked; clipGhost();
    if(!ST.fitted&&!parts.children.length)fitView();       // not `fitted = true`: the parts get their own fit when they land
    ST.dirty=true});
}
// An STL carries one normal per triangle, so the model was shaded flat and looked faceted even when it was never
// remeshed. Shade across the triangles instead: each corner of a triangle takes the mean of the normals of the
// triangles meeting at that point that are within `crease` degrees of its own (a cube's corner stays a corner,
// and a flat base does not tilt the flank above it). What three.js's toCreasedNormals does, without its module.
function smoothNormals(g,crease=30){
  const p=g.attributes.position.array,n=g.attributes.normal.array,at=new Map(),cos=Math.cos(crease*Math.PI/180);
  const key=i=>`${p[i].toFixed(3)},${p[i+1].toFixed(3)},${p[i+2].toFixed(3)}`;
  for(let i=0;i<p.length;i+=3){const k=key(i);(at.get(k)||at.set(k,[]).get(k)).push(i)}
  const out=new Float32Array(n.length);
  for(let i=0;i<p.length;i+=3){let x=0,y=0,z=0;
    for(const j of at.get(key(i)))if(n[i]*n[j]+n[i+1]*n[j+1]+n[i+2]*n[j+2]>cos){x+=n[j];y+=n[j+1];z+=n[j+2]}
    const l=Math.hypot(x,y,z)||1;out[i]=x/l;out[i+1]=y/l;out[i+2]=z/l}
  g.setAttribute('normal',new THREE.BufferAttribute(out,3))}
// A ring with what lies within `d` of the line a→b cut off, on the ring's own side of it (Sutherland–Hodgman, one edge).
function clipEdge(ring,x0,y0,x1,y1,d){const L=Math.hypot(x1-x0,y1-y0);let nx=-(y1-y0)/L,ny=(x1-x0)/L,cx=0,cy=0;for(const [x,y] of ring){cx+=x;cy+=y}
  if(((cx/ring.length-x0)*nx+(cy/ring.length-y0)*ny)<0){nx=-nx;ny=-ny}
  const dist=([x,y])=>(x-x0)*nx+(y-y0)*ny-d,out=[];
  ring.forEach((p,i)=>{const q=ring[(i+1)%ring.length],a=dist(p),b=dist(q);if(a>=0)out.push(p);if((a>=0)!==(b>=0)){const k=a/(a-b);out.push([p[0]+(q[0]-p[0])*k,p[1]+(q[1]-p[1])*k])}});
  return out}
function mergeGeos(geos){   // uv too: the extrusion's own, in mm, for the ring slices' stripes
  const ngs=geos.map(g=>g.index?g.toNonIndexed():g),g=new THREE.BufferGeometry();
  for(const [k,n] of [['position',3],['normal',3],['uv',2]]){const a=new Float32Array(ngs.reduce((s,x)=>s+x.attributes[k].array.length,0));let o=0;
    for(const x of ngs){a.set(x.attributes[k].array,o);o+=x.attributes[k].array.length}g.setAttribute(k,new THREE.BufferAttribute(a,n))}
  return g}
// the standard view of what is shown (the parts, or the model until there are any): its centre, its diagonal, the eye.
// A plaque is seen from the side away from its plate (the plan's `back`, an axis of the scene), so the fit button and
// the library's picture show the slices, not the plate's back. Only the parts are the plan's (render3D builds them from
// it): a model's ghost lands before its plan, while ST.plan is still the last model's, so the ghost alone is seen from
// the standard side
const EYE=new THREE.Vector3(.7,-1,.6);   // where the standard view looks from, before it is scaled to the model
export function fitPose(plan=ST.plan){const P=parts.children.length, b=new THREE.Box3().setFromObject(P?parts:ghost);if(b.isEmpty())return null;const c=b.getCenter(new THREE.Vector3()),s=b.getSize(new THREE.Vector3()).length();
  const dir=EYE.clone(), back=P&&plan?.mode==='plaque'&&plan.params.back;
  if(back){const k='xyz'.indexOf(back[1]);dir.setComponent(k,(back[0]==='-'?1:-1)*Math.abs(dir.getComponent(k)))}
  return {c,s,eye:c.clone().add(dir.normalize().multiplyScalar(s*1.5))}}
function fitView(plan){const p=fitPose(plan);if(!p)return;const {c,s,eye}=p;controls.target.copy(c);camera.position.copy(eye);
  // close enough to read a slot, never onto the point it turns about (from 0 no zoom ever comes back), never so far the
  // model is lost; the clipping planes outside both, so nothing is cut away at either end
  controls.minDistance=s/40;controls.maxDistance=s*8;camera.near=s/200;camera.far=s*20;
  controls.minZoom=zoomAt(s*8);controls.maxZoom=zoomAt(s/40);camera.zoom=camera.isOrthographicCamera?zoomAt(camera.position.distanceTo(c)):1;camera.updateProjectionMatrix()}
// A w × h picture of the model as built, in the fitted view, for the library: a camera of its own, no view cube. The
// same picture whatever is selected, stepped, exploded, folded or ticked, so the cards are even: every part in place
// and folded up, no highlight, no lobe planes (a guide, not material), the see-through model only while there are no
// parts. The dowel rods stay: they are the axes group's meshes, its arrows and letters are the helper. The renderer
// keeps no picture between frames, so it is read in the same task it is drawn, and the view is drawn again at its own
// size before the task ends: the page never shows the small frame. '' when there is nothing to show. The light is off
// for it too (its dark room is a way to look at the model, not the model), and on again after.
export function snapshot(w=320,h=240){
  const P=parts.children,fold=$('#fold'),fv=fold.value,lit=!!state.light,
    flags=[...[rings,gizmo,guides,banner,marks,...axes.children.filter(o=>!o.isMesh)].map(o=>[o,false]),[ghost,!P.length],...P.map(m=>[m,m.userData.group!=='B'])],
    was=flags.map(([o])=>o.visible),pos=P.map(m=>m.position.clone()),glow=P.map(m=>m.material.emissive.getHex()),
    size=renderer.getSize(new THREE.Vector2()),pr=renderer.getPixelRatio(),dirty=ST.dirty;
  let url='';
  try{if(lit){state.light=false;ST.light()}
    sectionHold=true;fold.value=1;applyFold(); flags.forEach(([o,v])=>o.visible=v); P.forEach(m=>{m.position.set(0,0,0);m.material.emissive.set(0)});
    const p=fitPose(); if(!p)return url;
    const cam=new THREE.PerspectiveCamera(camera.fov,w/h,p.s/200,p.s*20); cam.up.set(0,0,1); cam.position.copy(p.eye); cam.lookAt(p.c);
    renderer.setPixelRatio(1); renderer.setSize(w,h,false); renderer.render(scene,cam);
    url=renderer.domElement.toDataURL('image/webp',.8);   // a browser without WebP gives PNG
  }finally{fold.value=fv;applyFold(); flags.forEach(([o],i)=>o.visible=was[i]); P.forEach((m,i)=>{m.position.copy(pos[i]);m.material.emissive.setHex(glow[i])});
    sectionHold=false;applySection();   // after the parts are back: the plane is measured on them as they stand
    if(lit){state.light=true;ST.light()}   // after the parts are back: the room is fitted to them
    renderer.setPixelRatio(pr); renderer.setSize(size.x,size.y,false); renderer.render(scene,camera); drawCube(); ST.dirty=dirty||lit}   // lit: its shadows drawn again
  return url}
// The name of the part going in, at the top centre of the 3D view while the steps slider is short of the end: drawn
// into the canvas itself (a sprite riding with the camera), so the recorded video carries it — the video is the
// canvas, and an HTML caption over it would never reach the file.
export const banner=new THREE.Sprite(new THREE.SpriteMaterial({map:null,depthTest:false,transparent:true})); banner.visible=false; banner.renderOrder=9; camera.add(banner); scene.add(camera);
// Perspective or orthographic: the other camera takes the pose and the framing of the one in use
export function setOrtho(on){const old=camera,cam=on?ortho:persp; if(cam===old)return;
  const t=controls.target,d=on?old.position.distanceTo(t):HALF/(old.zoom*Math.tan(persp.fov*Math.PI/360));
  cam.position.copy(t).addScaledVector(old.position.clone().sub(t).normalize(),d); cam.quaternion.copy(old.quaternion); cam.near=old.near; cam.far=old.far; cam.zoom=on?zoomAt(d):1;
  scene.remove(old); scene.add(cam); cam.add(banner); camera=cam; controls.object=cam; cam.updateProjectionMatrix(); controls.update(); ST.dirty=true}
function showBanner(text){
  banner.userData.text=text; if(!text){banner.visible=false;return}
  const c=document.createElement('canvas');c.width=1024;c.height=96;const g=c.getContext('2d');
  g.fillStyle='rgba(20,21,23,.72)';g.beginPath();g.roundRect(8,8,1008,80,14);g.fill();
  g.fillStyle='#e6e6e3';g.font='bold 44px system-ui,sans-serif';g.textAlign='center';g.textBaseline='middle';g.fillText(text,512,50);
  if(banner.material.map)banner.material.map.dispose(); const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;banner.material.map=t;banner.material.needsUpdate=true;
  const dist=60,half=dist*Math.tan(camera.fov*Math.PI/360),w=half*2*camera.aspect;   // the view at `dist` in front of the camera
  banner.position.set(0,half*0.72,-dist); banner.scale.set(Math.min(w*0.9,half*2.4),Math.min(w*0.9,half*2.4)*96/1024,1); banner.visible=true;
}
// Folded panels from flat to folded: every face hangs from the face it was unfolded from and turns about the fold
// line between them, so at 0 a panel lies flat in the plane of its first face and at 1 it is the model. A face's
// parent always comes before it in the list, so one pass builds every face's motion from its parent's.
export function applyFold(){const s=+$('#fold').value,v=new THREE.Vector3();let any=false;
  for(const m of parts.children){const f=m.userData.fold;if(!f)continue;any=true;const D=[];
    f.hinges.forEach((h,i)=>{D[i]=new THREE.Matrix4();if(!h||!D[h[0]])return;
      D[i].copy(D[h[0]]).multiply(new THREE.Matrix4().makeTranslation(h[1],h[2],h[3])).multiply(new THREE.Matrix4().makeRotationAxis(new THREE.Vector3(h[4],h[5],h[6]),(1-s)*h[7])).multiply(new THREE.Matrix4().makeTranslation(-h[1],-h[2],-h[3]))});
    for(const [geo,{base,ranges}] of [[m.geometry,f],...(m.userData.pane?[[m.userData.pane.geometry,m.userData.pane.userData]]:[])]){const pos=geo.attributes.position;
      for(const [o,n,fi] of ranges)for(let j=o;j<o+n;j++){v.fromArray(base,3*j).applyMatrix4(D[fi]);pos.setXYZ(j,v.x,v.y,v.z)}
      pos.needsUpdate=true;geo.computeVertexNormals();geo.computeBoundingSphere();geo.computeBoundingBox()}}
  $('#foldl').hidden=!any; ghost.visible=$('#ghost').checked&&!(any&&s<1);   // the model would stand in the unfolded panel
  $('#fold_val').textContent=Math.round(s*100)+' %'; applySection(); showSeamLines(); showFaces(); showMarks(); ST.dirty=true}
// Section view: the model cut by a plane square to x, y or z, what lies beyond it taken away (cut faces left open, both
// sides drawn so the walls show). A view only: it is in no state, project or session. 0 is off (no plane on any
// material); the plane runs from the model's maximum along the axis down to its minimum, so 100 % removes everything.
// Measured on the parts as they stand (exploded, folded), so it is applied again whenever they move or a plan is drawn.
// The pictures: snapshot() holds it off (a library card is always the whole model); the assembly video and the
// light tab's Picture are the canvas as the user sees it, section included, which is what a section is for.
const SECTION=new THREE.Plane(), SIDE0=new WeakMap(); let sectionHold=false;
export function applySection(){
  const pct=sectionHold?0:+$('#section').value, k='xyz'.indexOf($('#section_axis').value), b=new THREE.Box3(), mats=new Set();
  $('#section_val').textContent=+$('#section').value?$('#section').value+' %':'off';
  for(const m of parts.children)if(m.userData.group!=='B'){b.expandByObject(m);m.traverse(o=>o.isMesh&&[].concat(o.material).forEach(x=>mats.add(x)))}
  for(const o of axes.children)if(o.isMesh)mats.add(o.material);   // the dowel rods and standoffs; the ghost and the guides are not the model
  const on=pct>0&&!b.isEmpty();
  if(on){SECTION.normal.set(0,0,0).setComponent(k,-1);SECTION.constant=b.max.getComponent(k)-(b.max.getComponent(k)-b.min.getComponent(k))*pct/100}
  renderer.localClippingEnabled=true;
  for(const m of mats){if((m.clippingPlanes?.length||0)===+on)continue;   // a program is built again only when the plane comes or goes
    if(!SIDE0.has(m))SIDE0.set(m,m.side);
    m.clippingPlanes=on?[SECTION]:[];m.clipShadows=on;m.side=on?THREE.DoubleSide:SIDE0.get(m);m.needsUpdate=true}
  ST.dirty=true}
$('#section').oninput=$('#section_axis').onchange=applySection;
const FOLD_STEPS=20; let nParts=0;   // the steps a folded job takes to fold up, and the parts in the build order before them
export function applyExplode(){const e=+$('#explode').value,st=$('#steps'),k=+st.value;for(const m of parts.children){if(m.userData.group==='B')continue;m.position.copy(m.userData.origin).multiplyScalar(e-1);m.visible=m.userData.i<k}
  const folding=+st.max>nParts, share=folding?Math.min(1,Math.max(0,(k-nParts)/FOLD_STEPS)):1;
  if(folding){$('#fold').value=share;applyFold()}   // the panels go in flat, then fold up
  const going=k<+st.max&&parts.children.find(m=>m.userData.i===k-1);
  showBanner(going?`step ${k} / ${+st.max}  ·  ${(ST.plan&&ST.plan.label_tag?ST.plan.label_tag+' ':'')}${going.userData.piece}`:folding&&k<+st.max?`step ${k} / ${+st.max}  ·  folding ${Math.round(share*100)} %`:'');
  $('#steps_val').textContent=`${k} / ${+st.max||0}`;   // the step counter, live while the slider is dragged
  const s=!ST.partial&&ST.selected&&!ST.also.length&&parts.children.find(c=>c.userData.slice===ST.selected); if(s)drawGizmo(s);   // the handles ride with the part (the whole plan's)
  applySection(); showSeamLines(); showFaces(); showMarks(); ST.light()}
$('#explode').oninput=$('#steps').oninput=applyExplode; $('#fold').oninput=applyFold; $('#ghost').onchange=()=>{ghost.visible=$('#ghost').checked;ST.dirty=true}; $('#fit').onclick=()=>{fitView();ST.dirty=true}; $('#look').onchange=$('#opacity').oninput=applyLook;
// The build order as a video: the steps slider played into a MediaRecorder reading the canvas the view already
// draws. Nothing is uploaded and nothing is rendered twice — the file is made in the page and saved from it.
async function recordAssembly(el){
  const st=$('#steps'), max=+st.max, cv=renderer.domElement;
  if(!max)return status('nothing to record yet');
  if(!cv.captureStream||!window.MediaRecorder)return status('this browser cannot record the canvas — use the steps slider');
  const mime=['video/mp4','video/webm'].find(t=>MediaRecorder.isTypeSupported(t))||'video/webm', ext=mime.slice(6), chunks=[], was=st.value, txt=el.textContent, pr=renderer.getPixelRatio();
  const unlit=state.light&&state.light_video===false; if(unlit)state.light=false; ST.recording=true; ST.light();   // no numbers on the lights, and no light when the Light tab says so
  el.textContent='recording the assembly…';
  try{renderer.setPixelRatio(1); resize(1920,1080);   // the video is Full HD whatever the size on screen: the canvas keeps its CSS size
    const rec=new MediaRecorder(cv.captureStream(30),{mimeType:mime,videoBitsPerSecond:8e6});
    rec.ondataavailable=e=>e.data.size&&chunks.push(e.data);
    const done=new Promise(r=>rec.onstop=r); rec.start();
    const hold=Math.min(700,Math.max(90,4000/max));
    for(let k=0;k<=max;k++){st.value=k;applyExplode();await new Promise(r=>setTimeout(r,hold))}
    await new Promise(r=>setTimeout(r,700)); rec.stop(); await done}
  finally{renderer.setPixelRatio(pr); resize(); ST.recording=false; if(unlit)state.light=true; st.value=was; applyExplode(); el.textContent=txt}   // the screen's size and aspect back, also when the recording fails
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob(chunks,{type:mime}));
  a.download=`${(state.project||'lamina').replace(/\W+/g,'_')}_${ST.mode.name}_assembly.${ext}`; a.click();
  URL.revokeObjectURL(a.href); ST.countUse('export','video');
}
$('#vid_go').onclick=e=>{e.preventDefault();recordAssembly(e.currentTarget)};
// view choices that stay between visits
for(const [id,key,on] of [['ortho','slicer_ortho',setOrtho],['onecolour','slicer_onecolour',()=>applyLook()]]){
  const box=$('#'+id); box.checked=ls(key,false); on(box.checked);
  box.onchange=()=>{lsSet(key,box.checked); on(box.checked)}}
$('#viewmode').onchange=e=>{$('#view').className='view '+(e.target.value==='both'?'':e.target.value);resize();ST.dirty=true};

