/* BALM swarm spatial lane — Health Review conference room.
 * A Three.js room (warm oak, deep-green oval table, gold accents, daylight
 * windows/slats, custom chairs and seat figures) driven ONLY by real run
 * frames: phase changes, active seats, consultation links and focus are the
 * animation; nothing moves when nothing happens. The 3D engine is loaded via
 * dynamic import at mount, never statically, and only if WebGL exists;
 * otherwise a meaningful text + button fallback stays. Seat selection is
 * click- and keyboard-accessible; every label is plain text (never baked
 * into textures). No remote assets, no storage, no HTML strings.
 * Parent owns page wiring; CSS lives in spatial.css (imported by parent). */

import { h, el } from '../../kit/balm.js';

const MAX_SEATS = 24;          /* layout stays safe far past the 15-seat bound */
const RING_COLORS = {
  done: 0x2f7d5b, active: 0xc9a227, waiting: 0x8d8577,
  failed: 0xa33d3d, speaking: 0xc9a227, '': 0x6f7f8c,
};
const FALLBACK_RING = 0x6f7f8c;

/* ------------------------------------------------------------------ geometry */

/** Even placement of n reviewers around the long oval table, facing centre. */
export function seatLayout(n) {
  const count = Math.max(0, Math.min(MAX_SEATS, Number.isFinite(+n) ? Math.floor(+n) : 0));
  const a = 5.55, b = 3.32, out = [];
  for (let i = 0; i < count; i += 1) {
    const theta = Math.PI / 4 + (i / count) * Math.PI * 2;
    const x = a * Math.cos(theta);
    const z = b * Math.sin(theta);
    out.push({ x, z, angle: Math.atan2(x, z) });
  }
  return out;
}

/* ------------------------------------------------------------- view model */

