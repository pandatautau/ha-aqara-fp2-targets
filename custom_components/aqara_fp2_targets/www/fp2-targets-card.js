/*
 * Aqara FP2 Targets map card.
 *
 * Shows the FP2's 16 x 20 map: the zones (from the Aqara app), the room's edge,
 * the interference zone, and every tracked target as a moving dot.
 * The sensor sits at the top centre, as in the Aqara app (wall mount).
 *
 *   type: custom:fp2-targets-card
 *   entity: sensor.the_eye_targets_people     # the integration's "People" sensor
 *   title: Lounge                             # optional
 *   flip: false                               # optional: mirror left/right
 *   show_grid: true                           # optional
 *   show_interference: true                   # optional: interference targets and zone
 *   crop: true                                # optional: zoom to the room (the edge zone's inside)
 *
 * The Clear button hides the targets shown now (ghost detections); a real person shows again when they move.
 *
 * Served and loaded by the integration itself: no dashboard resource to add.
 */
const FP2_CARD_VERSION = '0.3.0';
const COLS = 16, ROWS = 20;
const ZONE_COLOURS = ['#42a5f5', '#ffa726', '#66bb6a', '#ab47bc', '#ef5350', '#26c6da', '#d4e157', '#8d6e63', '#ec407a', '#7e57c2'];
const SVGNS = 'http://www.w3.org/2000/svg';

const STYLE = `
ha-card { padding: 12px 12px 10px; }
.head { display: flex; align-items: center; gap: 8px; margin: 0 4px 8px; }
.title { font-size: 16px; font-weight: 500; flex: 1; color: var(--primary-text-color); }
.chip { font-size: 12px; padding: 2px 8px; border-radius: 10px; background: var(--secondary-background-color); color: var(--secondary-text-color); white-space: nowrap; }
.chip.live { background: rgba(76,175,80,.18); color: var(--success-color, #4caf50); }
.chip.bad { background: rgba(244,67,54,.15); color: var(--error-color, #f44336); }
.clear { display: none; align-items: center; gap: 4px; border: 1px solid var(--divider-color); background: none; color: var(--primary-text-color);
  border-radius: 14px; padding: 2px 10px 2px 6px; font: inherit; font-size: 12px; cursor: pointer; }
.clear.show { display: inline-flex; }
.clear ha-icon { --mdc-icon-size: 16px; }
.count { font-size: 13px; color: var(--secondary-text-color); white-space: nowrap; }
svg { width: 100%; height: auto; display: block; cursor: pointer; }
.cell { fill: none; stroke: var(--divider-color, rgba(127,127,127,.25)); stroke-width: .02; }
.outside { fill: var(--secondary-background-color, #333); opacity: .85; }
.zone { stroke: none; transition: opacity .3s; }
.zone-label { font-size: .55px; fill: var(--primary-text-color); text-anchor: middle; dominant-baseline: middle;
  paint-order: stroke; stroke: var(--card-background-color, #1c1c1c); stroke-width: .18px; pointer-events: none; }
.interf { fill: url(#hatch); }
.sensor-ring { fill: var(--primary-color); opacity: .15; }
.sensor-core { fill: var(--primary-color); }
.target { transition: transform .7s linear; }
.target .halo { fill: #ff5252; opacity: .25; }
.target .dot { fill: #ff5252; stroke: #fff; stroke-width: .08; }
.target.interference .dot { fill: var(--disabled-text-color, #9e9e9e); }
.target.interference .halo { display: none; }
.target text { font-size: .45px; fill: #fff; text-anchor: middle; dominant-baseline: central; pointer-events: none; }
.msg { font-size: .7px; fill: var(--secondary-text-color); text-anchor: middle; }
`;

class Fp2TargetsCard extends HTMLElement {
  static getStubConfig(hass) {
    const id = Object.keys(hass.states).find((k) => k.startsWith('sensor.')
      && hass.states[k].attributes && Array.isArray(hass.states[k].attributes.grid)
      && Array.isArray(hass.states[k].attributes.zones));
    return { entity: id || '' };
  }

  static getConfigForm() {
    return {
      schema: [
        { name: 'entity', required: true, selector: { entity: { filter: { domain: 'sensor', integration: 'aqara_fp2_targets' } } } },
        { name: 'title', selector: { text: {} } },
        { type: 'grid', name: '', schema: [
          { name: 'flip', selector: { boolean: {} } },
          { name: 'crop', selector: { boolean: {} } },
          { name: 'show_grid', selector: { boolean: {} } },
          { name: 'show_interference', selector: { boolean: {} } },
        ] },
      ],
    };
  }

