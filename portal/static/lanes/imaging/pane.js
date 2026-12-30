// BALM imaging Pane — one canvas viewport (ported from
// reference/spine-shell/imaging-viewer.js, simplified for the alpha bridge:
// every frame arrives as 16-bit PNG samples and is windowed CLIENT-SIDE with
// the same DICOM VOI math the server used for thumbnails — W/L changes and
// drags NEVER refetch (F6). Per-pane cache keys bind series+instance (F1).
import {
  buildLUT, applyLUT, autoWindow, formatWL, clampWidth, parseWL,
} from './lut.js';
import {
  frameCacheKey, frameIndexMap, viewTransform, zoomAt, lengthMm, formatMm,
  imageToScreen, screenToImage, fullWindow, IDENTITY_8BIT_WL, ZOOM_MIN, ZOOM_MAX,
} from './viewer-core.js';

const CACHE_MAX_FRAMES = 48;

export class Pane {
  constructor({ canvas, source, onChange, doc }) {
    this.canvas = canvas;
    this.source = source;
    this.onChange = onChange || (() => {});
    this.doc = doc || (typeof document !== 'undefined' ? document : null);
    this.series = null;
    this.index = 0;               // global frame index within the series
    this.wl = null;
    this.frame = null;            // currently displayed decoded frame
    this.invert = false;          // user toggle only (F5)
    this.zoom = 1; this.panX = 0; this.panY = 0;
    this.measureTool = false;     // length tool armed?
    this.measureAnchor = null;    // first click in image coords
    this.measurements = [];       // [{type:'length', a:[x,y], b:[x,y], mm}]
    this.cache = new Map();       // F1: keys bind series+instance+frame
    this.seq = 0;
    this.inflight = null;         // the frame request out now (settles, never rejects)
    this.loading = false;
    this.error = null;
    this.preview = false;         // true while a local window differs from the stored one
    this.playing = false;
    this.stats = { fetches: 0, cacheHits: 0, draws: 0, stale: 0 };
    this.off = this.doc?.createElement?.('canvas') || null;
  }

  frames() { return this.series?.frames || 0; }

  // Data range for drag sensitivity (modality-value span).
  range() {
    const fr = this.frame;
    if (!fr) return 256;
    return Math.max(64, (fr.range.max - fr.range.min) * Math.abs(fr.slope || 1));
  }

  async setSeries(series) {
    this.seq++;
    this.series = series ? { ...series } : null;
    this.index = 0;
    this.frame = null;
    this.error = null;
    this.wl = series?.wl ? { ...series.wl } : null;
    this.zoom = 1; this.panX = 0; this.panY = 0;
    this.invert = false;                    // user toggle resets (F5: per-frame/manifest drives base)
    this.measurements = []; this.measureAnchor = null; this.measureTool = false;
    this.cache.clear();
    this.loading = !!series;
    this.show();
    if (series) {
      await this.load(0);
      if (!this.wl && this.frame) {
        // no stored window: auto-window from the decoded samples
        this.wl = autoWindow(this.frame.samples, this.frame.channels,
          { slope: this.frame.slope, intercept: this.frame.intercept });
        this.show();
      }
    }
  }

  async load(index) {
    if (!this.series) return null;
    const n = this.series.frames;
    const i = Math.min(n - 1, Math.max(0, index));
    const seq = ++this.seq;
    this.loading = true;
    this.show();
    const map = frameIndexMap(this.series.instances, i);
    const key = frameCacheKey(this.series.id, map.instanceId, map.frame);
    let fr = this.cache.get(key);
    // ERRATA E41: one frame request in flight per pane. A first look at a
    // frame opens the clip's whole file on the server, so a slider drag, a
    // held arrow key or a wheel spin asks for the picture it ends on: a load
    // superseded while it waits never sends its request.
    while (!fr && this.inflight) {
      await this.inflight;
      if (seq !== this.seq) { this.stats.stale++; return null; }
      fr = this.cache.get(key);
    }
    if (fr) {
      this.stats.cacheHits++;
    } else {
      const seriesId = this.series.id;
      let settled = null;
      try {
        const request = this.source.frame(seriesId, map.instanceId, map.frame);
        settled = Promise.resolve(request).then(() => undefined, () => undefined);
        this.inflight = settled;
        fr = await request;
      } catch (e) {
        if (seq !== this.seq) return null;
        this.loading = false; this.error = e; this.index = i; this.show();
        return null;
      } finally {
        if (settled && this.inflight === settled) this.inflight = null;
      }
      // F1: a fetch that resolves after a series switch is stored under the
      // key captured AT FETCH TIME (the previous series') — never the new one.
      // A superseded fetch of the series still shown is kept (the load that
      // superseded it may want the same picture: a held arrow key).
      if (seq !== this.seq && this.series?.id !== seriesId) { this.stats.stale++; return fr; }
      this.stats.fetches++;
      this.cache.set(key, fr);
      while (this.cache.size > CACHE_MAX_FRAMES) {
        this.cache.delete(this.cache.keys().next().value);
      }
    }
    if (seq !== this.seq) { this.stats.stale++; return fr; }
    this.index = i;
    this.frame = fr;
    this.loading = false;
    this.error = null;
    this.preview = false;
    this.show();
    return fr;
  }

