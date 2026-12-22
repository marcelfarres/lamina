import {state, ST} from './state.js';
import {$} from './util.js';
import {setMode} from './form.js';

// ---------------------------------------------------------------- make a pattern
// A wall relief made in the page, not from a file: a Gray-Scott pattern grows on a seamless tile, the tools shape it by
// hand, and "use this pattern" closes the relief into a solid and hands its STL to the upload box. All of it is page
// code, so the server and the browser-only build do the same with no change of theirs. The engine and the tools follow
// the owner's pattern generator (my-texture-gen: rd.py and its index.html): same presets, du, dv, 9-point Laplacian,
// seeding, polygon and variable-width line shapes, connect.
// ponytail: CPU Float32Array, one tile of N px. A wall of slices cannot show finer detail; WebGL if tiles over 256 px are ever needed
const N=192, DU=1.0, DV=0.5, STEPS=8;   // tile px, diffusion of U and V, steps per animation frame
const PRESETS={fingerprints:[.037,.060],worms:[.078,.061],mazes:[.029,.057],coral:[.0545,.062],spots:[.0367,.0649],
  bubbles:[.030,.062],holes:[.039,.058],chaos:[.026,.051],loops:[.018,.051],zebra:[.035,.060]};
const SMOOTH=['dunes','waves','ripples'];   // static starts: smooth grey fields, nothing grows
const MAXCELLS=240;                         // the relief's grid along the wall's longer side
const canvas=(w,h)=>Object.assign(document.createElement('canvas'),{width:w,height:h});
const mod=(a,n)=>((a%n)+n)%n, wrapD=(d,n)=>mod(d+n/2,n)-n/2;
const rng=s=>()=>{s=(s+0x6D2B79F5)|0;let t=Math.imul(s^s>>>15,1|s);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296};   // mulberry32

// the tile, the settings and the work done by hand: one object kept while the page lives, so the pop-up reopens on it
const S={u:new Float32Array(N*N),v:new Float32Array(N*N),u2:new Float32Array(N*N),v2:new Float32Array(N*N),mask:null,rand:rng(1),seed:1,
  start:'fingerprints',feed:.037,kill:.060,noise:0,run:true,connect:'off',shapes:[],smooth:true,tool:'disturb',brush:12,
  width:600,height:400,tile:400,round:0,transition:14,depth:60,back:25,raised:true,every:15,thick:3,image:null,id:null};
const SETTINGS=['start','seed','feed','kill','noise','connect','smooth','brush','width','height','tile','round','transition','depth','back','raised','every','thick'];
const grows=()=>S.start in PRESETS, OPENS=Object.fromEntries(SETTINGS.map(k=>[k,S[k]]));   // the settings a first visit opens with
try{ST.pattern=JSON.parse(sessionStorage.lamina_pattern||'null')}catch(e){}   // the work before a refresh
let started=false, stamp=null, undo=[], cur=null, sel=null, drag=null, view='pattern', loop=0, dueAt=0, finAt=0, lastP=null, dirty=true, drawn=0, draws=0;

// ---- the engine (rd.py: GrayScott)
function steps(k){let {u,v,u2,v2}=S; const m=S.mask, f=S.feed, kl=S.kill, nz=S.noise, R=S.rand, N=Math.sqrt(u.length)|0;   // N: bench() runs it on other sizes
  for(let s=0;s<k;s++){
    for(let y=0;y<N;y++){const yc=y*N, ym=(y?y-1:N-1)*N, yp=(y<N-1?y+1:0)*N;
      for(let x=0;x<N;x++){const xm=x?x-1:N-1, xp=x<N-1?x+1:0, i=yc+x, uu=u[i], vv=v[i];
        const lu=.2*(u[ym+x]+u[yp+x]+u[yc+xm]+u[yc+xp])+.05*(u[ym+xm]+u[ym+xp]+u[yp+xm]+u[yp+xp])-uu;
        const lv=.2*(v[ym+x]+v[yp+x]+v[yc+xm]+v[yc+xp])+.05*(v[ym+xm]+v[ym+xp]+v[yp+xm]+v[yp+xp])-vv;
        const uvv=uu*vv*vv; let nv=vv+DV*lv+uvv-(f+kl)*vv;
        u2[i]=uu+DU*lu-uvv+f*(1-uu);
        if(nz)nv=Math.max(0,nv+nz*(R()-.5));   // `alive`: keeps the pattern moving instead of settling
        v2[i]=m?nv*m[i]:nv}}
    [u,u2]=[u2,u]; [v,v2]=[v2,v]}
  Object.assign(S,{u,v,u2,v2})}
// 5x5 blobs of V at random spots (inside `where` if given): growth starts there
function seed(where){const c=[]; for(let i=0;i<N*N;i++)if(!where||where[i]>.5)c.push(i);
  for(let b=0;c.length&&b<Math.max(1,Math.floor(c.length/3000));b++){const i=c[Math.floor(S.rand()*c.length)], y=Math.floor(i/N), x=i%N;
    for(let dy=-2;dy<=2;dy++)for(let dx=-2;dx<=2;dx++)S.v[mod(y+dy,N)*N+mod(x+dx,N)]=1}
  for(let i=0;i<N*N;i++){if(S.mask)S.v[i]*=S.mask[i]; S.u[i]=Math.min(S.u[i],1-S.v[i]/2)}}
// a new pattern: a preset grows from seeds, a smooth start is laid down whole and does not grow
function fresh(start,sd=S.seed+1){S.start=start; S.seed=sd; S.rand=rng(sd); S.u.fill(1); S.v.fill(0);
  if(PRESETS[start]){[S.feed,S.kill]=PRESETS[start]; S.run=true; seed(S.mask)}
  else{const f=field(start); for(let i=0;i<N*N;i++){S.v[i]=f[i]; S.u[i]=1-f[i]/2} S.run=false}}
// a disk of V (wrapping across the tile's edges): 1 disturbs, 0 erases
function paint(x,y,r,val){
  for(let yy=Math.floor(y-r);yy<=Math.ceil(y+r);yy++)for(let xx=Math.floor(x-r);xx<=Math.ceil(x+r);xx++){
    if((xx-x)**2+(yy-y)**2>r*r)continue; const i=mod(yy,N)*N+mod(xx,N);
    S.v[i]=S.mask?val*S.mask[i]:val; S.u[i]=1-val/2}}
// the pattern only lives inside the shapes; a newly opened area is seeded and grows. A smooth start is not cut: ink() covers it
function setMask(m){const old=S.mask; S.mask=m; if(!grows())return; if(!m){if(old)S.run=true; return}
  for(let i=0;i<N*N;i++)S.v[i]*=m[i];
  const f=old?m.map((a,i)=>a*(1-old[i])):m; if(f.some(a=>a>.5)){seed(f); S.run=true}}

