/* Optional Lovelace card for the SwitchBot Combo carpet editor. */
const clamp = (n, lo = 0, hi = 100) => Math.min(hi, Math.max(lo, n));
const keys = ["left", "top", "right", "bottom"];
const valid = r => r && keys.every(k => Number.isFinite(r[k]) && r[k] >= 0 && r[k] <= 100)
  && r.left < r.right && r.top < r.bottom;
const same = (a, b) => a && b && keys.every(k => Math.abs(a[k] - b[k]) < 0.00001);

class ComboCarpetEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.index = -1;
    this.draft = null;
    this.mode = "select";
    this.message = "";
    this.shadowRoot.innerHTML = `
      <style>
        ha-card { padding: 16px; }
        h2 { margin: 0 0 10px; font-size: 1.25rem; }
        .map { position: relative; width: 100%; line-height: 0; }
        img { display: block; width: 100%; height: auto; }
        svg { position: absolute; inset: 0; width: 100%; height: 100%; touch-action: none; }
        rect.area { stroke-width: 2; vector-effect: non-scaling-stroke; cursor: move; }
        .light { fill: #35a9e344; stroke: #168dcc; }
        .dark { fill: #8455aa55; stroke: #7943a2; }
        .selected { stroke: #ff8a00; stroke-width: 3; }
        .handle { fill: white; stroke: #ff8a00; stroke-width: 2; vector-effect: non-scaling-stroke; cursor: nwse-resize; }
        .handle-hit { fill: transparent; stroke: transparent; stroke-width: 22; vector-effect: non-scaling-stroke; cursor: nwse-resize; }
        .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; }
        button, select, input { font: inherit; color: inherit; background: var(--card-background-color, white);
          border: 1px solid var(--divider-color, #999); border-radius: 6px; padding: 7px; }
        button { cursor: pointer; } button:disabled { opacity: .45; cursor: default; }
        .numbers { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; margin-top: 10px; }
        .numbers input { box-sizing: border-box; width: 100%; }
        .status { margin-top: 10px; overflow-wrap: anywhere; }
        .legend { font-size: .85rem; color: var(--secondary-text-color); margin: 8px 0; }
        [hidden] { display: none !important; }
      </style>
      <ha-card>
        <h2>Combo carpet editor</h2>
        <div class="map" hidden><img alt="Saved vacuum map"><svg viewBox="0 0 100 100"
          preserveAspectRatio="none" tabindex="0" aria-label="Carpet map"></svg></div>
        <div class="legend">Blue · Light carpet &nbsp; Purple · Dark carpet</div>
        <div class="controls">
          <button id="reload">Reload map</button>
          <select id="areas" aria-label="Select carpet"><option value="-1">Select carpet</option></select>
          <select id="kind" aria-label="Carpet type"><option value="light">Light</option><option value="dark">Dark</option></select>
          <button id="draw">Draw new</button><button id="remove">Mark for removal</button>
        </div>
        <div class="numbers" hidden>
          <label>Left %<input data-key="left" type="number" min="0" max="100" step="0.1"></label>
          <label>Top %<input data-key="top" type="number" min="0" max="100" step="0.1"></label>
          <label>Right %<input data-key="right" type="number" min="0" max="100" step="0.1"></label>
          <label>Bottom %<input data-key="bottom" type="number" min="0" max="100" step="0.1"></label>
        </div>
        <div class="controls"><button id="save">Save</button><button id="cancel">Cancel</button></div>
        <div class="status" role="status" aria-live="polite"></div>
      </ha-card>`;
    this.$ = s => this.shadowRoot.querySelector(s);
    this.svg = this.$("svg");
    this.$("#reload").onclick = () => {
      if (!this.dirty() || this.uncertain || window.confirm("Discard unsaved changes and reload?")) this.load();
    };
    this.$("#areas").onchange = e => this.select(Number(e.target.value));
    this.$("#draw").onclick = () => {
      if (this.dirty()) return;
      this.index = -1; this.draft = null; this.mode = "draw";
      this.message = "Drag on the map to draw a rectangle."; this.render();
    };
    this.$("#remove").onclick = () => {
      if (this.index < 0 || this.dirty()) return;
      this.mode = "remove"; this.message = "Removal pending. Save to confirm or cancel."; this.render();
    };
    this.$("#save").onclick = () => this.save();
    this.$("#cancel").onclick = () => this.cancel();
    this.shadowRoot.querySelectorAll("input[data-key]").forEach(input => {
      input.onchange = () => this.changeBounds();
    });
    this.svg.addEventListener("pointerdown", e => this.down(e));
    this.svg.addEventListener("pointermove", e => this.move(e));
    this.svg.addEventListener("pointerup", e => this.up(e));
    this.svg.addEventListener("pointercancel", () => { this.drag = null; this.render(); });
    this.svg.addEventListener("keydown", e => this.key(e));
    this.render();
  }
  setConfig(config) {
    if (!config.entity || !config.entity.startsWith("vacuum.")) throw new Error("A vacuum entity is required");
    const changed = this.config?.entity !== config.entity;
    this.config = config;
    if (changed) { this.data = null; this.draft = null; this.index = -1; this.mode = "select"; this.ticket = (this.ticket || 0) + 1; }
    if (this.hassValue && changed) this.load();
  }
  set hass(hass) {
    this.hassValue = hass;
    if (this.config && !this.started) this.load();
    this.buttons();
  }
  getCardSize() { return 7; }
  docked() { return this.hassValue?.states[this.config?.entity]?.state === "docked"; }
  dirty() {
    return this.mode === "remove" || (this.draft && (this.index < 0 || !same(this.draft, this.data?.rectangles[this.index])));
  }
  async load() {
    if (!this.hassValue || !this.config) return;
    const ticket = this.ticket = (this.ticket || 0) + 1;
    this.started = true; this.busy = true; this.message = "Loading map…"; this.render();
    try {
      const result = await this.hassValue.callWS({ type: "call_service", domain: "switchbot_vacuum",
        service: "carpet_editor_data", target: { entity_id: this.config.entity }, service_data: {}, return_response: true });
      if (ticket !== this.ticket) return;
      const data = result.response?.[this.config.entity];
      if (!data?.map_id || !data?.revision || !Array.isArray(data.rectangles) || !data.image)
        throw new Error("Invalid editor response");
      this.data = data; this.index = -1; this.draft = null; this.mode = "select";
      this.uncertain = false;
      this.$("img").src = "data:image/png;base64," + data.image;
      this.message = data.unsupported_count ? data.unsupported_count + " unsupported carpet shapes are hidden." : "Select a carpet or draw a new one.";
    } catch (e) {
      if (ticket === this.ticket) { this.data = null; this.message = "Cannot load map. " + (e.message || "Check Home Assistant logs."); }
    } finally { if (ticket === this.ticket) { this.busy = false; this.render(); } }
  }
  select(i) {
    if (this.dirty()) { this.render(); return; }
    this.index = i >= 0 && this.data?.rectangles[i] ? i : -1;
    this.draft = this.index >= 0 ? { ...this.data.rectangles[this.index] } : null;
    this.mode = "select"; this.message = ""; this.render();
  }
  cancel() {
    this.mode = "select";
    this.draft = this.index >= 0 ? { ...this.data.rectangles[this.index] } : null;
    this.message = "Changes cancelled."; this.render();
  }
  point(e) {
    const b = this.svg.getBoundingClientRect();
    return [clamp(100 * (e.clientX - b.left) / b.width), clamp(100 * (e.clientY - b.top) / b.height)];
  }
  down(e) {
    if (!this.data || this.busy || this.uncertain || this.mode === "remove" || this.drag) return;
    const [x, y] = this.point(e);
    if (this.mode === "draw") {
      if (this.dirty()) return;
      this.index = -1;
      this.draft = { type: this.$("#kind").value, left: x, right: x, top: y, bottom: y };
      this.drag = { kind: "draw", x, y, pointer: e.pointerId };
    } else {
      const idx = e.target.dataset.index;
      if (idx === undefined) return;
      const i = Number(idx);
      if (i !== this.index) { if (this.dirty()) return; this.select(i); }
      if (!this.draft) return;
      this.drag = { kind: e.target.dataset.handle || "move", x, y, start: { ...this.draft }, pointer: e.pointerId };
    }
    e.preventDefault(); this.svg.setPointerCapture(e.pointerId); this.render();
  }
  move(e) {
    const d = this.drag;
    if (!d || d.pointer !== e.pointerId) return;
    const [x, y] = this.point(e);
    if (d.kind === "draw") {
      Object.assign(this.draft, { left: Math.min(d.x, x), right: Math.max(d.x, x),
        top: Math.min(d.y, y), bottom: Math.max(d.y, y) });
    } else if (d.kind === "move") {
      const dx = clamp(x - d.x, -d.start.left, 100 - d.start.right);
      const dy = clamp(y - d.y, -d.start.top, 100 - d.start.bottom);
      Object.assign(this.draft, { left: d.start.left + dx, right: d.start.right + dx,
        top: d.start.top + dy, bottom: d.start.bottom + dy });
    } else {
      const r = { ...d.start };
      if (d.kind.includes("l")) r.left = clamp(x, 0, r.right - .1);
      if (d.kind.includes("r")) r.right = clamp(x, r.left + .1, 100);
      if (d.kind.includes("t")) r.top = clamp(y, 0, r.bottom - .1);
      if (d.kind.includes("b")) r.bottom = clamp(y, r.top + .1, 100);
      this.draft = r;
    }
    this.render();
  }
  up(e) {
    if (!this.drag || this.drag.pointer !== e.pointerId) return;
    this.drag = null;
    if (this.mode === "draw") {
      if (!valid(this.draft)) this.draft = null;
      this.mode = "select";
    }
    this.render();
  }
  changeBounds() {
    if (!this.draft || this.busy || this.mode === "remove") return;
    const r = { ...this.draft };
    this.shadowRoot.querySelectorAll("input[data-key]").forEach(el => r[el.dataset.key] = el.valueAsNumber);
    if (valid(r)) { this.draft = r; this.message = ""; } else this.message = "Enter valid bounds within 0–100%.";
    this.render();
  }
  key(e) {
    if (e.key === "Escape") { this.cancel(); return; }
    if (!this.draft || this.mode === "remove" || this.busy || this.uncertain) return;
    const delta = { ArrowLeft: [-1,0], ArrowRight: [1,0], ArrowUp: [0,-1], ArrowDown: [0,1] }[e.key];
    if (!delta) return;
    e.preventDefault();
    const r = this.draft, step = e.shiftKey ? 1 : .1;
    const dx = clamp(delta[0] * step, -r.left, 100-r.right), dy = clamp(delta[1] * step, -r.top, 100-r.bottom);
    this.draft = { ...r, left:r.left+dx, right:r.right+dx, top:r.top+dy, bottom:r.bottom+dy }; this.render();
  }
  async save() {
    if (!this.dirty() || !this.docked() || this.busy || this.uncertain) return;
    const operation = this.mode === "remove" ? "remove" : this.index < 0 ? "add" : "update";
    if (operation !== "remove" && !valid(this.draft)) return;
    const payload = { entity_id: this.config.entity, map_id: this.data.map_id, revision: this.data.revision, operation };
    if (operation !== "add") payload.marker_id = this.data.rectangles[this.index].marker_id;
    if (operation !== "remove") {
      payload.carpet_type = this.draft.type;
      keys.forEach(k => payload[k] = this.draft[k]);
    }
    this.busy = true; this.message = "Saving…"; this.render();
    try {
      await this.hassValue.callService("switchbot_vacuum", "save_carpet_edit", payload);
      await this.load();
    } catch (e) {
      this.uncertain = true;
      this.message = "Save failed or may have partially completed. Check the SwitchBot app, then reload. " + (e.message || "");
    } finally { this.busy = false; this.render(); }
  }
  buttons() {
    const locked = !!(this.busy || this.uncertain), dirty = !!this.dirty();
    this.$("#reload").disabled = !!this.busy;
    this.$("#areas").disabled = locked || dirty || this.mode === "draw" || !this.data;
    this.$("#draw").disabled = locked || dirty || !this.data;
    this.$("#kind").disabled = locked || dirty || this.index >= 0 || !this.data;
    this.$("#remove").disabled = locked || dirty || this.index < 0;
    this.$("#save").disabled = locked || !dirty || !this.docked() || (this.mode !== "remove" && !valid(this.draft));
    this.$("#cancel").disabled = locked || (!dirty && this.mode !== "draw");
    this.shadowRoot.querySelectorAll("input[data-key]").forEach(el => el.disabled = locked || this.mode === "remove");
  }
  render() {
    this.$(".map").hidden = !this.data;
    this.$(".numbers").hidden = !this.draft;
    const areas = this.$("#areas");
    areas.replaceChildren(new Option("Select carpet", "-1"));
    (this.data?.rectangles || []).forEach((r, i) => areas.add(new Option(r.type + " · " + r.marker_id, String(i))));
    areas.value = String(this.index);
    if (this.draft) {
      this.$("#kind").value = this.draft.type;
      this.shadowRoot.querySelectorAll("input[data-key]").forEach(el => {
        if (this.shadowRoot.activeElement !== el) el.value = Number(this.draft[el.dataset.key].toFixed(3));
      });
    }
    const ns = "http://www.w3.org/2000/svg";
    const node = (tag, attrs) => {
      const el = document.createElementNS(ns, tag);
      Object.entries(attrs).forEach(([k,v]) => el.setAttribute(k, String(v)));
      this.svg.append(el);
    };
    this.svg.replaceChildren();
    const rect = (r, i, selected) => {
      if (!r || r.right <= r.left || r.bottom <= r.top) return;
      node("rect", { x:r.left, y:r.top, width:r.right-r.left, height:r.bottom-r.top,
        class: "area " + r.type + (selected ? " selected" : ""), "data-index": i,
        opacity: selected && this.mode === "remove" ? .35 : 1 });
    };
    (this.data?.rectangles || []).forEach((r,i) => { if (i !== this.index) rect(r,i,false); });
    if (this.draft) {
      rect(this.draft, this.index, true);
      if (this.mode !== "remove") {
        for (const [h,x,y] of [["lt",this.draft.left,this.draft.top],["rt",this.draft.right,this.draft.top],
          ["lb",this.draft.left,this.draft.bottom],["rb",this.draft.right,this.draft.bottom]])
        {
          node("circle", { cx:x, cy:y, r:1.5, class:"handle", "data-index":this.index, "data-handle":h });
          node("circle", { cx:x, cy:y, r:1.5, class:"handle-hit", "data-index":this.index, "data-handle":h });
        }
      }
    }
    this.$(".status").textContent = this.message + (this.dirty() && !this.busy ? " · Unsaved changes" : "")
      + (this.data && !this.docked() ? " · Dock the vacuum to save." : "");
    this.buttons();
  }
}
customElements.define("combo-carpet-editor", ComboCarpetEditor);
window.customCards = window.customCards || [];
window.customCards.push({ type: "combo-carpet-editor", name: "Combo carpet editor", description: "Edit carpet rectangles on a SwitchBot Combo map" });