  // Fetch a frame into the cache WITHOUT showing it (cine look-ahead). Using
  // load() for this would also display the frame, so playback skipped every
  // other picture and ran at twice the labelled speed.
  async prefetch(index) {
    if (!this.series) return false;
    const n = Math.max(1, this.series.frames);
    const i = ((Math.trunc(Number(index) || 0) % n) + n) % n;
    const seriesId = this.series.id;
    const map = frameIndexMap(this.series.instances, i);
    const key = frameCacheKey(seriesId, map.instanceId, map.frame);
    if (this.cache.has(key)) return true;
    let fr;
    try { fr = await this.source.frame(seriesId, map.instanceId, map.frame); } catch { return false; }
    if (!this.series || this.series.id !== seriesId) return false;   // series changed meanwhile
    this.stats.fetches++;
    this.cache.set(key, fr);
    while (this.cache.size > CACHE_MAX_FRAMES) {
      this.cache.delete(this.cache.keys().next().value);
    }
    return true;
  }

  // F6: pure local re-window — no fetch, ever.
  setWL(wl, { interactive = false } = {}) {
    if (!wl || !this.series) return;
    this.wl = { center: Number(wl.center), width: clampWidth(wl.width) };
    if (interactive) this.preview = true;
    this.show();
  }

  async resetWL(preset) {
    if (!this.series) return;
    let wl = preset?.wl || null;
    if (!wl && (preset?.id === 'auto') && this.frame) {
      wl = autoWindow(this.frame.samples, this.frame.channels,
        { slope: this.frame.slope, intercept: this.frame.intercept });
    }
    // Presets relative to this picture's own values (work for any modality):
    // a percentile clip ("More contrast") or a widened full range ("Softer").
    if (!wl && Array.isArray(preset?.pct) && this.frame) {
      wl = autoWindow(this.frame.samples, this.frame.channels,
        { slope: this.frame.slope, intercept: this.frame.intercept,
          low: Number(preset.pct[0]), high: Number(preset.pct[1]) });
    }
    if (!wl && Number(preset?.widen) > 0 && this.frame) {
      const full = fullWindow(this.frame);
      wl = { center: full.center, width: full.width * Number(preset.widen) };
    }
    if (!wl && (preset?.id === 'full') && this.frame) wl = fullWindow(this.frame);
    if (!wl && this.series.wl) wl = { ...this.series.wl };
    if (!wl && this.frame) {
      wl = autoWindow(this.frame.samples, this.frame.channels,
        { slope: this.frame.slope, intercept: this.frame.intercept });
    }
    if (!wl) wl = { ...IDENTITY_8BIT_WL };
    this.preview = false;
    this.setWL(wl);
  }

  // F5: MONOCHROME1 presentation. Per-frame declaration (PNG tEXt) beats the
  // series manifest; the user Invert toggle XORs on top exactly once.
  presentationInvert(fr) {
    const base = fr && fr.invert != null ? !!fr.invert
      : this.series?.photometric === 'MONOCHROME1';
    return this.invert !== base;
  }