// ---- smooth starts: wrap-around grey fields (core/pattern.py field has the same three, with an FFT for the noise)
function blur(a,nx,ny,sig,wrap){if(sig<=0)return a; const r=Math.ceil(3*sig), k=new Float64Array(2*r+1); let t=0;
  for(let i=-r;i<=r;i++)t+=k[i+r]=Math.exp(-i*i/(2*sig*sig)); for(let i=0;i<k.length;i++)k[i]/=t;
  // one pass along n values on each of m lines (value i of line l is at l*row + i*step): the line first, with its ends
  // wrapped or held, so the sum itself reads straight on (an index worked out for every term made a smoothed pattern slow to draw)
  const run=(src,dst,n,m,step,row)=>{const line=new Float64Array(n+2*r);
    for(let l=0;l<m;l++){const o=l*row; for(let i=-r;i<n+r;i++)line[i+r]=src[o+(wrap?mod(i,n):i<0?0:i>=n?n-1:i)*step];
      for(let i=0;i<n;i++){let s=0; for(let j=0;j<=2*r;j++)s+=k[j]*line[i+j]; dst[o+i*step]=s}}};
  const b=new Float32Array(a.length), c=new Float32Array(a.length); run(a,b,nx,ny,1,nx); run(b,c,ny,nx,nx,1); return c}
// ---- the pattern as an outline, not as a picture. The grown field is smooth between its cells: read with a cubic
// (Catmull-Rom; the tile repeats), it gives the same curve at every scale. The two levels are cut after that read, never
// before it: cut on the tile's own cells, the edge was a staircase as soon as the tile was shown larger than it is
function sample(t,nx,ny,x0,y0,dx,dy){const w=f=>[(-f+2*f*f-f*f*f)/2,(2-5*f*f+3*f*f*f)/2,(f+4*f*f-3*f*f*f)/2,(f*f*f-f*f)/2],
    h=new Float32Array(N*nx), out=new Float32Array(nx*ny);          // the values at the tile px (x0 + i dx, y0 + j dy): along the tile's rows, then down
  for(let i=0;i<nx;i++){const X=x0+i*dx-.5, a=Math.floor(X), k=w(X-a), c0=mod(a-1,N), c1=mod(a,N), c2=mod(a+1,N), c3=mod(a+2,N);
    for(let r=0;r<N;r++){const o=r*N; h[r*nx+i]=k[0]*t[o+c0]+k[1]*t[o+c1]+k[2]*t[o+c2]+k[3]*t[o+c3]}}
  for(let j=0;j<ny;j++){const Y=y0+j*dy-.5, b=Math.floor(Y), k=w(Y-b), r0=mod(b-1,N)*nx, r1=mod(b,N)*nx, r2=mod(b+1,N)*nx, r3=mod(b+2,N)*nx;
    for(let i=0;i<nx;i++)out[j*nx+i]=k[0]*h[r0+i]+k[1]*h[r1+i]+k[2]*h[r2+i]+k[3]*h[r3+i]}
  return out}
// how much of each cell of such a grid is ink: how far the middle level is, in cells, by the field's slope there. The edge
// is one cell wide whatever the slope: a smoothed pattern has a gentle slope, and a cut by contrast gave it a wide grey border
function cover(u,nx,ny){const c=new Float32Array(nx*ny);
  for(let j=0;j<ny;j++){const ja=Math.max(0,j-1), jb=Math.min(ny-1,j+1);
    for(let i=0;i<nx;i++){const ia=Math.max(0,i-1), ib=Math.min(nx-1,i+1), o=j*nx+i,
        gx=(u[o-i+ib]-u[o-i+ia])/(ib-ia||1), gy=(u[jb*nx+i]-u[ja*nx+i])/(jb-ja||1), a=.5+(u[o]-.5)/Math.max(Math.sqrt(gx*gx+gy*gy),1e-6);   // not Math.hypot: it is many times slower
      c[o]=a<0?0:a>1?1:a}}
  return c}
const norm=a=>{let lo=Infinity,hi=-Infinity;for(const x of a){if(x<lo)lo=x;if(x>hi)hi=x} const s=1/Math.max(hi-lo,1e-6);return a.map(x=>(x-lo)*s)};
const noise=sig=>norm(blur(new Float32Array(N*N).map(()=>S.rand()),N,N,sig,true));
function field(kind){const f=new Float32Array(N*N);
  if(kind==='dunes')return noise(N/14);   // soft hills
  if(kind==='waves'){const w=noise(N/6);  // crests that flow one way, pushed about by a slow noise (whole waves per tile: no seam)
    for(let y=0;y<N;y++)for(let x=0;x<N;x++)f[y*N+x]=.5+.5*Math.sin(2*Math.PI*((5*x+y)/N+1.5*(w[y*N+x]-.5)));return f}
  const d=[[S.rand()*N,S.rand()*N],[S.rand()*N,S.rand()*N]], arc=d=>Math.sin(Math.PI*d/N)**2;   // ripples: rings round two drops, their distance measured round the tile: no crease where it wraps
  for(let y=0;y<N;y++)for(let x=0;x<N;x++)f[y*N+x]=d.reduce((s,[a,b])=>s+Math.cos(10*Math.sqrt(arc(x-a)+arc(y-b))),0);
  return norm(f)}

// ---- the ink: V scaled to 0..1, rounded by `smooth`, then `connect` (rd.py prune: the largest piece, counted across the
// tile's edges). Smooth is a blur, and then the level that cuts ink from paper moves so that as much ink stays as before:
// corners get round, dots and thin lines join the larger shapes or go, and the pattern never fades away (a plain cut at
// 0.5 removed a whole maze at 30 mm). The slope between the two levels is the transition's, not this. A smooth start has
// no two levels: there it is only the blur, at full height
function ink(){let t=norm(S.v); if(S.mask&&!grows())for(let i=0;i<N*N;i++)t[i]*=S.mask[i];
  if(S.round>0){let n=0; for(const a of t)if(a>.5)n++;
    t=blur(t,N,N,Math.min(N/4,S.round/1.35*N/S.tile),true);
    if(!grows())t=norm(t);
    else{const s=Float32Array.from(t).sort(), q=s[Math.max(0,N*N-n-1)], k=1/Math.max(s[N*N-1]-s[0],1e-6); t=t.map(a=>Math.min(1,Math.max(0,.5+(a-q)*k)))}}
  if(S.connect==='off')return t;
  const inkSide=S.connect==='ink', lab=new Int32Array(N*N).fill(-1), size=[]; let best=-1;
  for(let i0=0;i0<N*N;i0++){if(lab[i0]>=0||(t[i0]>.5)!==inkSide)continue; const id=size.length, st=[i0]; let n=0; lab[i0]=id;
    while(st.length){const i=st.pop(), y=Math.floor(i/N), x=i%N; n++;
      for(const j of [y*N+mod(x+1,N),y*N+mod(x-1,N),mod(y+1,N)*N+x,mod(y-1,N)*N+x])if(lab[j]<0&&(t[j]>.5)===inkSide){lab[j]=id;st.push(j)}}
    size.push(n); if(best<0||n>size[best])best=id}
  for(let i=0;i<N*N;i++)if(lab[i]>=0&&lab[i]!==best)t[i]=inkSide?0:1;   // ink islands go; background pockets fill with ink
  return t}

// ---- shapes (tile px, may run past the tile's edge: they are drawn at the 9 wrap offsets)
function curve(P,closed){if(!S.smooth||P.length<3)return P;   // Catmull-Rom through the points, the width along each segment
  const n=P.length, out=[], at=i=>P[closed?mod(i,n):Math.min(Math.max(i,0),n-1)];
  for(let i=0;i<(closed?n:n-1);i++){const [a,b,c,d]=[at(i-1),at(i),at(i+1),at(i+2)], k=Math.max(2,Math.ceil(Math.hypot(c[0]-b[0],c[1]-b[1])/4));
    for(let s=0;s<k;s++){const t=s/k,t2=t*t,t3=t2*t, cr=j=>.5*(2*b[j]+(c[j]-a[j])*t+(2*a[j]-5*b[j]+4*c[j]-d[j])*t2+(3*b[j]-a[j]-3*c[j]+d[j])*t3);
      out.push([cr(0),cr(1),b[2]+(c[2]-b[2])*t])}}
  if(!closed)out.push([...P[n-1]]); return out}