function textOr(v, d) { return typeof v === 'string' && v !== '' ? v : d; }
function intOr(v) {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

/** Normalize any (even missing/garbage) frame into a safe render model. */
export function spatialVM(frame) {
  const f = frame && typeof frame === 'object' ? frame : {};
  const rawSeats = Array.isArray(f.seats) ? f.seats : [];
  const seats = [];
  const roles = new Set();
  rawSeats.slice(0, MAX_SEATS).forEach((s, i) => {
    const o = s && typeof s === 'object' ? s : {};
    const hasRole = o.role !== null && o.role !== undefined && String(o.role) !== '';
    const role = hasRole ? String(o.role) : `__seat${i + 1}`;
    if (roles.has(role)) return;                       /* first of duplicates wins */
    roles.add(role);
    seats.push({
      role,
      label: textOr(o.label, hasRole ? String(o.role) : `Seat ${seats.length + 1}`),
      status: typeof o.status === 'string' ? o.status.toLowerCase() : '',
      claims: intOr(o.claims),
      index: seats.length,
    });
  });
  const pos = seatLayout(seats.length);
  const activeRoles = new Set(Array.isArray(f.active) ? f.active.map(String) : []);
  for (const [i, s] of seats.entries()) {
    s.x = pos[i].x; s.z = pos[i].z; s.angle = pos[i].angle;
    s.active = activeRoles.has(s.role);
  }
  const selected = typeof f.selected === 'string' && roles.has(f.selected) ? f.selected : null;
  const links = (Array.isArray(f.links) ? f.links : []).map((l) => {
    const o = l && typeof l === 'object' ? l : {};
    const from = o.from === null || o.from === undefined ? '' : String(o.from);
    const to = o.to === null || o.to === undefined ? '' : String(o.to);
    return { from, to, valid: roles.has(from) && roles.has(to) && from !== to };
  });
  const evidence = (Array.isArray(f.evidence) ? f.evidence : []).map((e, i) => {
    const o = e && typeof e === 'object' ? e : {};
    return {
      id: o.id === null || o.id === undefined ? String(i) : String(o.id),
      label: o.label === null || o.label === undefined ? '' : String(o.label),
      detail: typeof o.detail==='string'?o.detail:'',
    };
  });
  return {
    seats,
    links,
    evidence,
    selected,
    active: seats.filter((s) => s.active).map((s) => s.role),
    activeCount: seats.filter((s) => s.active).length,
    phase: typeof f.phase === 'string' ? f.phase : '',
    guided: f.guided === true,
    seatCount: seats.length,
    linkCount: links.filter((l) => l.valid).length,
  };
}

/* ------------------------------------------------------------------- mount */

/**
 * mountSpatial(root, {signal, onSelect, reduced}) -> {update(frame), dispose()}
 * Synchronous. root.dataset.scene becomes 'ready' after the first WebGL
 * render or 'fallback' when 3D is unavailable (fallback is sticky).
 */
export function mountSpatial(root, opts = {}) {
  if (!root) throw new TypeError('mountSpatial: root required');
  const onSelect = typeof opts.onSelect === 'function' ? opts.onSelect : null;
  const reduced = opts.reduced === true ||
    (typeof globalThis.matchMedia === 'function' &&
     globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches);

  let disposed = false;
  let vm = spatialVM({});
  let raf = 0;
  const tweens = [];
  const cleanups = [];
  const addedClasses = [];
  let three = null, renderer = null, scene = null, camera = null, sun = null;
  let seatGroup = null, linkGroup = null;
  const seatObjs = [];                    /* {group, ringMat, figureMat, baseY} */
  const disposables = new Set();          /* geometries + materials to release  */
  const openEvidence = new Set();
  let focusIndex = -1;
  let last = { phase: null, activeKey: '', linksKey: '', selected: null, seatKey: '' };
  const cameraDefault = { theta: 0, phi: 0.95, radius: 12 };
  const cam = { ...cameraDefault };

  for (const c of ['sp-root', 'sp-fallback']) {
    if (!root.classList.contains(c)) { root.classList.add(c); addedClasses.push(c); }
  }

  /* ---- shell (exists in both modes; fallback layer is the a11y layer) ---- */
  const canvasBox = h('div', { class: 'sp-canvasbox' });
  const controls = h('div', { class: 'sp-controls', role: 'group', 'aria-label': 'Room camera controls' });
  const ctrlDefs = [
    ['zoom-in', 'Zoom in', '+'], ['zoom-out', 'Zoom out', '\u2212'],
    ['rotate-left', 'Rotate left', '\u21BA'], ['rotate-right', 'Rotate right', '\u21BB'],
    ['focus-selected', 'Focus selected reviewer', '\u25CE'], ['reset-view', 'Reset view', '\u2302'],
  ];
  for (const [act, label, glyph] of ctrlDefs) {
    const b = h('button', { type: 'button', class: 'sp-ctrl', 'data-act': act, 'aria-label': label }, glyph);
    b.addEventListener('click', () => control(act));
    controls.appendChild(b);
  }
  const stage = h('div', { class: 'sp-stage' }, canvasBox, controls);
  const status = h('p', { class: 'sp-phase', 'aria-live': 'polite' }, 'Standby — preparing the room.');
  const hint = h('p', { class: 'sp-hint' },
    'Arrow keys move between reviewers; Enter opens one.');
  const seatList = h('div', { class: 'sp-seatlist', role: 'group', 'aria-label': 'Reviewers in the room' });
  seatList.addEventListener('keydown', onSeatKeys);
  const linksEl = h('p', { class: 'sp-links' });
  const evidenceWrap = h('div', { class: 'sp-evidence' });
  root.appendChild(stage);
  root.appendChild(status);
  root.appendChild(h('div', { class: 'sp-fallback-body' }, hint, seatList, linksEl, evidenceWrap));

  const on = (target, type, fn, options) => {
    target.addEventListener(type, fn, options);
    cleanups.push(() => target.removeEventListener(type, fn, options));
  };

  /* ---- WebGL: dynamic import on mount only ---- */
  const canvas = document.createElement('canvas');
  canvas.setAttribute('class', 'sp-canvas');
  tryMount3D();
  function tryMount3D() {
    let gl = null;
    try {
      if (canvas.getContext) gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
    } catch (e) { gl = null; }
    if (!gl) { stage.hidden=true;setScene('fallback'); return; }
    import(new URL('./vendor/three.module.min.js', import.meta.url))
      .then((mod) => { if (!disposed) buildRoom(mod, canvas); })
      .catch(() => { if (!disposed) setScene('fallback'); });
  }
  function setScene(v) {
    if (root.getAttribute('data-scene') !== 'fallback') root.setAttribute('data-scene', v);
    if (v === 'ready') root.classList.remove('sp-fallback');
    else if (v==='fallback'){root.classList.add('sp-fallback');stage.hidden=true;hint.textContent='3D unavailable. Use the reviewer list. Arrow keys move; Enter opens a reviewer.';}
  }

  /* ---- resize (contained, guards zero and disposed) ---- */
  function sizeTo() {
    if (!renderer || disposed) return;
    const w = Math.max(1, (canvasBox.clientWidth || 0) || 640);
    const hgt = Math.max(1, (canvasBox.clientHeight || 0) || 420);
    renderer.setSize(w, hgt, false);
    camera.aspect = w / hgt;
    camera.fov = Math.max(43, Math.min(82, 2 * Math.atan(6.95 / (12 * camera.aspect)) * 180 / Math.PI));
    camera.updateProjectionMatrix();
    paint(); // setSize clears the framebuffer, including the first resize notification
  }
  if (typeof globalThis.window !== 'undefined' && globalThis.window.addEventListener) {
    on(globalThis.window, 'resize', sizeTo);
  }
  if (typeof globalThis.ResizeObserver === 'function') {
    const ro = new globalThis.ResizeObserver(() => sizeTo());
    ro.observe(canvasBox);
    cleanups.push(() => ro.disconnect());
  }

  /* ---- tiny event-driven tween pump: RAF only while tweens are pending ---- */
  function startPump() {
    if (raf || typeof globalThis.requestAnimationFrame !== 'function') return;
    const step = () => {
      raf = 0;
      if (disposed) { tweens.length = 0; return; }
      const now = Date.now();
      for (let i = tweens.length - 1; i >= 0; i -= 1) {
        const t = tweens[i];
        const k = t.dur <= 0 ? 1 : Math.min(1, (now - t.start) / t.dur);
        t.apply(k);
        if (k >= 1) tweens.splice(i, 1);
      }
      paint();
      if (tweens.length && !disposed) {
        raf = globalThis.requestAnimationFrame(step);
      }
    };
    raf = globalThis.requestAnimationFrame(step);
  }
  function tween(dur, apply) {
    if (disposed) return;
    if (reduced || typeof globalThis.requestAnimationFrame !== 'function') { apply(1); paint(); return; }
    tweens.push({ start: Date.now(), dur: Math.max(1, dur), apply });
    startPump();
  }
  function paint() {
    if (renderer && scene && camera && !disposed) renderer.render(scene, camera);
  }

  /* ---- three.js room ---- */
  function track(...objs) { for (const o of objs) if (o) disposables.add(o); }
  function stdMat(mod, params) {
    const m = new mod.MeshStandardMaterial(params);
    track(m);
    return m;
  }
  function box(mod, w, d, hh, mat, x, y, z) {
    const g = new mod.BoxGeometry(w, hh * 2, d);
    track(g);
    const m = new mod.Mesh(g, mat);
    m.position.set(x, y, z);
    return m;
  }
  function buildRoom(mod, canvasEl) {
    three = mod;
    renderer = new mod.WebGLRenderer({ canvas: canvasEl, antialias: true, alpha: false });
    renderer.setClearColor(0xf2e8d5, 1);
    canvasBox.insertBefore(canvasEl, canvasBox.firstChild);
    scene = new mod.Scene();
    camera = new mod.PerspectiveCamera(45, 1, 0.1, 120);
    scene.add(new mod.AmbientLight(0xfff4e2, 0.35));
    const hemi = new mod.HemisphereLight(0xfff3e0, 0x8a6a45, 0.55);
    scene.add(hemi);
    sun = new mod.DirectionalLight(0xfff6e8, 1.0);
    sun.position.set(5.5, 7.5, -3.5);
    scene.add(sun);

    const oak = stdMat(mod, { color: 0xb8895a, roughness: 0.8 });
    const oakDark = stdMat(mod, { color: 0x9a6b42, roughness: 0.75 });
    const walnut = stdMat(mod, { color: 0x5b3a24, roughness: 0.7 });
    const wall = stdMat(mod, { color: 0xf1e6d0, roughness: 0.95 });
    const wallSide = stdMat(mod, { color: 0xe7d9bf, roughness: 0.95 });
    const gold = stdMat(mod, { color: 0xc9a227, roughness: 0.35, metalness: 0.6 });
    const green = stdMat(mod, { color: 0x1e4d38, roughness: 0.55 });
    const paper = stdMat(mod, { color: 0xfdfaf2, roughness: 0.9 });
    const daylight = stdMat(mod, { color: 0xdff0f7, roughness: 0.4, emissive: 0xbfe3f2, emissiveIntensity: 0.65 });

    scene.add(box(mod, 18, 12, 0.15, oak, 0, -0.15, 0));               /* floor */
    const backWall = box(mod, 18, 0.3, 3, wall, 0, 3, -6);              /* daylight wall */
    scene.add(backWall);
    scene.add(box(mod, 18, 0.36, 0.5, oakDark, 0, 0.5, -5.95));         /* wainscot */
    scene.add(box(mod, 0.3, 12, 3, wallSide, -9, 3, 0));
    scene.add(box(mod, 0.3, 12, 3, wallSide, 9, 3, 0));
    for (const wx of [-5.2, 0, 5.2]) {                                  /* windows + slats */
      scene.add(box(mod, 3.2, 0.1, 1.1, daylight, wx, 3.2, -5.82));
      for (let sx = -1.4; sx <= 1.41; sx += 0.55) {
        scene.add(box(mod, 0.06, 0.16, 1.15, oakDark, wx + sx, 3.2, -5.75));
      }
      scene.add(box(mod, 3.5, 0.14, 0.07, oakDark, wx, 4.35, -5.78));
      scene.add(box(mod, 3.5, 0.14, 0.07, oakDark, wx, 2.05, -5.78));
    }

    /* long oval table: deep green top, gold rim, walnut pedestal */
    const rimG = new mod.CylinderGeometry(1, 1, 0.10, 48);
    track(rimG);
    const rim = new mod.Mesh(rimG, gold);
    rim.scale.set(5.0, 1, 2.8); rim.position.y = 0.95;
    scene.add(rim);
    const topG = new mod.CylinderGeometry(1, 1, 0.18, 48);
    track(topG);
    const top = new mod.Mesh(topG, green);
    top.scale.set(4.9, 1, 2.7); top.position.y = 1.04;
    scene.add(top);
    const pedG = new mod.CylinderGeometry(1, 1.25, 0.85, 32);
    track(pedG);
    const ped = new mod.Mesh(pedG, walnut);
    ped.scale.set(2.6, 1, 1.35); ped.position.y = 0.45;
    scene.add(ped);

    /* central documents with a gold band — the review packet on the table */
    const docAngles = [-0.22, 0.1, 0.02];
    docAngles.forEach((rz, i) => {
      const doc = box(mod, 0.72, 0.52, 0.015, paper, -0.06 * i, 1.15 + i * 0.03, 0.05 * i);
      doc.rotation.y = rz;
      scene.add(doc);
    });
    scene.add(box(mod, 0.72, 0.09, 0.017, gold, 0.18, 1.21, -0.09));

    seatGroup = new mod.Group();
    linkGroup = new mod.Group();
    scene.add(seatGroup, linkGroup);
    applyCamera();
    sizeTo();
    applyScene(vm); // the initial view can arrive before the dynamic import resolves
    setScene('ready');
    const ray = new mod.Raycaster();
    on(canvasEl,'click',event=>{
      const r=canvasEl.getBoundingClientRect();
      if(!r.width||!r.height||disposed)return;
      ray.setFromCamera(new mod.Vector2((event.clientX-r.left)*2/r.width-1,1-(event.clientY-r.top)*2/r.height),camera);
      const hit=ray.intersectObjects(seatGroup.children,true)[0];
      const i=seatObjs.findIndex(o=>o.group===hit?.object?.parent);
      if(i>=0)select(vm.seats[i].role);
    });
    on(canvasEl,'webglcontextlost',()=>{ if(!disposed){setScene('fallback');stage.hidden=true;} });
  }
  function applyCamera() {
    if (!camera) return;
    const r = cam.radius, sp = Math.sin(cam.phi);
    camera.position.set(r * sp * Math.sin(cam.theta), Math.max(0.8, r * Math.cos(cam.phi) + 1.2), r * sp * Math.cos(cam.theta));
    camera.lookAt(0, 1, 0);
  }
  function control(act) {
    if (disposed) return;
    if (act === 'zoom-in') cam.radius = Math.max(7, cam.radius - 1);
    else if (act === 'zoom-out') cam.radius = Math.min(18, cam.radius + 1);
    else if (act === 'rotate-left') cam.theta = Math.max(-1.2, cam.theta - 0.25);
    else if (act === 'rotate-right') cam.theta = Math.min(1.2, cam.theta + 0.25);
    else if (act === 'reset-view') Object.assign(cam, cameraDefault);
    else if (act === 'focus-selected') focusSelected(true);
    applyCamera();
    paint();
  }
  function focusSelected(manual) {
    const s = vm.seats.find((x) => x.role === vm.selected);
    if (!s || !camera) return;
    const goal = { theta: Math.max(-0.87, Math.min(0.87, Math.atan2(s.x, s.z))), phi: 0.81, radius: manual ? 10.8 : 12 };
    const from = { ...cam };
    tween(450, (k) => {
      const e = k * (2 - k);                       /* ease-out */
      cam.theta = from.theta + (goal.theta - from.theta) * e;
      cam.phi = from.phi + (goal.phi - from.phi) * e;
      cam.radius = from.radius + (goal.radius - from.radius) * e;
      applyCamera();
    });
  }
  function ringColor(status, active) {
    if (active) return RING_COLORS.active;
    return Object.prototype.hasOwnProperty.call(RING_COLORS, status) ? RING_COLORS[status] : FALLBACK_RING;
  }
  function buildSeats() {
    if (!three || !seatGroup) return;
    seatGroup.traverse(obj=>{ for(const item of [obj.geometry,obj.material]) if(item && disposables.delete(item))item.dispose(); });
    seatGroup.clear?.();
    seatObjs.length = 0;
    const mod = three;
    const seatWood = stdMat(mod, { color: 0x9a6b42, roughness: 0.7 });
    const seatPad = stdMat(mod, { color: 0x1e4d38, roughness: 0.6 });
    const gold = stdMat(mod, { color: 0xc9a227, roughness: 0.35, metalness: 0.6 });
    const legG = new mod.CylinderGeometry(0.035, 0.035, 0.62, 10);
    const panG = new mod.BoxGeometry(0.62, 0.10, 0.6);
    const backG = new mod.BoxGeometry(0.62, 0.9, 0.09);
    const bodyG = new mod.CylinderGeometry(0.17, 0.24, 0.62, 14);
    const headG = new mod.SphereGeometry(0.14, 14, 10);
    const ringG = new mod.TorusGeometry(0.34, 0.05, 8, 26);
    track(legG, panG, backG, bodyG, headG, ringG);
    for (const s of vm.seats) {
      const p = seatLayout(vm.seats.length)[s.index];
      const g = new mod.Group();
      g.position.set(p.x, 0, p.z);
      g.rotation.y = p.angle + Math.PI;            /* face the table centre */
      const pan = new mod.Mesh(panG, seatPad); pan.position.y = 0.65;
      const back = new mod.Mesh(backG, seatWood);
      back.position.set(0, 1.1, -0.28); back.rotation.x = -0.12;
      const bodyMat = stdMat(mod, { color: 0x4a5a4e, roughness: 0.8 });
      const body = new mod.Mesh(bodyG, bodyMat); body.position.y = 1.02;
      const head = new mod.Mesh(headG, bodyMat); head.position.y = 1.48;
      const ringMat = stdMat(mod, { color: ringColor(s.status, s.active), roughness: 0.4, metalness: 0.3 });
      const ring = new mod.Mesh(ringG, ringMat);
      ring.rotation.x = Math.PI / 2; ring.position.y = 0.04;
      const plate = new mod.Mesh(new mod.BoxGeometry(0.5, 0.06, 0.16), gold);
      track(plate.geometry);
      plate.position.set(0, 1.16, 0.62);
      g.add(pan, back, body, head, ring, plate);
      for (const [lx, lz] of [[0.24, 0.24], [-0.24, 0.24], [0.24, -0.24], [-0.24, -0.24]]) {
        const leg = new mod.Mesh(legG, seatWood);
        leg.position.set(lx, 0.31, lz);
        g.add(leg);
      }
      seatGroup.add(g);
      seatObjs.push({ group: g, ring, ringMat, bodyMat, baseScale: 1 });
    }
  }
  function buildLinks() {
    if (!three || !linkGroup) return;
    for (const line of linkGroup.children) for(const object of [line.geometry,line.material]) {
      object.dispose();disposables.delete(object);
    }
    linkGroup.clear?.();
    const mod = three;
    for (const l of vm.links) {
      if (!l.valid) continue;
      const a = vm.seats.find((s) => s.role === l.from);
      const b = vm.seats.find((s) => s.role === l.to);
      if (!a || !b) continue;
      const pts = [];
      for (let i = 0; i <= 12; i += 1) {
        const t = i / 12;
        pts.push(new mod.Vector3(
          a.x + (b.x - a.x) * t,
          1.3 + Math.sin(t * Math.PI) * 0.55,
          a.z + (b.z - a.z) * t,
        ));
      }
      const g = new mod.BufferGeometry().setFromPoints(pts);
      const m = new mod.LineBasicMaterial({color:0xffde89,transparent:true,opacity:1});track(m);
      const line = new mod.Line(g, m);
      track(g);
      linkGroup.add(line);
      tween(400, (k) => { m.opacity = k; });
    }
  }
  function pulseSeat(seat) {
    const i = vm.seats.findIndex((s) => s.role === seat);
    const o = seatObjs[i];
    if (!o) return;
    tween(520, (k) => {
      const s = 1 + Math.sin(k * Math.PI) * 0.28;
      o.ring.scale.set(s, s, s);
    });
  }

  /* ---- DOM rendering (fallback + a11y layer, always current) ---- */
  function phaseText(v) {
    if (!v.seatCount) return v.phase ? `${v.phase} — the room is empty.` : 'Standby — preparing the room.';
    const parts = [v.phase || 'in session', `${v.activeCount} active of ${v.seatCount} seated`];
    if (v.selected) {
      const sel = v.seats.find((s) => s.role === v.selected);
      if (sel) parts.push(`focused: ${sel.label}`);
    }
    return `${parts[0]} · ${parts[1]}${parts[2] ? ' · ' + parts[2] : ''}`;
  }
  function seatButton(s) {
    const label = `${s.label} — ${s.status || 'seated'} · ${s.claims} claim${s.claims === 1 ? '' : 's'}` +
      (s.active ? ' · speaking' : '');
    const b = h('button', {
      type: 'button', class: 'sp-seat', 'aria-label': label, 'data-role': s.role,
      'aria-pressed': vm.selected === s.role ? 'true' : 'false',
    }, h('span', { class: 'sp-seat-label' }, s.label),
      h('span', { class: 'sp-seat-status' }, s.status || 'seated'),
      s.active ? h('span', { class: 'sp-dot', 'aria-hidden': 'true' }) : null);
    b.addEventListener('click', () => select(s.role));
    b.addEventListener('focus', () => { focusIndex = s.index; });
    return b;
  }
  function select(role) {
    if (disposed || !role) return;
    vm = { ...vm, selected: role };
    for (const b of seatList.querySelectorAll('button.sp-seat')) {
      b.setAttribute('aria-pressed', b.getAttribute('data-role') === role ? 'true' : 'false');
    }
    if (camera) focusSelected(false);
    if (onSelect) onSelect(role);
  }
  function onSeatKeys(ev) {
    const k = ev.key;
    const n = vm.seats.length;
    if (!n || (k !== 'ArrowRight' && k !== 'ArrowLeft')) return;
    if (ev.preventDefault) ev.preventDefault();
    focusIndex = ((focusIndex < 0 ? 0 : focusIndex + (k === 'ArrowRight' ? 1 : -1)) % n + n) % n;
    const btns = seatList.querySelectorAll('button.sp-seat');
    if (btns[focusIndex] && btns[focusIndex].focus) btns[focusIndex].focus();
  }
  function renderLinks(v) {
    const active = v.links.filter((l) => l.valid);
    if (!active.length) { linksEl.textContent = 'No consultations linked yet.'; return; }
    const name = (r) => { const s = v.seats.find((x) => x.role === r); return s ? s.label : r; };
    linksEl.textContent = active.map((l) => `${name(l.from)} replied to ${name(l.to)}`).join('; ') + '.';
  }
  function renderEvidence(v) {
    el.clear(evidenceWrap);
    if (!v.evidence.length) return;
    const head = h('span', { class: 'sp-evidence-title' }, 'Evidence on the table');
    evidenceWrap.appendChild(head);
    for (const e of v.evidence) {
      const open = openEvidence.has(e.id);
      const chip = h('button', {
        type: 'button', class: 'sp-evidence-chip', 'aria-expanded': open ? 'true' : 'false',
        'aria-label': `Evidence ${e.label || e.id}` + (open ? ', details open' : ', open details'),
      }, e.label || `Item ${e.id}`);
      const detail = h('div', { class: 'sp-evidence-detail' }, e.detail || e.label || e.id);
      chip.addEventListener('click', () => {
        const nowOpen = !openEvidence.has(e.id);
        if (nowOpen) openEvidence.add(e.id); else openEvidence.delete(e.id);
        chip.setAttribute('aria-expanded', nowOpen ? 'true' : 'false');
        chip.setAttribute('aria-label', `Evidence ${e.label || e.id}` + (nowOpen ? ', details open' : ', open details'));
        if (nowOpen) { if (!detail.parentNode) evidenceWrap.appendChild(detail); }
        else if (detail.parentNode) detail.parentNode.removeChild(detail);
      });
      evidenceWrap.appendChild(chip);
      if (open) evidenceWrap.appendChild(detail);
    }
  }
  function renderDom(v) {
    status.textContent = phaseText(v);
    el.clear(seatList);
    for (const s of v.seats) seatList.appendChild(seatButton(s));
    renderLinks(v);
    renderEvidence(v);
  }

  /* ---- event-driven scene sync: only react to real changes ---- */
  function applyScene(v) {
    if (!renderer) return;
    const seatKey = v.seats.map(s=>s.role).join('|');
    if (seatKey !== last.seatKey) { buildSeats(); last.seatKey = seatKey; }
    const activeKey = JSON.stringify([seatKey,v.active,v.selected,v.seats.map(s=>s.status)]);
    if (activeKey !== last.activeKey) {
      for (const r of v.active) pulseSeat(r);
      for (const s of v.seats) {
        const i = v.seats.findIndex((x) => x.role === s.role);
        const o = seatObjs[i];
        if (o) {
          o.ringMat.color.setHex(ringColor(s.status,s.active));
          o.bodyMat.color.setHex(s.role===v.selected ? 0xffc972 : s.active?0x73cfac:0x324f49);
        }
      }
      last.activeKey = activeKey;
    }
    const linksKey = seatKey + v.links.filter((l) => l.valid).map((l) => `${l.from}>${l.to}`).join('|');
    if (linksKey !== last.linksKey) { buildLinks(); last.linksKey = linksKey; }
    if (v.phase !== last.phase) {
      if (last.phase !== null && sun) {
        const base = sun.intensity;
        tween(420, (k) => { sun.intensity = base + Math.sin(k * Math.PI) * 0.35; });
      }
      last.phase = v.phase;
    }
    if (v.selected !== last.selected) {
      if (v.selected && v.guided) focusSelected(false);
      last.selected = v.selected;
    }
    paint();
  }

  /* ---- lifecycle ---- */
  function update(frame) {
    if (disposed) return;
    vm = spatialVM(frame);
    if (focusIndex >= vm.seats.length) focusIndex = -1;
    renderDom(vm);
    applyScene(vm);
  }
  function dispose() {
    if (disposed) return;
    disposed = true;
    if (raf && typeof globalThis.cancelAnimationFrame === 'function') globalThis.cancelAnimationFrame(raf);
    raf = 0;
    tweens.length = 0;
    while (cleanups.length) { try { cleanups.pop()(); } catch (e) { /* best effort */ } }
    if (renderer) {
      try { if (renderer.forceContextLoss) renderer.forceContextLoss(); } catch (e) { /* ignore */ }
      try { renderer.dispose(); } catch (e) { /* ignore */ }
    }
    for (const d of disposables) { try { d.dispose(); } catch (e) { /* ignore */ } }
    disposables.clear();
    three = null; renderer = null; scene = null; camera = null; sun = null;
    seatGroup = null; linkGroup = null; seatObjs.length = 0;
    el.clear(root);
    for (const c of addedClasses) root.classList.remove(c);
  }
  on(root, 'spatial-dispose', dispose);
  if (opts.signal) {
    if (opts.signal.aborted) { dispose(); } else {
      opts.signal.addEventListener('abort', dispose, { once: true });
      cleanups.push(() => opts.signal.removeEventListener('abort', dispose));
    }
  }

  return { update, dispose };
}