  currentLUT() {
    const fr = this.frame;
    if (!fr || !this.wl) return null;
    const inv = this.presentationInvert(fr);
    const key = `${fr.range.min}|${fr.range.max}|${fr.slope}|${fr.intercept}|${formatWL(this.wl)}|${fr.fn}|${inv}`;
    if (key !== this._lutKey) {
      this._lut = buildLUT({
        minStored: fr.range.min, maxStored: fr.range.max,
        slope: fr.slope, intercept: fr.intercept,
        center: this.wl.center, width: this.wl.width,
        fn: fr.fn || 'LINEAR', invert: inv,
      });
      this._lutKey = key;
    }
    return this._lut;
  }

  transform() {
    if (!this.canvas || !this.frame) return null;
    const w = this.canvas.clientWidth || 0, h = this.canvas.clientHeight || 0;
    if (!w || !h) return null;
    return viewTransform(this.frame.width, this.frame.height, w, h,
      this.zoom, this.panX, this.panY);
  }

  draw() {
    const c = this.canvas;
    if (!c || !c.getContext) return;
    const dpr = (typeof devicePixelRatio === 'number' && devicePixelRatio) || 1;
    const w = c.clientWidth || 0, h = c.clientHeight || 0;
    if (!w || !h) return;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr); c.height = Math.round(h * dpr);
    }
    const g = c.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = '#000';
    g.fillRect(0, 0, w, h);
    const fr = this.frame;
    if (!fr) return;
    const lut = this.currentLUT();
    if (!lut || !this.off) return;
    if (this.off.width !== fr.width || this.off.height !== fr.height) {
      this.off.width = fr.width; this.off.height = fr.height;
    }
    const og = this.off.getContext('2d');
    const img = og.createImageData(fr.width, fr.height);
    applyLUT(fr.samples, fr.channels, lut, img.data);
    og.putImageData(img, 0, 0);
    const t = viewTransform(fr.width, fr.height, w, h, this.zoom, this.panX, this.panY);
    g.imageSmoothingEnabled = t.scale < 2;
    g.drawImage(this.off, t.ox, t.oy, fr.width * t.scale, fr.height * t.scale);
    this.stats.draws++;
    this.drawMeasurements(g, t);
  }

  drawMeasurements(g, t) {
    if (!t) return;
    g.save();
    g.font = '600 12px system-ui, -apple-system, sans-serif';
    g.textBaseline = 'bottom';
    const line = (a, b, label) => {
      const [ax, ay] = imageToScreen(t, a[0], a[1]);
      const [bx, by] = imageToScreen(t, b[0], b[1]);
      g.strokeStyle = '#ffd23f'; g.fillStyle = '#ffd23f'; g.lineWidth = 2;
      g.beginPath(); g.moveTo(ax, ay); g.lineTo(bx, by); g.stroke();
      for (const [x, y] of [[ax, ay], [bx, by]]) {
        g.beginPath(); g.arc(x, y, 3.5, 0, Math.PI * 2); g.fill();
      }
      if (label) {
        g.lineWidth = 3; g.strokeStyle = 'rgba(0,0,0,.85)';
        g.strokeText(label, (ax + bx) / 2 + 6, (ay + by) / 2 - 6);
        g.fillText(label, (ax + bx) / 2 + 6, (ay + by) / 2 - 6);
      }
    };
    for (const m of this.measurements) {
      if (m.type === 'length' && m.a && m.b) line(m.a, m.b, formatMm(m.mm));
    }
    if (this.measureAnchor && this.measureTool) {
      line(this.measureAnchor, this.measureAnchor, '');   // pending anchor marker
    }
    g.restore();
  }

  // Click handling for the length tool (image coords). Returns a status string.
  measureClick(ix, iy) {
    if (!this.measureTool || !this.frame) return null;
    if (!this.measureAnchor) { this.measureAnchor = [ix, iy]; this.draw(); return 'anchor'; }
    const a = this.measureAnchor, b = [ix, iy];
    const mm = lengthMm(a, b, this.frame.pixelSpacing || this.series?.pixelSpacing);
    const m = { type: 'length', a, b, mm };
    this.measurements.push(m);
    this.measureAnchor = null;
    this.draw();
    return mm == null ? 'no-spacing' : 'mm';
  }

  clearMeasurements() {
    this.measurements = []; this.measureAnchor = null; this.draw();
  }

  show() {
    this.draw();
    this.onChange(this);
  }
}