// a line's segment as a quad wound the way arc() winds its round ends, so one nonzero fill joins them all
const quad=([ax,ay,wa],[bx,by,wb])=>{const L=Math.hypot(bx-ax,by-ay)||1, nx=-(by-ay)/L, ny=(bx-ax)/L, ra=wa/2, rb=wb/2,
    q=[[ax+nx*ra,ay+ny*ra],[bx+nx*rb,by+ny*rb],[bx-nx*rb,by-ny*rb],[ax-nx*ra,ay-ny*ra]];
  return q.reduce((s,[x,y],i)=>{const [x2,y2]=q[(i+1)%4];return s+x*y2-x2*y},0)<0?q.reverse():q};
const usable=()=>S.shapes.filter(s=>s.pts.length>=(s.type==='poly'?3:1));
function trace(c,s){const C=curve(s.pts,s.type==='poly'); c.beginPath();
  if(s.type==='poly'){C.forEach(([x,y],i)=>i?c.lineTo(x,y):c.moveTo(x,y)); c.closePath(); return}
  for(const [x,y,w] of C){c.moveTo(x+w/2,y); c.arc(x,y,w/2,0,2*Math.PI)}
  for(let i=1;i<C.length;i++){const q=quad(C[i-1],C[i]); q.forEach(([x,y],j)=>j?c.lineTo(x,y):c.moveTo(x,y)); c.closePath()}}
function shapesMask(){const sh=usable(); if(!sh.length)return null;
  const c=canvas(N,N).getContext('2d',{willReadFrequently:true}); c.fillStyle='#fff';
  for(const ox of [-N,0,N])for(const oy of [-N,0,N]){c.setTransform(1,0,0,1,ox,oy); for(const s of sh){trace(c,s); c.fill()}}
  const d=c.getImageData(0,0,N,N).data, m=new Float32Array(N*N); for(let i=0;i<N*N;i++)m[i]=d[i*4+3]>127?1:0; return m}
const shapesChanged=()=>{setMask(shapesMask()); sync(); touch()};

// ---- the logo: its dark parts, a flat raised shape on the wall (centred at x, y mm from the wall's top left, `size` mm wide)
async function loadImage(src,at){const im=new Image(); im.src=src; await im.decode();
  if(!im.width||!im.height)throw new Error('it has no size'); const k=Math.min(1,256/Math.max(im.width,im.height)), w=Math.max(1,Math.round(im.width*k)), h=Math.max(1,Math.round(im.height*k));
  const cv=canvas(w,h), c=cv.getContext('2d',{willReadFrequently:true}); c.drawImage(im,0,0,w,h);
  const d=c.getImageData(0,0,w,h).data, m=new Float32Array(w*h), shown=c.createImageData(w,h);
  for(let i=0;i<w*h;i++){const dark=(1-(d[i*4]*.299+d[i*4+1]*.587+d[i*4+2]*.114)/255)*d[i*4+3]/255; m[i]=dark>.5?1:0;
    shown.data.set(m[i]?[0,0,0,255]:[0,0,0,0],i*4)}
  if(!m.some(a=>a))throw new Error('nothing in it is dark');
  c.putImageData(shown,0,0); stamp={w,h,m,cv};
  S.image={src:cv.toDataURL(),x:at?.x??S.width/2,y:at?.y??S.height/2,size:at?.size??Math.min(S.width,S.height)/2}; syncImage(); touch()}
function stampAt(x,y){const I=S.image; if(!stamp||!I)return 0; const hmm=I.size*stamp.h/stamp.w,
  u=((x-I.x)/I.size+.5)*stamp.w-.5, v=((y-I.y)/hmm+.5)*stamp.h-.5;
  if(u<-.5||v<-.5||u>stamp.w-.5||v>stamp.h-.5)return 0;
  const x0=Math.floor(u),y0=Math.floor(v),fx=u-x0,fy=v-y0, g=(a,b)=>stamp.m[Math.min(stamp.h-1,Math.max(0,b))*stamp.w+Math.min(stamp.w-1,Math.max(0,a))];
  return (g(x0,y0)*(1-fx)+g(x0+1,y0)*fx)*(1-fy)+(g(x0,y0+1)*(1-fx)+g(x0+1,y0+1)*fx)*fy}

// ---- the relief: heights (mm) on a grid over the wall, rows from its top. 0 transition keeps the pattern's shades;
// more makes ink and paper two levels, with an edge that rises from 10 % to 90 % over that many mm (2.56 sigma). A
// smooth start stays smooth: two levels would make flat steps of the dunes, so there the transition only rounds
const levels=()=>S.transition>0&&grows();
function relief(t=ink()){const W=S.width, H=S.height, cell=Math.max(W,H)/MAXCELLS, nx=Math.max(2,Math.round(W/cell)+1), ny=Math.max(2,Math.round(H/cell)+1),
    dx=W/(nx-1), dy=H/(ny-1), px=N/S.tile; let u=new Float32Array(nx*ny);
  for(let j=0;j<ny;j++)for(let i=0;i<nx;i++){const X=i*dx*px-.5, Y=j*dy*px-.5, x0=Math.floor(X), y0=Math.floor(Y), fx=X-x0, fy=Y-y0,
      g=(a,b)=>t[mod(b,N)*N+mod(a,N)];
    u[j*nx+i]=Math.max((g(x0,y0)*(1-fx)+g(x0+1,y0)*fx)*(1-fy)+(g(x0,y0+1)*(1-fx)+g(x0+1,y0+1)*fx)*fy, stampAt(i*dx,j*dy))}
  if(S.transition>0)u=blur(levels()?u.map(a=>a>.5?1:0):u,nx,ny,S.transition/2.56/cell,false);
  if(!S.raised)u=u.map(a=>1-a);
  let lo=Infinity,hi=-Infinity; for(const a of u){if(a<lo)lo=a;if(a>hi)hi=a}
  const z=u.map(a=>S.back+S.depth*(a-lo));
  return {nx,ny,dx,dy,z,real:S.depth*(hi-lo)}}

