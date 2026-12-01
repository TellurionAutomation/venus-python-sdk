// The popup behind every row of a well's breakdown on the Sample Tracking tab
// (sample-tracking-view.js's _showTransfer): one transfer, aspirate on the left
// and dispense on the right -- labware graphics, detected liquid level, liquid
// class parameters / command settings / errors behind a toggle, and the TADM
// curves. The step details come from the run's sample_step messages (see
// run_log/transfer_steps.py); anything a run did not record says so.
// Reuses sample-tracking-view.js's well ids and colors and summary-view.js's
// renderSummaryTadmChart (same global-function convention as the other views).

const _TD_SIDES = [["aspirate", "Aspirate"], ["dispense", "Dispense"]];

// Liquid class pipettingProperties: [key, label, unit], in display order.
const _TD_CLASS_FIELDS = [
  ["flowRate", "Flow rate", "µL/s"],
  ["mixFlowRate", "Mix flow rate", "µL/s"],
  ["airTransportVolume", "Air transport volume", "µL"],
  ["blowOutVolume", "Blow-out volume", "µL"],
  ["swapSpeed", "Swap speed", "mm/s"],
  ["settlingTime", "Settling time", "s"],
  ["overAspirateVolume", "Over-aspirate volume", "µL"],
  ["clotRetractHeight", "Clot retract height", "mm"],
  ["stopFlowRate", "Stop flow rate", "µL/s"],
  ["stopBackVolume", "Stop-back volume", "µL"],
];

const _TD_CURVE_COLORS = { aspirate: "#2563eb", dispense: "#ea580c" };

const _TD_LLD = ["Off", "Max", "High", "Mid", "Low"];

// Command settings: name -> [label, unit or value formatter].
const _TD_SETTINGS = {
  aspirate_mode: ["Aspirate mode", { 0: "Normal", 1: "Consecutive", 2: "Aspirate all" }],
  dispense_mode: ["Dispense mode", {
    0: "Jet, part volume", 1: "Jet, empty tip", 2: "Surface, part volume", 3: "Surface, empty tip",
    4: "Drain tip, jet", 8: "From liquid class", 9: "Blow out tip",
  }],
  capacitive_lld: ["Capacitive LLD", { ..._TD_LLD, 5: "From labware" }],
  pressure_lld: ["Pressure LLD", { ..._TD_LLD, 5: "From liquid class" }],
  liquid_following: ["Liquid following", null],
  tip_tracking_factor: ["Liquid following factor", null],
  submerge_depth: ["Submerge depth", "mm"],
  fixed_height: ["Fixed height", "mm"],
  max_lld_difference: ["Max LLD difference", "mm"],
  mix_cycles: ["Mix cycles", null],
  mix_position: ["Mix position", "mm"],
  mix_volume: ["Mix volume", "µL"],
  air_transport_retract_dist: ["Air transport retract distance", "mm"],
  touch_off: ["Touch off", { 0: "Off", 1: "On" }],
  touch_off_height: ["Touch off height", "mm"],
  use_side_touch: ["Side touch", null],
  minimize_z_move: ["Minimize Z move", null],
  adc: ["Anti-droplet control (ADC)", null],
  mad_enabled: ["Monitored air displacement (MAD)", null],
  mad_threshold: ["MAD threshold", null],
  tadm: ["TADM", null],
  labware_surface_distance: ["Distance above labware", "mm"],
  start_x_offset: ["Start X offset", "mm"],
  x_speed: ["X speed", "mm/s"],
  x_acceleration_distance: ["X acceleration distance", "mm"],
  dispense_direction: ["Dispense direction", null],
};

function _tdEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined && text !== null) el.textContent = text;
  return el;
}

function _tdNumber(value, digits = 2) {
  return typeof value === "number" ? String(Number(value.toFixed(digits))) : String(value);
}

function _tdHas(value) {
  return value !== null && value !== undefined && value !== "";
}

// The step's definition of a liquid class (names compare without case).
function _tdDefinition(step, name) {
  if (!step || !name) return null;
  const wanted = String(name).toLowerCase();
  const key = Object.keys(step.definitions || {}).find((k) => k.toLowerCase() === wanted);
  return key ? step.definitions[key] : null;
}

