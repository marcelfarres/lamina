// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Marcel Farres and contributors. https://github.com/marcelfarres/lamina
export const state={};   // the form's values: mutated in place, never reassigned
// Everything that is reassigned while the page runs, and read or written from more than one module: ES modules cannot
// reassign another module's binding, so these are properties of one shared object.
export const ST={
  MODES:[],
  PROJECT_VERSION:0,
  mode:null,
  job:null,
  example:'',   // the bundled example last opened (the session and api/slice carry its name)
  // {name, rev, snap, file, store, mtime}: what this tab opened or last saved (library.js); null for an upload. Mirrored in
  // sessionStorage on every change, whoever makes it, so a refresh restores it and a stale copy never outlives it
  _saved:null,
  get saved(){return this._saved},
  set saved(v){this._saved=v;try{sessionStorage.lamina_saved=JSON.stringify(v)}catch(e){}},
  // the pattern pop-up's work as it was last closed (pattern.js): saved with the project, not a setting, so it stays out of
  // the slice request and the undo steps. Mirrored as `saved` is, so a refresh keeps it
  _pattern:null,
  get pattern(){return this._pattern},
  set pattern(v){this._pattern=v;try{sessionStorage.lamina_pattern=JSON.stringify(v)}catch(e){}},
  plan:null,
  seq:0,
  timer:null,
  pendingFile:null,
  srcFile:null,
  unit:'mm',
  selected:null,
  also:[],   // the slices picked beside the selected one (ctrl-click): they take the same material and thickness
  busy:false,
  busySince:0,
  trail:[],
  trailT0:Date.now(),
  fresh:'', older:false,
  ghostLive:false,
  failed:'',      // why the last slice failed, '' when it did not
  paired:false,   // an assistant is paired with this tab (assistant.js)
  fitted:false,
  dirty:true,
  light:()=>{},   // js/light.js puts its own here: the lights are set again (the parts moved, another tab is on show)
  countUse:()=>{}};