// ---- the solid as binary STL: the relief, a flat back, four straight sides (core/pattern.py solid). It stands as it hangs:
// built lying down (y up the wall, the relief toward +z), each point (x, y, z) then turned to (x, -z, y), so the back is at
// y = 0, the relief toward -y and the wall's top toward +z
function stl(R){const {nx,ny,dx,dy,z}=R, H=S.height, P=(i,j,top)=>[i*dx,top?-z[j*nx+i]:0,H-j*dy], ring=[];
  for(let i=0;i<nx-1;i++)ring.push([i,ny-1]); for(let j=ny-1;j>0;j--)ring.push([nx-1,j]);   // the rim, anticlockwise from the front
  for(let i=nx-1;i>0;i--)ring.push([i,0]); for(let j=0;j<ny-1;j++)ring.push([0,j]);
  const nt=2*(nx-1)*(ny-1)+3*ring.length, buf=new ArrayBuffer(84+50*nt), dv=new DataView(buf); let o=84;
  dv.setUint32(80,nt,true);
  const tri=(a,b,c)=>{const u=[b[0]-a[0],b[1]-a[1],b[2]-a[2]], v=[c[0]-a[0],c[1]-a[1],c[2]-a[2]], n=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]], l=Math.hypot(...n)||1;
    for(const p of [n.map(x=>x/l),a,b,c])for(const x of p){dv.setFloat32(o,x,true);o+=4} o+=2};
  for(let j=0;j<ny-1;j++)for(let i=0;i<nx-1;i++){const a=P(i,j+1,1),b=P(i+1,j+1,1),c=P(i+1,j,1),d=P(i,j,1); tri(a,b,c); tri(a,c,d)}   // row j+1 is lower on the wall
  const mid=[S.width/2,0,H/2];
  ring.forEach(([i,j],k)=>{const [i2,j2]=ring[(k+1)%ring.length], ta=P(i,j,1), tb=P(i2,j2,1), ba=P(i,j,0), bb=P(i2,j2,0);
    tri(ba,bb,tb); tri(ba,tb,ta); tri(mid,bb,ba)});
  return new Uint8Array(buf)}

// ---- saved with the project (ST.pattern): the tile as a PNG (V red, U green), the shapes, the image and the settings
function saved(){const tmp=canvas(N,N), c=tmp.getContext('2d'), im=c.createImageData(N,N);
  for(let i=0;i<N*N;i++)im.data.set([Math.round(Math.min(1,S.v[i])*255),Math.round(Math.min(1,S.u[i])*255),0,255],i*4);
  c.putImageData(im,0,0);
  return {id:Date.now(),png:tmp.toDataURL(),shapes:structuredClone(S.shapes),image:S.image&&{...S.image},...Object.fromEntries(SETTINGS.map(k=>[k,S[k]]))}}
// A project may come from a stranger: every number goes through its control's limits, and only pictures inside the file load
const lim=(k,v)=>{const el=$('#pt_'+k); return Math.min(+el.max,Math.max(+el.min,v))};
async function restore(p){for(const src of [p.png,p.image?.src??p.png])if(!String(src).startsWith('data:image/'))throw new Error('not a saved pattern');
  for(const k of SETTINGS)if(typeof p[k]===typeof S[k])S[k]=typeof p[k]!=='number'?p[k]:k==='seed'?p[k]|0:lim(k,p[k]);
  if(!Object.hasOwn(PRESETS,S.start)&&!SMOOTH.includes(S.start))S.start='fingerprints';
  S.shapes=(p.shapes||[]).map(s=>({type:s.type==='poly'?'poly':'line',pts:s.pts.filter(q=>q.length===3&&q.every(Number.isFinite)).map(q=>[...q])}));
  S.rand=rng(S.seed); S.mask=shapesMask(); cur=sel=null; undo=[];
  const im=new Image(); im.src=p.png; await im.decode(); const x=canvas(N,N).getContext('2d',{willReadFrequently:true}); x.drawImage(im,0,0); const d=x.getImageData(0,0,N,N).data;
  for(let i=0;i<N*N;i++){S.v[i]=d[i*4]/255; S.u[i]=d[i*4+1]/255}
  stamp=null; S.image=null; if(p.image)await loadImage(p.image.src,p.image); S.run=false; S.id=p.id}

// ---- undo: strokes, shapes, new pattern, the image
function remember(){undo.push({u:S.u.slice(),v:S.v.slice(),shapes:structuredClone(S.shapes),image:S.image&&{...S.image},stamp,start:S.start,feed:S.feed,kill:S.kill,run:S.run});
  if(undo.length>20)undo.shift(); $('#pt_undo').disabled=false}
function back(){const d=undo.pop(); if(!d)return; S.u.set(d.u); S.v.set(d.v); Object.assign(S,{shapes:d.shapes,image:d.image,start:d.start,feed:d.feed,kill:d.kill,run:d.run}); stamp=d.stamp;
  S.mask=shapesMask(); cur=sel=null; $('#pt_undo').disabled=!undo.length; sync(); touch()}