  setConfig(config) {
    if (!config || !config.entity) throw new Error('Set "entity" to the FP2 "People" sensor of Aqara FP2 Targets');
    this._cfg = { show_grid: true, show_interference: true, crop: true, flip: false, ...config };
    this._built = false;
    this._zonesKey = null;
    if (this._hass) this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  getCardSize() { return 7; }
  getGridOptions() { return { columns: 6, min_columns: 4, rows: 'auto' }; }

  _build() {
    if (!this.shadowRoot) this.attachShadow({ mode: 'open' });
    this.shadowRoot.innerHTML = `<style>${STYLE}</style>
      <ha-card>
        <div class="head"><div class="title"></div><div class="count"></div><button class="clear" title="Hide the targets shown now (ghost detections). A real person shows again when they move."><ha-icon icon="mdi:account-cancel"></ha-icon>Clear</button><div class="chip"></div></div>
        <svg xmlns="${SVGNS}" preserveAspectRatio="xMidYMid meet">
          <defs><pattern id="hatch" width=".4" height=".4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width=".4" height=".4" fill="rgba(158,158,158,.12)"/><line x1="0" y1="0" x2="0" y2=".4" stroke="rgba(158,158,158,.55)" stroke-width=".12"/></pattern></defs>
          <g class="zones"></g><g class="grid"></g><g class="labels"></g><g class="sensor"></g><g class="targets"></g><g class="msgs"></g>
        </svg>
      </ha-card>`;
    const $ = (s) => this.shadowRoot.querySelector(s);
    this._el = { title: $('.title'), count: $('.count'), chip: $('.chip'), clear: $('.clear'), svg: $('svg'), zones: $('.zones'), grid: $('.grid'),
      labels: $('.labels'), sensor: $('.sensor'), targets: $('.targets'), msgs: $('.msgs') };
    this._el.svg.addEventListener('click', () => {
      this.dispatchEvent(new CustomEvent('hass-more-info', { bubbles: true, composed: true, detail: { entityId: this._cfg.entity } }));
    });
    this._el.clear.addEventListener('click', (ev) => {
      ev.stopPropagation();
      this._hass.callService('aqara_fp2_targets', 'clear_targets', { entity_id: this._cfg.entity });
    });
    this._dots = new Map();
    this._built = true;
  }

  // grid column of a target or block -> x on the map (mirrored when flip is on)
  _x(col) { return this._cfg.flip ? COLS - col : col; }

  _render() {
    if (!this._hass || !this._cfg) return;
    if (!this._built) this._build();
    const st = this._hass.states[this._cfg.entity];
    const a = (st && st.attributes) || {};
    const zones = Array.isArray(a.zones) ? a.zones : [];
    const targets = (Array.isArray(a.targets) ? a.targets : []).filter((t) => this._cfg.show_interference || t.type === 'person');
    const status = a.status || (st ? st.state : 'missing');

    this._el.title.textContent = this._cfg.title || (st && st.attributes.friendly_name) || 'FP2';
    const people = targets.filter((t) => t.type === 'person').length;
    this._el.count.textContent = st && st.state !== 'unknown' && st.state !== 'unavailable' ? `${people} ${people === 1 ? 'person' : 'people'}` : '';
    const label = { live: 'Live', watching: 'Watching', off: 'Tracking off', connecting: 'Connecting', retrying: 'Retrying',
      refused: 'Refused', auth_failed: 'Sign-in needed', missing: 'Entity not found' }[status] || status;
    this._el.chip.textContent = label;
    this._el.chip.className = 'chip' + (status === 'live' || status === 'watching' ? ' live' : (['refused', 'auth_failed', 'missing'].includes(status) ? ' bad' : ''));

    this._el.clear.classList.toggle('show', targets.length > 0 && (status === 'live' || status === 'watching'));
    const zkey = JSON.stringify([zones, this._cfg.flip, this._cfg.crop, this._cfg.show_grid, this._cfg.show_interference]);
    if (zkey !== this._zonesKey) { this._zonesKey = zkey; this._drawRoom(zones); }
    this._drawTargets(targets, zones);
  }

  _drawRoom(zones) {
    const E = this._el;
    for (const g of [E.zones, E.grid, E.labels, E.sensor, E.msgs]) g.textContent = '';
    // view box: the whole grid, or the room inside the edge zone
    let x0 = 0, x1 = COLS, y0 = 0, y1 = ROWS;
    const edge = zones.find((z) => z.type === 'edge');
    if (this._cfg.crop && edge && edge.blocks.length) {
      const out = new Set(edge.blocks.map(([c, r]) => r * COLS + c));
      const inside = [];
      for (let r = 0; r < ROWS; r++) for (let c = 0; c < COLS; c++) if (!out.has(r * COLS + c)) inside.push([c, r]);
      if (inside.length) {
        const xs = inside.map(([c]) => this._x(c)).concat(inside.map(([c]) => this._x(c + 1)));
        x0 = Math.min(...xs); x1 = Math.max(...xs);
        y0 = 0; y1 = Math.max(...inside.map(([, r]) => r + 1));
        x0 = Math.min(x0, 7); x1 = Math.max(x1, 9);   // keep the sensor in view
      }
    }
    const pad = 0.4;
    E.svg.setAttribute('viewBox', `${x0 - pad} ${y0 - 1.2} ${x1 - x0 + 2 * pad} ${y1 - y0 + 1.2 + pad}`);

    const rect = (g, c, r, cls, fill, op) => {
      const el = document.createElementNS(SVGNS, 'rect');
      el.setAttribute('x', this._cfg.flip ? COLS - c - 1 : c); el.setAttribute('y', r);
      el.setAttribute('width', 1.02); el.setAttribute('height', 1.02);
      el.setAttribute('class', cls); if (fill) el.setAttribute('fill', fill); if (op != null) el.setAttribute('opacity', op);
      g.appendChild(el); return el;
    };
    this._zoneEls = new Map();
    let i = 0;
    for (const z of zones) {
      if (z.type === 'edge') { for (const [c, r] of z.blocks) rect(E.zones, c, r, 'outside'); continue; }
      if (z.type === 'interference') { if (this._cfg.show_interference) for (const [c, r] of z.blocks) rect(E.zones, c, r, 'interf'); continue; }
      const colour = z.type === 'entrance' ? '#ffee58' : ZONE_COLOURS[i++ % ZONE_COLOURS.length];
      const g = document.createElementNS(SVGNS, 'g'); g.setAttribute('class', 'zone'); g.setAttribute('opacity', '.28');
      for (const [c, r] of z.blocks) rect(g, c, r, '', colour);
      E.zones.appendChild(g);
      if (z.id != null) this._zoneEls.set(z.id, g);
      if (z.blocks.length) {   // label at the block nearest to the zone's centre
        const mx = z.blocks.reduce((s, [c]) => s + c, 0) / z.blocks.length, my = z.blocks.reduce((s, [, r]) => s + r, 0) / z.blocks.length;
        const [bc, br] = z.blocks.reduce((b, p) => ((p[0] - mx) ** 2 + (p[1] - my) ** 2 < (b[0] - mx) ** 2 + (b[1] - my) ** 2 ? p : b));
        const t = document.createElementNS(SVGNS, 'text'); t.setAttribute('class', 'zone-label');
        t.setAttribute('x', this._x(bc + 0.5)); t.setAttribute('y', br + 0.5); t.textContent = z.name;
        E.labels.appendChild(t);
      }
    }
    if (this._cfg.show_grid) {
      for (let r = 0; r < ROWS; r++) for (let c = 0; c < COLS; c++) rect(E.grid, c, r, 'cell');
    }
    // the sensor, top centre
    for (const [cls, rad] of [['sensor-ring', 0.75], ['sensor-core', 0.28]]) {
      const el = document.createElementNS(SVGNS, 'circle');
      el.setAttribute('cx', COLS / 2); el.setAttribute('cy', -0.45); el.setAttribute('r', rad); el.setAttribute('class', cls);
      E.sensor.appendChild(el);
    }
    if (!zones.length) {
      const t = document.createElementNS(SVGNS, 'text'); t.setAttribute('class', 'msg');
      t.setAttribute('x', COLS / 2); t.setAttribute('y', ROWS / 2); t.textContent = 'No zones yet';
      E.msgs.appendChild(t);
    }
  }

  _drawTargets(targets, zones) {
    const seen = new Set();
    const occupied = new Set();
    targets.forEach((t, n) => {
      const key = `${t.type}:${t.id}`;
      seen.add(key);
      if (t.type === 'person' && t.zone != null) occupied.add(t.zone);
      let g = this._dots.get(key);
      if (!g) {
        g = document.createElementNS(SVGNS, 'g');
        g.innerHTML = '<circle class="halo" r=".75"></circle><circle class="dot" r=".38"></circle><text></text>';
        this._el.targets.appendChild(g);
        this._dots.set(key, g);
        g.style.transition = 'none';   // the first position without sliding in
        requestAnimationFrame(() => { g.style.transition = ''; });
      }
      g.setAttribute('class', `target ${t.type}`);
      g.querySelector('text').textContent = t.type === 'person' ? String(n + 1) : '';
      const x = this._x(Number(t.col)), y = Number(t.row);
      if (Number.isFinite(x) && Number.isFinite(y)) g.style.transform = `translate(${x}px, ${y}px)`;
    });
    for (const [key, g] of this._dots) if (!seen.has(key)) { g.remove(); this._dots.delete(key); }
    if (this._zoneEls) for (const [id, g] of this._zoneEls) g.setAttribute('opacity', occupied.has(id) ? '.6' : '.28');
  }
}

if (!customElements.get('fp2-targets-card')) {
  customElements.define('fp2-targets-card', Fp2TargetsCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: 'fp2-targets-card', name: 'Aqara FP2 Targets map', description: 'Live map of the people an Aqara FP2 tracks, with its zones.', preview: false });
  console.info(`%c FP2-TARGETS-CARD %c ${FP2_CARD_VERSION} `, 'background:#ff5252;color:#fff', 'background:#333;color:#fff');
}
