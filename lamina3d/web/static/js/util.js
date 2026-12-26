// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
export const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
// this tab's own id: everything it slices lives under it on the server, so people sharing one server never meet.
// sessionStorage keeps it across a refresh but not into another tab; getRandomValues (not randomUUID) so it also
// works over plain http on a LAN.
export const CLIENT=sessionStorage.client||(sessionStorage.client=[...crypto.getRandomValues(new Uint8Array(16))].map(b=>b.toString(16).padStart(2,'0')).join(''));
// what this browser saved: a list, or names -> values with nothing else in it (a project may name a material `constructor`)
export const ls=(k,d)=>{let v=d;try{v=JSON.parse(localStorage.getItem(k))??d}catch(e){}return v&&Object.getPrototypeOf(v)===Object.prototype?Object.assign(Object.create(null),v):v}, lsSet=(k,v)=>localStorage.setItem(k,JSON.stringify(v));

export const nice=n=>n.replace(/_/g,' ');
// a value from a project file is somebody else's text once a bug report is opened: it goes into the form as text, never as markup
export const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// the line is cut to fit the top bar: the whole of it is on hover
export function status(s,kind){const el=$('#status');el.textContent=el.title=s;$('#dot').className=kind||''}