// ---------------------------------------------------------------- the pop-up
const tip=(t,h)=>`data-tip="${t}"`+(h?` aria-label="${h}"`:'');
const slider=(id,name,min,max,st,t,unit='')=>`<label class="pt-r"><span class="k" ${tip(t)}>${name}</span><input type="range" id="pt_${id}" min="${min}" max="${max}" step="${st}"><output id="pt_${id}_v"></output>${unit?`<small>${unit}</small>`:'<small></small>'}</label>`;
document.body.insertAdjacentHTML('beforeend',`<dialog id="patdlg">
 <div class="pt-head"><h3>Make a pattern</h3><span class="hint">grow it, then shape it by hand · it repeats without a seam</span><span class="sp"></span><button class="small" id="pt_close" ${tip('Close. The pattern stays here for the next time')}>✕ close</button></div>
 <div class="pt-body">
  <div class="pt-col">
   <h4>Start from</h4>
   <select id="pt_start" ${tip('Ten patterns that grow while you watch, and three smooth ones that are ready at once. Picking one starts a new pattern')}>
    <optgroup label="grows">${Object.keys(PRESETS).map(k=>`<option>${k}</option>`).join('')}</optgroup><optgroup label="smooth, does not grow">${SMOOTH.map(k=>`<option>${k}</option>`).join('')}</optgroup></select>
   <div class="pt-btns"><button class="small" id="pt_new" ${tip('Start again from new random seeds. The shapes stay')}>↻ new pattern</button><button class="small" id="pt_run" ${tip('Stop or go on growing')}></button></div>
   <h4>How it grows</h4>
   ${slider('feed','feed',.005,.1,.0005,'How fast new ink is fed in. Feed and kill together set the kind of pattern; the list above sets both')}
   ${slider('kill','kill',.04,.075,.0005,'How fast ink is taken away. Feed and kill together set the kind of pattern')}
   ${slider('noise','alive',0,.05,.001,'Random noise added at each step: the pattern keeps moving instead of settling')}
   <h4>Shape it by hand</h4>
   <div class="pt-tools" role="group" aria-label="tool">
    <button class="small" data-tool="disturb" ${tip('Drag to disturb the pattern: it grows anew along the stroke. Right-drag erases')}>✎ disturb</button>
    <button class="small" data-tool="erase" ${tip('Drag to erase the pattern along the stroke')}>⌫ erase</button>
    <button class="small" data-tool="poly" ${tip('Click points: the pattern lives only inside the polygon. Enter or finish ends it. Drag a point to move it, Delete removes it')}>⬠ polygon</button>
    <button class="small" data-tool="line" ${tip('Click points: the pattern lives only along the line, as wide as the brush at each point. Select a point and move the brush to change its width')}>〰 line</button>
    <button class="small" data-tool="image" ${tip('Drag the image on the wall to move it')}>✥ move image</button></div>
   ${slider('brush','brush',1,60,1,'Brush size, and the width of a line at the point you add or select, in pixels of the pattern: one tile is '+N+' px wide','px')}
   <label class="pt-c"><input type="checkbox" id="pt_smooth"> <span ${tip('Polygons and lines curve smoothly through their points')}>smooth curves through the points</span></label>
   <label class="pt-r"><span class="k" ${tip('Off: every piece stays. ink: only the largest ink piece stays, so the relief is one piece. background: only the largest background area stays and closed pockets fill with ink. The pieces are counted across the tile edges')}>connect</span>
    <select id="pt_connect"><option value="off">off</option><option value="ink">ink: one piece</option><option value="bg">background: one piece</option></select></label>
   <div class="pt-btns"><button class="small" id="pt_finish" ${tip('End the shape being drawn (Enter)')}>finish shape</button><button class="small" id="pt_undo" ${tip('Take back the last stroke, shape change, new pattern or image change (Ctrl+Z)')}>↶ undo</button><button class="small" id="pt_clear" ${tip('Remove every polygon and line: the pattern can grow everywhere again')}>clear shapes</button></div>
   <h4>Logo or image</h4>
   <div class="pt-btns"><button class="small" id="pt_img" ${tip('Choose an image, or drop one on the pattern. Its dark parts become a flat raised shape on the wall, on top of the pattern. It does not repeat')}>choose image…</button><button class="small" id="pt_noimg" ${tip('Take the image off the wall')}>remove image</button></div>
   <input type="file" id="pt_file" accept="image/*" hidden>
   ${slider('isize','image size',10,2000,1,'How wide the image is on the wall','mm')}
  </div>
  <div class="pt-mid">
   <div class="pt-switch" role="group" aria-label="view"><button class="small" data-view="pattern" ${tip('The pattern on the wall, repeated tile after tile, with the shapes and the image')}>pattern</button><button class="small" data-view="fins" ${tip('The relief as upright slices side by side, as the cut wall looks from its right side')}>as slices</button></div>
   <canvas id="pt_cv" tabindex="0" aria-label="the pattern on the wall"></canvas>
   <p class="hint" id="pt_hint"></p>
  </div>
  <div class="pt-col">
   <h4>The wall</h4>
   <label class="pt-r"><span class="k" ${tip('How wide the wall is')}>width</span><input type="number" id="pt_width" min="20" max="5000" step="1"><small>mm</small></label>
   <label class="pt-r"><span class="k" ${tip('How high the wall is')}>height</span><input type="number" id="pt_height" min="20" max="5000" step="1"><small>mm</small></label>
   ${slider('tile','one tile',20,1000,1,'How wide one repeat of the pattern is on the wall. The tile repeats across the whole wall','mm')}
   ${slider('back','slab',1,100,1,'The thickness of the flat slab behind the lowest point of the relief. The hooks for the rails are cut in it: keep 16 mm or more for a 3 mm sheet','mm')}
   <h4>The relief</h4>
   <div class="pt-col" id="pt_relief">
   <p class="hint"><b>depth</b>: how far it stands out · <b>smooth</b>: rounds the shapes · <b>transition</b>: how wide the slope is</p>
   ${slider('depth','depth',1,200,1,'How far the pattern stands out from the slab, at its highest point','mm')}
   ${slider('round','smooth',0,60,1,'Rounds the shapes of the pattern and keeps as much ink as before: corners get round, and small dots and thin lines join the larger shapes or go. 0 leaves the pattern as it grew','mm')}
   ${slider('transition','transition',0,100,1,'How wide the slope between low and high is (10 % to 90 % of the rise): small is a sharp step, large is a soft hill. 0 uses the grey shades of the pattern as heights. Dunes, waves and ripples always keep their shades: there it only rounds them. A transition wider than a stripe makes the relief lower than its depth','mm')}
   <canvas id="pt_cut" role="img" aria-label="a cut through the middle of the wall, seen from above"></canvas>
   <p class="hint" id="pt_cut_h"></p></div>
   <label class="pt-c"><input type="checkbox" id="pt_raised"> <span ${tip('On: the dark parts stand out. Off: the dark parts are sunk into the wall')}>ink is raised (off = sunk)</span></label>
   <p class="hint" id="pt_real"></p>
   <h4 id="pt_fins_h">The wall as slices</h4>
   <label class="pt-r"><span class="k" ${tip('The distance from one slice to the next: sheet thickness + gap. It opens at the Technique tab\'s values, with room for a screw between two slices, and goes back there with the pattern')}>slices every</span><input type="number" id="pt_every" min="1" max="200" step="0.5"><small>mm</small></label>
   <label class="pt-r"><span class="k" ${tip('The thickness of one slice: the sheet thickness')}>slice</span><input type="number" id="pt_thick" min="0.5" max="100" step="0.5"><small>mm</small></label>
   <canvas id="pt_fins" role="img" aria-label="the relief as upright slices"></canvas>
  </div>
 </div>
 <div class="row"><button id="pt_cancel" ${tip('Close. The pattern stays here for the next time; the model does not change')}>cancel</button><button class="go" id="pt_use" ${tip('Build the relief as a model and slice it, as if you had uploaded it. It stands upright, and the technique becomes Plaque with upright slices')}>use this pattern</button></div>
</dialog>`);
const dlg=$('#patdlg'), cv=$('#pt_cv'), fins=$('#pt_fins'), cut=$('#pt_cut');

// the canvas shows the wall, fitted: s px per mm, from (ox, oy)
const fit=c=>{const s=Math.min(c.width/S.width,c.height/S.height); return {s,ox:(c.width-S.width*s)/2,oy:(c.height-S.height*s)/2}};
const tileCv=canvas(N,N), fineCv=canvas(1,1);
// the screen's px for one CSS px: a canvas as large as its box in CSS px is stretched by the browser on a dense screen
const dense=()=>cv.width/(cv.clientWidth||cv.width);
const sizeTo=c=>{const k=Math.min(3,window.devicePixelRatio||1), w=Math.round(c.clientWidth*k), h=Math.round(c.clientHeight*k);
  if(!w||!h||c.width===w&&c.height===h)return false; c.width=w; c.height=h; return true};
// the screen's cut: cover(), written straight as px. Far from the middle level a px is all ink or all paper, so the slope is
// read only near the outline: `far` is the most the field can change over half a px (from the tile's steepest step)
function shadeCut(u,nx,ny,px,far){for(let j=0;j<ny;j++){const ja=(j?j-1:0)*nx, jb=(j<ny-1?j+1:j)*nx, sy=j&&j<ny-1?2:1;
  for(let i=0,o=j*nx;i<nx;i++,o++){const v=u[o]-.5; if(v>far){px[o]=0xff0a0a0a;continue} if(v<-far){px[o]=0xfff5f5f5;continue}
    const ia=i?i-1:0, ib=i<nx-1?i+1:i, gx=(u[o-i+ib]-u[o-i+ia])/(ib-ia||1), gy=(u[jb+i]-u[ja+i])/sy, a=.5+v/Math.max(Math.sqrt(gx*gx+gy*gy),1e-6),
      g=(a<0?245:a>1?10:245-a*235)|0; px[o]=0xff000000|g*0x010101}}}