function _tdSettingText(name, value) {
  const [, format] = _TD_SETTINGS[name] || [];
  if (typeof value === "boolean") return value ? "On" : "Off";
  if (value && typeof value === "object") return Object.entries(value).map(([k, v]) => `${k}: ${v}`).join(", ");
  if (format && typeof format === "object") return format[value] ?? String(value);
  return typeof format === "string" ? `${_tdNumber(value)} ${format}` : _tdNumber(value);
}

class TransferDetailModal {
  constructor() {
    this.modalEl = document.getElementById("transfer-detail-modal");
    this.titleEl = document.getElementById("transfer-detail-title");
    this.bodyEl = document.getElementById("transfer-detail-body");
    document.getElementById("transfer-detail-close").addEventListener("click", () => this.close());
    this.modalEl.addEventListener("click", (event) => {
      if (event.target === this.modalEl) this.close(); // click on the dimmed backdrop
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !this.modalEl.hidden) this.close();
    });
    this.tab = "class";
  }

  // transfer: {title, channel, volume, sides: {aspirate, dispense}} where a side
  // is null (nothing recorded) or {labware, well, barcode, layout, positions
  // (the step's positions in that labware), selected (this transfer's position,
  // or null), step, level_mm, level_volume_ul, volume, color, errors, failure,
  // tadm}.
  show(transfer) {
    this.transfer = transfer;
    this.tab = "class";
    this._render();
    this.modalEl.hidden = false;
    this.bodyEl.scrollTop = 0;
  }

  close() {
    this.modalEl.hidden = true;
  }

  _render() {
    const { sides } = this.transfer;
    this.titleEl.textContent = this.transfer.title || "Transfer details";
    this.bodyEl.innerHTML = "";

    const summary = _tdEl("div", "td-summary");
    if (this.transfer.channel !== null && this.transfer.channel !== undefined) {
      const color = _sampleChannelColor(this.transfer.channel);
      const pill = _tdEl("span", "sample-pill sample-pill-channel");
      if (color) {
        pill.style.setProperty("--pill-color", color);
        const dot = _tdEl("span", "sample-source-swatch");
        dot.style.background = color;
        pill.appendChild(dot);
      }
      pill.appendChild(document.createTextNode(this.transfer.channel === "MPH" ? "MPH" : `CH ${this.transfer.channel}`));
      summary.appendChild(pill);
    }
    if (_tdHas(this.transfer.volume)) summary.appendChild(_tdEl("span", "td-summary-volume", `${_tdNumber(this.transfer.volume)} µL`));
    this.bodyEl.appendChild(summary);
    const rounds = this._roundsBar();
    if (rounds) this.bodyEl.appendChild(rounds);

    this.bodyEl.appendChild(this._columns((side, name) => this._labwarePanel(side, name)));

    const errorCount = _TD_SIDES.reduce((n, [key]) => n + this._errorCount(sides[key]), 0);
    const tabs = _tdEl("div", "sample-mode-toggle td-tabs");
    tabs.setAttribute("role", "tablist");
    [["class", "Liquid class"], ["settings", "Settings"], ["errors", `Errors & recovery (${errorCount})`]].forEach(([value, label]) => {
      const button = _tdEl("button", "sample-mode-btn", label);
      button.type = "button";
      button.setAttribute("role", "tab");
      button.setAttribute("aria-selected", String(this.tab === value));
      button.classList.toggle("active", this.tab === value);
      if (value === "errors" && errorCount) button.classList.add("td-tab-error");
      button.addEventListener("click", () => {
        this.tab = value;
        this._rerender();
      });
      tabs.appendChild(button);
    });
    this.bodyEl.appendChild(tabs);
    const panels = {
      class: (side, name) => this._classPanel(side, name),
      settings: (side) => this._settingsPanel(side),
      errors: (side) => this._errorsPanel(side),
    };
    this.bodyEl.appendChild(this._columns(panels[this.tab]));
    if (this.tab === "class") this._correctionBoxes().forEach((box) => this.bodyEl.appendChild(box));

    this.bodyEl.appendChild(_tdEl("div", "td-section-title", "TADM pressure curves"));
    const charts = [];
    this.bodyEl.appendChild(this._columns((side, name) => {
      const host = _tdEl("div", "td-chart");
      if (side?.tadm) charts.push([host, side.tadm]);
      else host.appendChild(_tdEl("div", "summary-empty-hint", `No TADM data for the ${name}.`));
      return host;
    }));
    charts.forEach(([host, tadm]) => renderSummaryTadmChart(host, [_toChartCurve(tadm)]));
  }

  _rerender() {
    const scroll = this.bodyEl.scrollTop;
    this._render();
    this.bodyEl.scrollTop = scroll;
  }

  // The dispense rounds of this aspirate: shown when it was dispensed more than
  // once, or with a part-volume liquid class (which is meant to be).
  _roundsBar() {
    const rounds = this.transfer.rounds || [];
    const { aspirate, dispense } = this.transfer.sides;
    const side = dispense || aspirate;
    const mode = _tdDefinition(side?.step, side?.liquid_class)?.appliesTo?.dispenseMode || "";
    if (!rounds.length || (rounds.length === 1 && !/part/i.test(mode))) return null;
    const bar = _tdEl("div", "td-rounds");
    bar.appendChild(_tdEl("span", "td-subtitle", "Dispense rounds"));
    const toggle = _tdEl("div", "sample-mode-toggle td-tabs");
    toggle.setAttribute("role", "tablist");
    rounds.forEach((round, index) => {
      const volume = _tdHas(round.volume) ? ` · ${_tdNumber(round.volume)} µL` : "";
      const button = _tdEl("button", "sample-mode-btn", `${index + 1}: ${round.well}${volume}`);
      button.type = "button";
      button.title = `${round.labware}@${round.well}`;
      button.setAttribute("role", "tab");
      const active = index === this.transfer.activeRound;
      button.setAttribute("aria-selected", String(active));
      button.classList.toggle("active", active);
      if (round.hasError) button.classList.add("td-tab-error");
      button.addEventListener("click", () => {
        this.transfer = this.transfer.selectRound(index);
        this._rerender();
      });
      toggle.appendChild(button);
    });
    bar.appendChild(toggle);
    const total = rounds.reduce((sum, r) => sum + (Number(r.volume) || 0), 0);
    const aspirated = aspirate?.volume;
    bar.appendChild(_tdEl("span", "td-rounds-total",
      `${_tdHas(aspirated) ? `Aspirated ${_tdNumber(aspirated)} µL · ` : ""}dispensed ${_tdNumber(total)} µL in ${rounds.length} round${rounds.length === 1 ? "" : "s"}`));
    return bar;
  }

  // The correction curve below the two parameter columns: one combined box when
  // both sides use the same curve (the usual case), else one per side.
  _correctionBoxes() {
    const found = _TD_SIDES.map(([key, label]) => {
      const side = this.transfer.sides[key];
      const points = _tdDefinition(side?.step, side?.liquid_class)?.pipettingProperties?.correction;
      if (!points?.length) return null;
      const sorted = points.map((p) => ({ x: Number(p.targetedVolume), y: Number(p.correctedVolume) })).sort((a, b) => a.x - b.x);
      const volume = Number(side.volume_requested);
      let marker = null;
      if (key === "dispense") marker = this._dispenseMarker(label);
      else if (_tdHas(side.volume_requested) && Number.isFinite(volume)) marker = { side: key, label, volume };
      return { points: sorted, name: side.liquid_class, marker };
    });
    const present = found.filter(Boolean);
    if (!present.length) return [];
    const same = present.length === 2 && JSON.stringify(present[0].points) === JSON.stringify(present[1].points);
    const groups = same ? [{ ...present[0], markers: present.map((p) => p.marker).filter(Boolean) }]
      : present.map((p) => ({ ...p, markers: p.marker ? [p.marker] : [] }));
    return groups.map((group) => this._correctionBox(group));
  }

  // A dispense walks back down the curve from the aspirated volume: with 550 uL
  // in the tip, a first dispense of 100 uL covers 550 -> 450, the next starts at
  // 450, and so on. {rounds: [{from, to, volume}], active} or null when the
  // aspirated volume isn't known.
  _dispenseMarker(label) {
    const aspirated = Number(this.transfer.sides.aspirate?.volume_requested ?? NaN);
    const list = this.transfer.rounds || [];
    const active = this.transfer.activeRound || 0;
    if (!Number.isFinite(aspirated) || !list[active]) return null;
    let held = aspirated;
    const rounds = list.map((round) => {
      const volume = Number(round.volume) || 0;
      const from = held;
      held = Math.max(0, Number((held - volume).toFixed(6)));
      return { from, to: held, volume };
    });
    return { side: "dispense", label, volume: rounds[active].volume, rounds, active };
  }

  _correctionBox({ points, name, markers }) {
    const box = _tdEl("div", "td-column");
    const sides = markers.map((m) => m.label).join(" / ");
    box.appendChild(_tdEl("div", "td-column-title", `Correction curve${sides ? ` · ${sides}` : ""}`));
    const panel = _tdEl("div", "td-panel");
    panel.appendChild(_tdEl("div", "td-class-name", name));

    // Where each side falls: the aspirate on a point or between two, the dispense
    // on the stretch of curve it empties.
    const hits = markers.map((marker) => {
      if (!marker.rounds) return { ...marker, ..._tdLocate(points, marker.volume) };
      const { from, to } = marker.rounds[marker.active];
      const top = _tdLocate(points, from);
      const bottom = _tdLocate(points, to);
      return { ...marker, from, to, fromCorrected: top.corrected, toCorrected: bottom.corrected, low: bottom.low, high: top.high };
    });
    const legend = _tdEl("div", "td-curve-legend");
    hits.forEach((hit) => {
      const item = _tdEl("span", "td-curve-legend-item");
      const dot = _tdEl("span", "sample-legend-dot");
      dot.style.background = _TD_CURVE_COLORS[hit.side];
      item.appendChild(dot);
      let where;
      let label = `${hit.label} ${_tdNumber(hit.volume)} µL`;
      if (hit.rounds) {
        if (hit.rounds.length > 1) label = `Dispense ${hit.active + 1} of ${hit.rounds.length}, ${_tdNumber(hit.volume)} µL`;
        where = `${_tdNumber(hit.from)} → ${_tdNumber(hit.to)} µL on the curve`;
        where += hit.fromCorrected === null || hit.toCorrected === null
          ? " (outside the curve's volume range)"
          : `, corrected ≈ ${_tdNumber(hit.fromCorrected)} → ${_tdNumber(hit.toCorrected)} µL (${_tdNumber(hit.fromCorrected - hit.toCorrected)} µL moved)`;
      } else if (hit.low === null) where = "outside the curve's volume range";
      else if (hit.low === hit.high) where = `on the ${_tdNumber(points[hit.low].x)} µL point → ${_tdNumber(points[hit.low].y)} µL`;
      else where = `in ${_tdNumber(points[hit.low].x)}–${_tdNumber(points[hit.high].x)} µL → ≈ ${_tdNumber(hit.corrected)} µL`;
      item.appendChild(document.createTextNode(`${label}: ${where}`));
      legend.appendChild(item);
    });
    if (hits.length) panel.appendChild(legend);
    panel.appendChild(_tdCurveChart(points, hits));

    const scroll = _tdEl("div", "td-curve-table-wrap");
    const table = _tdEl("table", "td-curve-table");
    [["Target (µL)", "x"], ["Corrected (µL)", "y"]].forEach(([label, key]) => {
      const row = _tdEl("tr");
      row.appendChild(_tdEl("th", null, label));
      points.forEach((point, index) => {
        const cell = _tdEl("td", null, _tdNumber(point[key]));
        hits.forEach((hit) => {
          if (hit.low === null || hit.high === null) return;
          // The dispense covers a stretch; the aspirate its two bounding points.
          const inside = hit.rounds ? index >= hit.low && index <= hit.high : index === hit.low || index === hit.high;
          if (inside) cell.classList.add(`hit-${hit.side}`);
        });
        row.appendChild(cell);
      });
      table.appendChild(row);
    });
    scroll.appendChild(table);
    panel.appendChild(scroll);
    box.appendChild(panel);
    return box;
  }

  // Two columns, aspirate left and dispense right, each under its own heading.
  _columns(build) {
    const row = _tdEl("div", "td-columns");
    _TD_SIDES.forEach(([key, label]) => {
      const column = _tdEl("div", "td-column");
      column.appendChild(_tdEl("div", "td-column-title", label));
      column.appendChild(build(this.transfer.sides[key], key));
      row.appendChild(column);
    });
    return row;
  }

  _rows(pairs) {
    const list = _tdEl("dl", "td-rows");
    pairs.forEach(([label, value]) => {
      list.appendChild(_tdEl("dt", null, label));
      list.appendChild(_tdEl("dd", null, value));
    });
    return list;
  }

  _labwarePanel(side, name) {
    const panel = _tdEl("div", "td-panel");
    if (!side) {
      panel.appendChild(_tdEl("div", "summary-empty-hint", `No ${name} was recorded for this transfer.`));
      return panel;
    }
    const wells = side.selected ? side.well : [...new Set(side.positions.map((p) => p.well))].join(", ") || side.well;
    panel.appendChild(this._rows([
      ["Labware", side.labware || "Unknown"],
      ["Barcode", side.barcode || side.layout?.barcode || "—"],
      ["Well", wells && wells.length > 60 ? `${wells.slice(0, 57)}…` : wells || "—"],
      ["Volume", _tdHas(side.volume) ? `${_tdNumber(side.volume)} µL` : "—"],
    ]));
    panel.appendChild(this._graphic(side));

    const level = _tdEl("div", "td-level");
    if (_tdHas(side.level_mm) || _tdHas(side.level_volume_ul)) {
      level.classList.add("detected");
      level.appendChild(this._rows([
        ["Detected liquid level", _tdHas(side.level_mm) ? `${_tdNumber(side.level_mm)} mm` : "—"],
        ["Detected liquid volume", _tdHas(side.level_volume_ul) ? `${_tdNumber(side.level_volume_ul, 1)} µL` : "—"],
      ]));
    } else {
      const settings = side.settings;
      const lld = settings && (Number(settings.capacitive_lld) > 0 || Number(settings.pressure_lld) > 0);
      level.appendChild(_tdEl("div", "summary-empty-hint",
        lld ? "LLD was on, but no liquid level was reported." : "No liquid level detected (cLLD / pLLD not used or not recorded)."));
    }
    panel.appendChild(level);
    return panel;
  }

  // The labware as a grid of wells: this transfer's well solid with a ring, the
  // other wells the same command used faintly tinted. A reservoir is one filled
  // rectangle shaped like its rows x cols.
  _graphic(side) {
    const host = _tdEl("div", "td-graphic");
    const layout = side.layout;
    if (!layout || !layout.rows || !layout.cols) {
      host.appendChild(_tdEl("div", "summary-empty-hint", "No labware layout available."));
      return host;
    }
    const color = side.color || "var(--color-primary)";
    if (layout.labware_class === "reservoir") {
      const box = _tdEl("div", "td-reservoir", side.labware);
      const ratio = Math.max(0.5, Math.min(4, layout.cols / layout.rows));
      box.style.width = `${Math.round(Math.min(300, 170 * ratio))}px`;
      box.style.height = `${Math.round(Math.min(170, 300 / ratio))}px`;
      box.style.background = color;
      box.title = side.labware;
      host.appendChild(box);
      return host;
    }
    const size = layout.rows > 24 ? 7 : layout.cols > 12 || layout.rows > 16 ? 11 : 20;
    const grid = _tdEl("div", "td-grid");
    grid.style.gridTemplateColumns = `18px repeat(${layout.cols}, ${size}px)`;
    grid.appendChild(_tdEl("div"));
    for (let col = 1; col <= layout.cols; col++) {
      grid.appendChild(_tdEl("div", "sample-well-label", size > 12 || col === 1 || col % 4 === 0 ? String(col) : ""));
    }
    const used = new Set(side.positions.map((p) => String(p.well).toUpperCase()));
    // Without one position of its own (a whole-head or single-pool source), every used well is marked.
    const selected = side.selected ? String(side.selected.well).toUpperCase() : side.well ? String(side.well).toUpperCase() : null;
    const hasSelected = selected !== null && used.has(selected);
    for (let rowIndex = 0; rowIndex < layout.rows; rowIndex++) {
      grid.appendChild(_tdEl("div", "sample-well-label", layout.numeric_addressing ? "" : _sampleIndexToAlphaLabel(rowIndex)));
      for (let col = 1; col <= layout.cols; col++) {
        const wellId = _sampleEmitWell(rowIndex, col, layout.rows, layout.cols, layout.numeric_addressing, layout.pattern || "COLUMN_MAJOR");
        const well = _tdEl("div", "td-well");
        well.style.width = well.style.height = `${size}px`;
        well.title = `${side.labware}@${wellId}`;
        const id = wellId.toUpperCase();
        if (hasSelected && id === selected) {
          well.classList.add("selected");
          well.style.background = color;
        } else if (used.has(id)) {
          well.classList.add(hasSelected ? "used" : "filled");
          well.style.background = color;
        }
        grid.appendChild(well);
      }
    }
    host.appendChild(grid);
    return host;
  }

  _classPanel(side, name) {
    const panel = _tdEl("div", "td-panel");
    const definition = side ? _tdDefinition(side.step, side.liquid_class) : null;
    const properties = definition?.pipettingProperties?.[name];
    if (side?.liquid_class) panel.appendChild(_tdEl("div", "td-class-name", side.liquid_class));
    if (!properties) {
      panel.appendChild(_tdEl("div", "summary-empty-hint", "No liquid class parameters available."));
      return panel;
    }
    const applies = definition.appliesTo || {};
    const about = [
      ["Liquid", applies.liquid],
      ["Tip type", applies.tipType],
      ["Class dispense mode", applies.dispenseMode],
      ["Device", applies.pipettingDevice],
      ["Version", definition.version],
      ["TADM in class", definition.tadmEnabled === undefined ? null : definition.tadmEnabled ? "On" : "Off"],
    ].filter(([, value]) => _tdHas(value));
    if (about.length) panel.appendChild(this._rows(about));
    panel.appendChild(_tdEl("div", "td-subtitle", `${name === "aspirate" ? "Aspirate" : "Dispense"} parameters`));
    const known = new Set(_TD_CLASS_FIELDS.map(([key]) => key));
    const fields = _TD_CLASS_FIELDS.filter(([key]) => _tdHas(properties[key]))
      .map(([key, label, unit]) => [label, `${_tdNumber(properties[key])} ${unit}`])
      .concat(Object.entries(properties).filter(([key]) => !known.has(key)).map(([key, value]) => [key, _tdNumber(value)]));
    panel.appendChild(this._rows(fields));

    const lld = definition.pipettingProperties.detection?.lld;
    if (name === "aspirate" && lld) {
      panel.appendChild(_tdEl("div", "td-subtitle", "Detection"));
      panel.appendChild(this._rows([
        ["Pressure sensitivity", String(lld.pressureSensitivity ?? "—")],
        ["Max LLD height difference", `${lld.lldMaxHeightDifference ?? "—"} mm`],
      ]));
    }
    return panel;
  }

  _settingsPanel(side) {
    const panel = _tdEl("div", "td-panel");
    const settings = side?.settings;
    if (!settings || !Object.keys(settings).length) {
      panel.appendChild(_tdEl("div", "summary-empty-hint", "No settings available."));
      return panel;
    }
    const order = Object.keys(_TD_SETTINGS);
    const rank = (key) => (order.includes(key) ? order.indexOf(key) : order.length);
    panel.appendChild(this._rows(Object.entries(settings)
      .sort(([a], [b]) => rank(a) - rank(b))
      .map(([key, value]) => [(_TD_SETTINGS[key] || [key.replace(/_/g, " ")])[0], _tdSettingText(key, value)])));
    return panel;
  }

  _errorCount(side) {
    if (!side) return 0;
    return (side.errors || []).length || (side.failure ? 1 : 0);
  }

  _errorsPanel(side) {
    const panel = _tdEl("div", "td-panel");
    if (!this._errorCount(side)) {
      panel.appendChild(_tdEl("div", "summary-empty-hint", side ? "No errors." : "Nothing recorded."));
      return panel;
    }
    (side.errors || []).forEach((error) => {
      const card = _tdEl("div", "td-error");
      card.appendChild(_tdEl("div", "td-error-title", error.title || error.message || error.code || "Instrument error"));
      const rows = [
        ["Message", error.title ? error.message : null],
        ["Code", [error.code, error.detail_code].filter(_tdHas).join(" / ")],
        ["Channel", _tdHas(error.channel) ? String(error.channel) : null],
        ["Position", error.position],
        ["Time", error.time ? new Date(error.time).toLocaleTimeString(undefined, { hour12: false }) : null],
        ["Recovery", error.recovery || "Not recorded"],
        ["Recovery inputs", (error.inputs || []).map((i) => `${i.name}: ${i.value}`).join(", ")],
        ["Decided by", error.decided_by],
      ].filter(([, value]) => _tdHas(value));
      card.appendChild(this._rows(rows));
      panel.appendChild(card);
    });
    if (side.failure) {
      const card = _tdEl("div", "td-error");
      card.appendChild(_tdEl("div", "td-error-title", "Command failed"));
      card.appendChild(_tdEl("div", "td-error-message", side.failure));
      panel.appendChild(card);
    }
    return panel;
  }
}