const shade=(a,px)=>{for(let i=0;i<a.length;i++){const v=a[i], g=(v<0?245:v>1?10:245-v*235)|0; px[i]=0xff000000|g*0x010101}};   // ink dark
function drawPattern(){const c=cv.getContext('2d'), {s,ox,oy}=fit(cv), crisp=levels(), t=ink(), k=S.tile*s/N, D=dense();   // black and white where the relief has two levels
  c.setTransform(1,0,0,1,0,0); c.fillStyle='#0d0e10'; c.fillRect(0,0,cv.width,cv.height);
  if(k>=1){   // the tile shown larger than it is: read at the screen's own px, then cut. ponytail: every second px while it grows or a stroke is drawn on a dense screen (the full count costs 45 ms a draw there), all of them when it rests
    const q=(S.run||drag)&&D>1?2:1, nx=Math.max(1,Math.round(S.width*s/q)), ny=Math.max(1,Math.round(S.height*s/q)), u=sample(t,nx,ny,q/(2*k),q/(2*k),q/k,q/k);
    fineCv.width=nx; fineCv.height=ny; const fc=fineCv.getContext('2d'), im=fc.createImageData(nx,ny);
    if(!crisp)shade(u,new Uint32Array(im.data.buffer));
    else{let steep=0; for(let i=0;i<N*N;i++){const a=Math.abs(t[i]-t[i-i%N+(i+1)%N]), b=Math.abs(t[i]-t[(i+N)%(N*N)]); if(a>steep)steep=a; if(b>steep)steep=b}
      shadeCut(u,nx,ny,new Uint32Array(im.data.buffer),Math.min(.5,steep*q/k));}
    fc.putImageData(im,0,0); c.drawImage(fineCv,ox,oy,S.width*s,S.height*s)}
  else{   // a tile smaller than its own px: the picture, made smaller by the browser
    const tc=tileCv.getContext('2d'), im=tc.createImageData(N,N); shade(crisp?t.map(a=>(a-.5)*10+.5):t,new Uint32Array(im.data.buffer)); tc.putImageData(im,0,0);
    const pat=c.createPattern(tileCv,'repeat'); pat.setTransform(new DOMMatrix().translate(ox,oy).scale(k)); c.fillStyle=pat; c.fillRect(ox,oy,S.width*s,S.height*s)}
  c.save(); c.beginPath(); c.rect(ox,oy,S.width*s,S.height*s); c.clip();
  // the shapes, on every repeat of the tile: tinted, with one outline round them all (drawn, then the inside taken out of
  // it), points as squares (the selected one bigger and filled)
  const reps=[], small=S.tile*s<40*D; for(let a=-1;a<=Math.ceil(S.width/S.tile);a++)for(let b=-1;b<=Math.ceil(S.height/S.tile);b++)if(!small||!a&&!b)reps.push([a,b]);   // tiles under 40 px: on the first one only
  const each=(x,f)=>{for(const [a,b] of reps){x.setTransform(k,0,0,k,ox+a*S.tile*s,oy+b*S.tile*s); for(const sh of S.shapes)if(sh.pts.length)f(sh)}};
  if(S.shapes.length){const o=canvas(cv.width,cv.height), x=o.getContext('2d'); x.lineWidth=4*D/k; x.strokeStyle='#56b4e9';
    each(x,sh=>{trace(x,sh); x.stroke()}); x.globalCompositeOperation='destination-out'; x.fillStyle='#000'; each(x,sh=>{trace(x,sh); x.fill()});
    x.globalCompositeOperation='source-over'; x.fillStyle='#56b4e92e'; each(x,sh=>{trace(x,sh); x.fill()}); c.drawImage(o,0,0)}
  each(c,sh=>sh.pts.forEach((p,i)=>{const on=sel&&sel.s===sh&&sel.i===i, r=(on?6:4)*D/k; c.fillStyle=on?'#e69f00':'#0d0e10'; c.strokeStyle=on?'#000':'#56b4e9'; c.lineWidth=1.5*D/k; c.fillRect(p[0]-r,p[1]-r,2*r,2*r); c.strokeRect(p[0]-r,p[1]-r,2*r,2*r)}));
  c.restore(); c.setTransform(1,0,0,1,0,0);
  if(stamp&&S.image){const I=S.image, w=I.size*s, h=w*stamp.h/stamp.w, x=ox+(I.x*s)-w/2, y=oy+(I.y*s)-h/2;
    c.drawImage(stamp.cv,x,y,w,h); if(S.tool==='image'){c.lineWidth=D; c.setLineDash([5*D,4*D]); c.strokeStyle='#e69f00'; c.strokeRect(x,y,w,h); c.setLineDash([])}}}
// the relief as upright slices, seen from the right, 35 degrees off head-on (head-on, a wall of slices is mostly its gaps):
// each slice shows its right face (darker) and its cut edge (lighter). The far slices first, so the near ones cover them
function drawFins(c,R=relief()){const x=c.getContext('2d'), {nx,ny,dx,dy,z}=R, cs=Math.cos(.61), sn=Math.sin(.61), top=S.back+S.depth,
    w=S.width*cs+top*sn, s=.96*Math.min(c.width/w,c.height/S.height), ox=(c.width-w*s)/2+top*sn*s, oy=(c.height-S.height*s)/2, e=Math.max(1,S.thick*cs*s);
  x.setTransform(1,0,0,1,0,0); x.fillStyle='#0d0e10'; x.fillRect(0,0,c.width,c.height);
  for(let a=0;a+S.thick<=S.width+1e-6;a+=S.every){const i=Math.min(nx-1,Math.round((a+S.thick/2)/dx)), X=ox+(a+S.thick)*cs*s, P=[];
    for(let j=0;j<ny;j++)P.push([X-z[j*nx+i]*sn*s,oy+j*dy*s]);
    x.beginPath(); x.moveTo(X,oy); for(const p of P)x.lineTo(p[0],p[1]); x.lineTo(X,oy+S.height*s); x.closePath(); x.fillStyle='#8f6e47'; x.fill();
    x.beginPath(); P.forEach((p,k)=>k?x.lineTo(p[0],p[1]):x.moveTo(p[0],p[1])); for(let k=ny-1;k>=0;k--)x.lineTo(P[k][0]-e,P[k][1]); x.closePath(); x.fillStyle='#e1b478'; x.fill()}
  const gap=Math.max(0,S.every-S.thick);
  $('#pt_fins_h').textContent=`The wall as slices · ${Math.floor((S.width+gap)/S.every)}`;
  $('#pt_real').textContent=`The relief reaches ${R.real.toFixed(1)} mm of the ${S.depth} mm depth; the model is ${S.width} × ${S.height} × ${(S.back+R.real).toFixed(1)} mm.`}
// a cut through the middle of the wall, seen from above: the wall side at the bottom, true to scale (as much of the
// width as fits), so depth, smooth and transition show as they are. Under the dashed line is the slab
function drawCut(R){const x=cut.getContext('2d'), {nx,ny,dx,z}=R, j=ny>>1, H=cut.height, D=dense(), s=Math.min(cut.width/Math.min(S.width,240),(H-6*D)/(S.back+S.depth)),
    n=Math.min(nx,Math.floor(cut.width/s/dx)+2);
  x.fillStyle='#0d0e10'; x.fillRect(0,0,cut.width,H); x.beginPath(); x.moveTo(0,H);
  for(let i=0;i<n;i++)x.lineTo(i*dx*s,H-z[j*nx+i]*s);
  x.lineTo((n-1)*dx*s,H); x.closePath(); x.fillStyle='#e1b478'; x.fill();
  x.lineWidth=D; x.setLineDash([4*D,3*D]); x.strokeStyle='#0d0e10'; x.beginPath(); x.moveTo(0,H-S.back*s); x.lineTo(cut.width,H-S.back*s); x.stroke(); x.setLineDash([]);
  if(S.back*s>12*D){x.fillStyle='#0d0e10'; x.font=`${10*D}px sans-serif`; x.fillText('slab',4*D,H-3*D)}
  $('#pt_cut_h').textContent=`Cut through the middle, from above, true to scale: ${Math.round(Math.min(S.width,cut.width/s))} mm of the width.`}
const HINT={disturb:'Drag = disturb · right-drag = erase',erase:'Drag = erase',poly:'Polygon: click points, Enter to finish · drag a point to move it · Delete removes the selected point',
  line:'Line: click points, Enter to finish · select a point and move the brush to set its width',image:'Drag the image to move it · drop another image to replace it'};
// the pattern every frame; the relief (both views as slices, and the cut) at most every 120 ms, every 400 ms while it grows
function draw(){dirty=false; draws++; drawn=performance.now(); if(view==='pattern')drawPattern();
  const now=performance.now(); if(dueAt&&now-finAt>(S.run?400:120)){dueAt=0; finAt=now; const R=relief(); drawFins(fins,R); drawCut(R); if(view==='fins')drawFins(cv,R)}}
const touch=()=>{dirty=true; dueAt=dueAt||performance.now()};
function frame(){if(!dlg.open){loop=0;return} if(S.run){steps(STEPS); touch()}
  if(dirty||dueAt||performance.now()-drawn>500)draw();   // only after a change: a paused pop-up redrew its canvas 60 times a second. ponytail: twice a second regardless, so no path can leave the picture stale
  loop=requestAnimationFrame(frame)}

function syncImage(){$('#pt_isize').value=S.image?.size??200; $('#pt_isize_v').textContent=S.image?Math.round(S.image.size):'–';
  $('#pt_isize').disabled=$('#pt_noimg').disabled=!S.image; $('[data-tool="image"]').disabled=!S.image; if(!S.image&&S.tool==='image')S.tool='disturb'}
function sync(){dirty=true; $('#pt_start').value=S.start; $('#pt_run').textContent=S.run?'❚❚ pause':'▶ run'; for(const k of ['run','feed','kill','noise'])$('#pt_'+k).disabled=!grows(); $('#pt_smooth').checked=S.smooth; $('#pt_raised').checked=S.raised; $('#pt_connect').value=S.connect;
  for(const k of ['feed','kill','noise','brush','tile','round','transition','depth','back']){$('#pt_'+k).value=S[k]; $(`#pt_${k}_v`).textContent=S[k]}
  for(const k of ['width','height','every','thick'])$('#pt_'+k).value=S[k];
  for(const b of dlg.querySelectorAll('[data-tool]'))b.setAttribute('aria-pressed',b.dataset.tool===S.tool);
  for(const b of dlg.querySelectorAll('[data-view]'))b.setAttribute('aria-pressed',b.dataset.view===view);
  $('#pt_hint').textContent=(view==='pattern'?`Tool: ${S.tool==='poly'?'polygon':S.tool==='image'?'move image':S.tool}. ${HINT[S.tool]}. `:'The relief as slices, seen from the right side. ')+(S.run?'The pattern keeps growing while you work.':grows()?'Growth is paused.':'');
  $('#pt_undo').disabled=!undo.length; syncImage()}

export async function openPattern(){
  if(dlg.open)return;
  const first=()=>{fresh('fingerprints',1); steps(400); S.thick=lim('thick',+state.thickness||3); S.every=lim('every',+(S.thick+Math.max(+state.space||0,12)).toFixed(2))};   // the technique's slices, not closer than a screw needs between two (rails)
  if(ST.pattern&&ST.pattern.id!==S.id)try{await restore(ST.pattern)}catch(e){Object.assign(S,{shapes:[],mask:null,image:null}); stamp=null; first()}   // the opened project's, or the one before a refresh
  else if(!started)first();
  started=true;
  dlg.showModal(); [cv,fins,cut].forEach(sizeTo);
  cv.focus({preventScroll:true}); sync(); dueAt=1; finAt=0; if(!loop)loop=requestAnimationFrame(frame)}
// the STL goes in through the upload box: its change handler is the one way a model enters (slice, library, projects).
// The technique first, as an example's preset does: a plaque on the relief's flat back, its slices upright side by side,
// held by rails on a wall (no plate: one as large as the wall does not fit the sheet it was drawn for), sliced as the
// pop-up shows them
async function use(){const R=relief(), f=new File([stl(R)],`pattern-${S.start}.stl`,{type:'model/stl'});
  dlg.close(); setMode('plaque'); for(const p of ST.mode.params)state[p.name]=structuredClone(p.default);   // the page keeps a setting by name: a plate thickness or a sink left by the last model is not this wall's
  Object.assign(state,{back:'+y',axis:'x',layout:'parallel',hold:'rails',distribution:'distance',thickness:S.thick,space:+(S.every-S.thick).toFixed(2),
    rail_layers:2,trim_thin:true});   // rails of two sheets, one on the other; a slice that grazes the edge of an ink line ends in a tip a few mm long: trimmed, and the notes say so
  const dt=new DataTransfer(); dt.items.add(f); const box=$('#file'); box.files=dt.files; box.dispatchEvent(new Event('change',{bubbles:true}));
  return R}

// ---- the controls
$('#patopen').onclick=()=>openPattern();
$('#pt_close').onclick=$('#pt_cancel').onclick=()=>dlg.close();
new ResizeObserver(()=>{if(dlg.open&&[cv,fins,cut].map(sizeTo).some(Boolean)){dueAt=1; finAt=0; touch()}}).observe(cv);   // another window size or zoom: the canvases keep the screen's px
for(const e of ['pointermove','pointerdown','pointerup','keydown','input','change','click'])dlg.addEventListener(e,()=>{dirty=true},true);   // every action redraws
$('#pt_use').onclick=()=>use();
dlg.addEventListener('close',()=>{S.run=false; ST.pattern=saved(); S.id=ST.pattern.id});   // closed in any way, the work stays
$('#pt_start').onchange=e=>{remember(); fresh(e.target.value); sync(); touch()};
$('#pt_new').onclick=()=>{remember(); fresh(S.start); sync(); touch()};
$('#pt_run').onclick=()=>{S.run=!S.run; sync()};
dlg.addEventListener('input',e=>{const t=e.target, k=t.id.slice(3); if(!t.id.startsWith('pt_')||t.type==='file'||k==='start')return;   // the list's own change handler takes an undo step first
  if(k==='isize'){if(S.image){S.image.size=+t.value; $('#pt_isize_v').textContent=t.value} return touch()}
  if(t.type==='checkbox')S[k]=t.checked; else if(t.tagName==='SELECT')S[k]=t.value; else if(t.value!=='')S[k]=lim(k,+t.value); else return;
  if(k==='smooth')shapesChanged();
  if(k==='brush'&&sel?.s.type==='line'){if(!drag){remember(); drag={width:true}} sel.s.pts[sel.i][2]=S.brush}   // the pattern follows when the slider is let go
  const o=$(`#pt_${k}_v`); if(o)o.textContent=t.value; touch()});