// Where *volume* sits on a sorted curve: {low, high} point indexes (equal on a
// point; null outside the curve) and the linearly interpolated corrected volume.
function _tdLocate(points, volume) {
  const exact = points.findIndex((p) => Math.abs(p.x - volume) < 1e-6);
  if (exact >= 0) return { low: exact, high: exact, corrected: points[exact].y };
  const high = points.findIndex((p) => p.x > volume);
  if (high <= 0) return { low: null, high: null, corrected: null };
  const a = points[high - 1];
  const b = points[high];
  return { low: high - 1, high, corrected: a.y + ((volume - a.x) / (b.x - a.x)) * (b.y - a.y) };
}

// Corrected volume against target volume: the aspirate's volume marked (its
// segment shaded) and the stretch the shown dispense empties, in that side's color.
function _tdCurveChart(points, hits) {
  const W = 1000, H = 280, PAD = { top: 14, right: 20, bottom: 38, left: 62 };
  const cw = W - PAD.left - PAD.right;
  const ch = H - PAD.top - PAD.bottom;
  const xMax = Math.max(...points.map((p) => p.x), ...hits.map((h) => (h.rounds ? h.rounds[0].from : h.volume))) || 1;
  const yMax = Math.max(...points.map((p) => p.y)) || 1;
  const toX = (v) => PAD.left + (v / xMax) * cw;
  const toY = (v) => PAD.top + (1 - v / yMax) * ch;
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("class", "td-curve");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Correction curve: corrected volume by target volume");
  const add = (tag, attrs, text) => {
    const el = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([key, value]) => el.setAttribute(key, value));
    if (text !== undefined) el.textContent = text;
    svg.appendChild(el);
    return el;
  };

  for (let i = 0; i <= 4; i++) {
    const x = (xMax * i) / 4;
    const y = (yMax * i) / 4;
    add("line", { x1: PAD.left, x2: PAD.left + cw, y1: toY(y), y2: toY(y), class: "grid" });
    add("text", { x: PAD.left - 8, y: toY(y) + 4, "text-anchor": "end" }, _tdNumber(y, 0));
    add("text", { x: toX(x), y: PAD.top + ch + 16, "text-anchor": "middle" }, _tdNumber(x, 0));
  }
  add("text", { x: PAD.left + cw / 2, y: H - 4, "text-anchor": "middle" }, "Target volume (µL)");
  add("text", { x: 14, y: PAD.top + ch / 2, "text-anchor": "middle", transform: `rotate(-90 14 ${PAD.top + ch / 2})` }, "Corrected (µL)");

  const shade = (from, to, side, opacity) => {
    add("rect", { x: toX(from), y: PAD.top, width: Math.max(1, toX(to) - toX(from)), height: ch, fill: _TD_CURVE_COLORS[side], "fill-opacity": opacity });
  };
  hits.forEach((hit) => {
    if (hit.rounds) shade(hit.to, Math.min(hit.from, xMax), hit.side, 0.18);
    else if (hit.low !== null && hit.low !== hit.high) shade(points[hit.low].x, points[hit.high].x, hit.side, 0.08);
  });
  add("polyline", { points: points.map((p) => `${toX(p.x)},${toY(p.y)}`).join(" "), class: "line" });
  points.forEach((p) => {
    add("circle", { cx: toX(p.x), cy: toY(p.y), r: 3.5, class: "point" })
      .appendChild(document.createElementNS(NS, "title")).textContent = `${_tdNumber(p.x)} µL → ${_tdNumber(p.y)} µL`;
  });

  // The dispense: its stretch of curve, from the filled tip downwards, and a strip
  // along the axis with every round numbered (the shown one solid).
  hits.filter((hit) => hit.rounds).forEach((hit) => {
    const color = _TD_CURVE_COLORS[hit.side];
    if (hit.fromCorrected !== null && hit.toCorrected !== null) {
      const path = [{ x: hit.to, y: hit.toCorrected }]
        .concat(points.filter((p) => p.x > hit.to && p.x < hit.from))
        .concat([{ x: hit.from, y: hit.fromCorrected }]);
      add("polyline", { points: path.map((p) => `${toX(p.x)},${toY(p.y)}`).join(" "), fill: "none", stroke: color, "stroke-width": 5, "stroke-linecap": "round" });
      add("circle", { cx: toX(hit.from), cy: toY(hit.fromCorrected), r: 5, fill: "#ffffff", stroke: color, "stroke-width": 2.5 });
      add("circle", { cx: toX(hit.to), cy: toY(hit.toCorrected), r: 6, fill: color, stroke: "#ffffff", "stroke-width": 1.5 });
    }
    const y = PAD.top + ch - 11;
    hit.rounds.forEach((round, index) => {
      const x = toX(round.to);
      const width = Math.max(1, toX(Math.min(round.from, xMax)) - x);
      const active = index === hit.active;
      add("rect", { x: x + 0.5, y, width: Math.max(1, width - 1), height: 11, rx: 2, fill: color, "fill-opacity": active ? 1 : 0.28 })
        .appendChild(document.createElementNS(NS, "title")).textContent =
          `Dispense ${index + 1}: ${_tdNumber(round.from)} → ${_tdNumber(round.to)} µL`;
      if (width > 14) {
        add("text", { x: x + width / 2, y: y + 9, "text-anchor": "middle", class: active ? "round active" : "round" }, `${index + 1} ←`);
      }
    });
  });

  // The aspirate: its volume marked on the curve.
  hits.filter((hit) => !hit.rounds && hit.low !== null).forEach((hit) => {
    const color = _TD_CURVE_COLORS[hit.side];
    const x = toX(hit.volume);
    const y = toY(hit.corrected);
    add("line", { x1: x, x2: x, y1: y, y2: PAD.top + ch, stroke: color, "stroke-width": 1.5, "stroke-dasharray": "5 4" });
    add("circle", { cx: x, cy: y, r: 5, fill: color, stroke: "#ffffff", "stroke-width": 1.5 });
  });
  return svg;
}

// A tadm_result message in the shape renderSummaryTadmChart draws.
function _toChartCurve(tadm) {
  return {
    curve_id: tadm.transfer_id,
    channel_number: tadm.channel,
    error: tadm.error_code,
    curve_flagged: tadm.curve_flagged,
    curve_points: tadm.curve_points,
  };
}