dlg.addEventListener('change',e=>{if(drag?.width){drag=null; shapesChanged()} if(e.target.type==='number')sync()});   // the box shows the value in use
for(const b of dlg.querySelectorAll('[data-tool]'))b.onclick=()=>{S.tool=b.dataset.tool; cur=null; sync()};
for(const b of dlg.querySelectorAll('[data-view]'))b.onclick=()=>{view=b.dataset.view; finAt=0; touch(); sync()};
const finish=()=>{cur=null; sel=null; shapesChanged()};
$('#pt_finish').onclick=finish;
$('#pt_undo').onclick=back;
$('#pt_clear').onclick=()=>{remember(); S.shapes=[]; cur=sel=null; shapesChanged()};
$('#pt_img').onclick=()=>$('#pt_file').click();
const readImage=async f=>{if(!f||!f.type.startsWith('image/'))return; remember();
  try{await loadImage(await new Promise((ok,no)=>{const r=new FileReader(); r.onload=()=>ok(r.result); r.onerror=()=>no(r.error); r.readAsDataURL(f)})); S.tool='image'; sync()}
  catch(e){undo.pop(); sync(); $('#pt_hint').textContent=`✕ ${f.name} cannot be used: ${e.message}. Use an image with a dark shape on a light or clear background.`}};
$('#pt_file').onchange=e=>{readImage(e.target.files[0]); e.target.value=''};
$('#pt_noimg').onclick=()=>{remember(); S.image=null; stamp=null; sync(); touch()};
dlg.addEventListener('dragover',e=>e.preventDefault());   // all of the pop-up: dropped beside the canvas, the browser would open the image over the page
dlg.addEventListener('drop',e=>{e.preventDefault(); readImage(e.dataTransfer.files[0])});
// at the window, before the app's own keys: Ctrl+Z here takes back a stroke, never a setting behind the pop-up
addEventListener('keydown',e=>{if(!dlg.open)return; e.stopPropagation(); if(e.target.type==='number')return;
  if(e.key==='Enter'&&e.target.tagName!=='BUTTON'&&e.target.tagName!=='SELECT'){e.preventDefault(); finish()}
  if((e.key==='Delete'||e.key==='Backspace')&&sel){remember(); sel.s.pts.splice(sel.i,1); if(!sel.s.pts.length)S.shapes.splice(S.shapes.indexOf(sel.s),1); if(cur&&!cur.pts.length)cur=null; sel=null; shapesChanged()}
  if(e.key==='z'&&(e.ctrlKey||e.metaKey)){e.preventDefault(); back()}},true);

// pointer: wall mm, then tile px (the tile repeats every S.tile mm)
const wallAt=e=>{const r=cv.getBoundingClientRect(), {s,ox,oy}=fit(cv); return [((e.clientX-r.left)*cv.width/r.width-ox)/s,((e.clientY-r.top)*cv.height/r.height-oy)/s]};
const tileAt=([x,y])=>[x*N/S.tile,y*N/S.tile];
function hitPoint(x,y){const tol=8*dense()*N/S.tile/fit(cv).s;
  for(const s of S.shapes)for(let i=0;i<s.pts.length;i++)if(Math.hypot(wrapD(x-s.pts[i][0],N),wrapD(y-s.pts[i][1],N))<tol)return {s,i};
  return null}
// on a paused pattern a stroke is as strong as the pattern's own ink: at 1, ink() would scale the rest under the threshold
const inkLevel=()=>S.run?1:S.v.reduce((a,b)=>Math.max(a,b),0)||1;
function stroke(x,y,val){const r=S.brush/2, [x0,y0]=lastP||[x,y], n=Math.max(1,Math.ceil(Math.hypot(x-x0,y-y0)/Math.max(r,1)));
  for(let i=1;i<=n;i++)paint(x0+(x-x0)*i/n,y0+(y-y0)*i/n,r,val);   // points filled in between events: a fast drag stays continuous
  lastP=[x,y]; touch()}
cv.addEventListener('contextmenu',e=>e.preventDefault());
cv.addEventListener('pointerdown',e=>{if(view!=='pattern')return; cv.setPointerCapture(e.pointerId); const w=wallAt(e), [x,y]=tileAt(w);
  if(e.button===2||S.tool==='disturb'||S.tool==='erase'){remember(); lastP=null; drag={paint:e.button===2||S.tool==='erase'?0:inkLevel()}; return stroke(x,y,drag.paint)}
  if(S.tool==='image'){if(S.image){remember(); drag={image:[w[0]-S.image.x,w[1]-S.image.y]}} return}
  const h=hitPoint(x,y); remember();
  if(h){sel=h; drag={pt:h}}
  else{if(!cur||cur.type!==S.tool){cur={type:S.tool,pts:[]}; S.shapes.push(cur)}
    const p=cur.pts.at(-1), q=p?[p[0]+wrapD(x-p[0],N),p[1]+wrapD(y-p[1],N)]:[mod(x,N),mod(y,N)];   // the next point beside the last, not a tile away
    cur.pts.push([...q,S.brush]); sel={s:cur,i:cur.pts.length-1}}
  shapesChanged()});
cv.addEventListener('pointermove',e=>{if(!drag||!e.buttons)return; const w=wallAt(e), [x,y]=tileAt(w);
  if('paint' in drag)stroke(x,y,drag.paint);
  else if(drag.image){S.image.x=w[0]-drag.image[0]; S.image.y=w[1]-drag.image[1]; touch()}
  else if(drag.pt){const p=drag.pt.s.pts[drag.pt.i]; p[0]+=wrapD(x-p[0],N); p[1]+=wrapD(y-p[1],N)}});
cv.addEventListener('pointerup',()=>{if(drag?.pt)shapesChanged(); drag=null; lastP=null});

// test hook (window.__t.pattern): the page's own code, driven without the animation clock
export const patternNow={open:openPattern,use:async()=>({real:(await use()).real}),
  reset:(start,sd)=>{fresh(start,sd); S.run=false; sync()},grow:k=>{S.run=false; steps(k); sync(); draw()},pause:()=>{S.run=false; sync()},draws:()=>draws,paint:()=>{const t0=performance.now(); drawPattern(); return performance.now()-t0},backing:()=>[cv,fins,cut].map(c=>[c.width,c.clientWidth]),
  ink:()=>Array.from(ink()),v:()=>Array.from(S.v),mask:()=>S.mask&&Array.from(S.mask),settings:()=>Object.fromEntries(SETTINGS.map(k=>[k,S[k]])),shapes:()=>structuredClone(S.shapes),image:()=>S.image&&{...S.image},
  setV:a=>{S.v.set(a); S.u.set(a.map(x=>1-x/2)); touch()},   // a tile of the test's own (N x N, rows from the top)
  relief:()=>{const R=relief(); return {nx:R.nx,ny:R.ny,dx:R.dx,real:R.real,z:Array.from(R.z)}},
  screen:(x,y)=>{const r=cv.getBoundingClientRect(), {s,ox,oy}=fit(cv); return [r.left+(ox+x*s)*r.width/cv.width,r.top+(oy+y*s)*r.height/cv.height]},   // wall mm → the pixel to click
  forget:()=>{Object.assign(S,OPENS,{shapes:[],mask:null,image:null,id:null,tool:'disturb'}); stamp=cur=sel=null; undo=[]; view='pattern'; started=false; ST.pattern=null},N,   // as on a first visit
 
  bench:(n,k)=>{const keep={u:S.u,v:S.v,u2:S.u2,v2:S.v2,mask:S.mask,noise:S.noise}, a=()=>new Float32Array(n*n);   // steps per second of the real kernel on an n x n tile
    Object.assign(S,{u:a().fill(1),v:a(),u2:a(),v2:a(),mask:null,noise:0}); for(let i=0;i<n*n;i+=97)S.v[i]=1;
    const t0=performance.now(); steps(k); const r=k/((performance.now()-t0)/1000); Object.assign(S,keep); return r}};
