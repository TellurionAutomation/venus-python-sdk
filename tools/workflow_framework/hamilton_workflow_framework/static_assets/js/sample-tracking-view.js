// Renders the "Sample Tracking" tab: one card per labware that has received
// at least one dispense ("target"), driven live by sample_labware_info/
// sample_event WS messages from the running subprocess (see script_runner.py's
// bootstrap item 8). Plates render as a well grid (including untouched cells,
// so "nothing happened here" is visually meaningful); anything else (e.g. a
// tube rack) renders as a list of only the wells actually touched. Clicking a
// well expands an inline breakdown of every aspirate/dispense step that
// touched it, color-coded by source.

// Same categorical palette as summary-view.js's TADM chart, kept as a local
// copy (not a shared import -- this app has no module system linking view
// files) so source colors here stay visually consistent with the rest of the
// app rather than introducing an unrelated palette.
const SAMPLE_SOURCE_COLORS_LIGHT = ["#2a78d6", "#1baf7a", "#eda100", "#008300", "#4a3aa7", "#e34948", "#e87ba4", "#eb6834"];
const SAMPLE_SOURCE_COLORS_DARK = ["#3987e5", "#199e70", "#c98500", "#008300", "#9085e9", "#e66767", "#d55181", "#d95926"];

// Up to 16 distinct channel colors (a STAR/Vantage has at most 16 channels),
// readable on both themes. Channel n uses entry n-1.
const SAMPLE_CHANNEL_COLORS = [
  "#dc2626", "#ea580c", "#eab308", "#78be20", "#16a34a", "#10b981", "#0891b2", "#2563eb",
  "#7c3aed", "#c026d3", "#ec4899", "#92400e", "#64748b", "#134e4a", "#1e3a8a", "#831843",
];
// Every well touched by an MPH (96/384 head) shares one color.
const SAMPLE_MPH_COLOR = "#7048e8";
// Volume heat map ends: low = blue, high = red.
const SAMPLE_VOLUME_LOW = [59, 130, 246];
const SAMPLE_VOLUME_HIGH = [239, 68, 68];

function _sampleVolumeColor(fraction) {
  const f = Math.max(0, Math.min(1, fraction));
  const c = SAMPLE_VOLUME_LOW.map((lo, i) => Math.round(lo + (SAMPLE_VOLUME_HIGH[i] - lo) * f));
  return `rgb(${c[0]}, ${c[1]}, ${c[2]})`;
}

// 1-based channel number from a step's "channel" (number, "3", or "MPH");
// null when it isn't a single channel (e.g. a "1,2,3" multi-channel label).
// Color of a step's channel ("MPH" -> the shared head color), or null.
function _sampleChannelColor(channel) {
  if (channel === "MPH") return SAMPLE_MPH_COLOR;
  const n = _sampleChannelNumber(channel);
  return n === null ? null : SAMPLE_CHANNEL_COLORS[(n - 1) % SAMPLE_CHANNEL_COLORS.length];
}

function _sampleChannelNumber(channel) {
  if (channel === "MPH") return null;
  const n = Number(channel);
  return Number.isInteger(n) && n >= 1 ? n : null;
}

function _sampleSourceColors() {
  const theme = document.documentElement.getAttribute("data-theme");
  return theme === "dark" ? SAMPLE_SOURCE_COLORS_DARK : SAMPLE_SOURCE_COLORS_LIGHT;
}

// Mirrors hamilton_venus.models.position.LabwareLayoutSpec's
// _index_to_alpha_label/cell_to_number/emit_well exactly (0-based row index,
// 1-based column -> well id), so a plate's full grid -- including untouched
// cells -- can be rendered without waiting for an event to reveal each well's
// real id.
function _sampleIndexToAlphaLabel(index) {
  let label = "";
  let n = index;
  for (;;) {
    label = String.fromCharCode(65 + (n % 26)) + label;
    n = Math.floor(n / 26) - 1;
    if (n < 0) return label;
  }
}

function _sampleCellToNumber(rowIndex, col, rows, cols, pattern) {
  if (pattern === "ROW_MAJOR") return rowIndex * cols + (col - 1) + 1;
  return (col - 1) * rows + rowIndex + 1;
}

function _sampleEmitWell(rowIndex, col, rows, cols, numericAddressing, pattern) {
  if (numericAddressing) return String(_sampleCellToNumber(rowIndex, col, rows, cols, pattern));
  return `${_sampleIndexToAlphaLabel(rowIndex)}${col}`;
}

class SampleTrackingView {
  constructor(bodyEl, { transferModal = null, reportModal = null } = {}) {
    this.bodyEl = bodyEl;
    this.transferModal = transferModal;
    this._stepsById = new Map(); // step_id -> sample_step message
    this.reportModal = reportModal;
    // labware id -> {labware_class, rows, cols, numeric_addressing, pattern,
    // wells: {well -> {current_volume_ul, has_error, dominant_source_key, steps: []}}}
    this.labware = {};
    this.sourceColors = {}; // source labware -> palette index, first-seen order (a source is a whole labware, not a well)
    this.selectedWell = null; // {labware, well} or null
    this.activeFilter = "all"; // "all" | "plate" | "tube_rack" | "errors"
    this.colorMode = "source"; // "source" | "channel" | "volume" (survives reset())
    // transfer_id -> raw tadm_result message. Populated live as curves arrive
    // (see applyTadm) -- may still be empty when a breakdown row referencing
    // it first renders, since a tadm_result can arrive slightly after (or
    // before) the sample_event it belongs to; re-rendering on each one keeps
    // a row's clickability current once its curve does show up.
    this._tadmByTransferId = new Map();
    // aspirate transfer_id -> {labware, well} of the dispense that used it
    // (a dispense's source_transfer_id), so an aspirate row can show where
    // its liquid went. Kept separately because the aspirate may arrive after
    // that dispense (held until its labware became a target).
    this._targetByAspirateId = new Map();
    this._render();
  }

  reset() {
    // Called when a new run starts, mirroring ConsumablesView.reset() -- drop
    // every card/well from the previous run rather than letting stale state
    // linger into the new one.
    this.labware = {};
    this.sourceColors = {};
    this.selectedWell = null;
    this.activeFilter = "all";
    this._tadmByTransferId.clear();
    this._targetByAspirateId.clear();
    this._stepsById.clear();
    this.transferModal?.close();
    this._render();
  }

  // One aspirate/dispense command's details (sample_step), for the transfer
  // popup; looked up when a row is opened, so nothing needs redrawing.
  applyStep(msg) {
    this._stepsById.set(msg.step_id, msg);
  }

  applyTadm(msg) {
    this._tadmByTransferId.set(msg.transfer_id, msg);
    this._render();
  }

  addLabware(msg) {
    const existing = this.labware[msg.labware];
    if (existing) {
      // Re-sent when the labware's barcode changes after it was first shown
      // (e.g. assigned later with set_barcodes) -- update just the barcode.
      if (msg.barcode && msg.barcode !== existing.barcode) {
        existing.barcode = msg.barcode;
        this._render();
      }
      return;
    }
    this.labware[msg.labware] = {
      labware_class: msg.labware_class,
      rows: msg.rows,
      cols: msg.cols,
      numeric_addressing: msg.numeric_addressing,
      pattern: msg.pattern || "COLUMN_MAJOR",
      barcode: msg.barcode || null,
      wells: {},
    };
    this._render();
  }

  applyEvent(msg) {
    // The bootstrap always announces a labware (sample_labware_info) before
    // its first sample_event, so this fallback only guards a dropped/
    // reordered WS delivery, not the normal case.
    const entry = this.labware[msg.labware] || (this.labware[msg.labware] = {
      labware_class: "unknown", rows: 8, cols: 12, numeric_addressing: false, pattern: "COLUMN_MAJOR",
      barcode: null, wells: {},
    });
    const well = entry.wells[msg.well] || (entry.wells[msg.well] = {
      current_volume_ul: 0, has_error: false, dominant_source_key: null, steps: [],
    });
    well.current_volume_ul = msg.current_volume_ul;
    // A failed transfer, or one that hit an instrument error and was recovered
    // (sample_event's "errors") -- both mark the well, its card's Error badge
    // and the "Errors only" filter.
    if (!msg.success || (msg.errors && msg.errors.length > 0)) well.has_error = true;
    // Only a dispense step carries a source_key -- an aspirate-out never
    // recolors the well (design: this well itself IS the source for
    // whatever downstream dispense uses it, not the other way around).
    if (msg.source_labware) {
      if (!(msg.source_labware in this.sourceColors)) this.sourceColors[msg.source_labware] = Object.keys(this.sourceColors).length;
      well.dominant_source_key = msg.source_labware;
    }
    well.steps.push(msg);
    if (msg.operation === "dispense" && msg.source_transfer_id !== null && msg.source_transfer_id !== undefined) {
      this._targetByAspirateId.set(msg.source_transfer_id, { labware: msg.labware, well: msg.well });
    }
    this._render();
  }

  // Where an aspirate's liquid was dispensed ({labware, well, barcode}), or null if not (yet) known.
  _aspirateTarget(transferId) {
    const target = this._targetByAspirateId.get(transferId);
    if (!target) return null;
    return { ...target, barcode: this.labware[target.labware]?.barcode || null };
  }

  _render() {
    this.bodyEl.innerHTML = "";
    const labwareEntries = Object.entries(this.labware);
    if (labwareEntries.length === 0) {
      this.bodyEl.appendChild(this._emptyHint("No dispense targets yet."));
      return;
    }
    this.bodyEl.appendChild(this._renderFilters());
    const grid = document.createElement("div");
    grid.className = "sample-card-grid";
    labwareEntries.forEach(([labwareId, entry]) => {
      if (!this._passesFilter(labwareId, entry)) return;
      grid.appendChild(this._renderCard(labwareId, entry));
    });
    this.bodyEl.appendChild(grid);
  }

  // The channel liquid waste container is a fixed, always-present system
  // labware named "liquid_waste" -- its VENUS definition reports
  // labware_class "plate" (it does have a rows x cols well grid), but
  // conceptually it isn't a plate a method dispenses samples into, so it gets
  // its own category/filter instead of bucketing into "Plates".
  _category(labwareId, entry) {
    if (labwareId === "liquid_waste") return "waste";
    return entry.labware_class === "plate" ? "plate" : "tube_rack";
  }

  _passesFilter(labwareId, entry) {
    if (this.activeFilter === "errors") return Object.values(entry.wells).some((w) => w.has_error);
    if (this.activeFilter === "all") return true;
    return this._category(labwareId, entry) === this.activeFilter;
  }

  _renderFilters() {
    const row = document.createElement("div");
    row.className = "sample-tracking-filters";
    [["all", "All"], ["plate", "Plates"], ["tube_rack", "Tube Racks"], ["waste", "Waste"], ["errors", "Errors only"]].forEach(([value, label]) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "filter-chip";
      chip.classList.toggle("active", this.activeFilter === value);
      chip.textContent = label;
      chip.addEventListener("click", () => {
        this.activeFilter = value;
        this._render();
      });
      row.appendChild(chip);
    });
    return row;
  }

  // Segmented switch for how wells are painted; shown in every card's header.
  _renderModeToggle() {
    const group = document.createElement("div");
    group.className = "sample-mode-toggle";
    group.setAttribute("role", "tablist");
    group.setAttribute("aria-label", "Plate visualization mode");
    [["channel", "Channels Map"], ["volume", "Volume Heatmap"], ["source", "Sources Map"]].forEach(([value, label]) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("role", "tab");
      btn.className = "sample-mode-btn";
      btn.classList.toggle("active", this.colorMode === value);
      btn.setAttribute("aria-selected", String(this.colorMode === value));
      btn.textContent = label;
      btn.addEventListener("click", () => {
        this.colorMode = value;
        this._render();
      });
      group.appendChild(btn);
    });
    return group;
  }

  _renderCard(labwareId, entry) {
    // .sample-card-body (header + wells) over .sample-card-footer (actions), the
    // card-body/card-footer split the rest of the design system uses.
    const card = document.createElement("div");
    card.className = "sample-card";
    const body = document.createElement("div");
    body.className = "sample-card-body";
    card.appendChild(body);

    const header = document.createElement("div");
    header.className = "sample-card-header";
    const title = document.createElement("span");
    title.className = "sample-card-title";
    title.textContent = labwareId;
    title.title = labwareId;
    header.appendChild(title);
    const category = this._category(labwareId, entry);
    const classLabel = document.createElement("span");
    classLabel.className = "sample-card-class";
    classLabel.textContent = category === "waste" ? "waste" : entry.labware_class;
    header.appendChild(classLabel);
    if (entry.barcode) {
      const barcodeLabel = document.createElement("span");
      barcodeLabel.className = "sample-card-barcode";
      barcodeLabel.textContent = entry.barcode;
      barcodeLabel.title = "Scanned barcode";
      header.appendChild(barcodeLabel);
    }
    if (Object.values(entry.wells).some((w) => w.has_error)) {
      const badge = document.createElement("span");
      badge.className = "consumable-badge sample-card-error-badge";
      badge.textContent = "Error";
      header.appendChild(badge);
    }
    header.appendChild(this._renderModeToggle());
    body.appendChild(header);

    // Waste still renders as a well grid (it has a real rows x cols layout,
    // just like a plate) -- only the filter category treats it separately.
    body.appendChild(
      category === "tube_rack" ? this._renderTubeList(labwareId, entry) : this._renderPlateGrid(labwareId, entry),
    );

    if (this.reportModal) {
      const footer = document.createElement("div");
      footer.className = "sample-card-footer";
      const reportBtn = document.createElement("button");
      reportBtn.type = "button";
      reportBtn.className = "btn btn-secondary btn-small";
      reportBtn.textContent = "Report";
      reportBtn.title = "Detailed transfer report for this labware";
      reportBtn.addEventListener("click", () =>
        this.reportModal.show({
          labwareId, entry, tadmByTransferId: this._tadmByTransferId,
          aspirateTarget: (transferId) => this._aspirateTarget(transferId),
        }),
      );
      footer.appendChild(reportBtn);
      card.appendChild(footer);
    }

    return card;
  }

  // Color of a touched well in the active mode. `volumeRange` ({min, max}) is
  // the card's range of current volumes, used only by the volume heat map.
  _wellColor(well, volumeRange = null) {
    if (this.colorMode === "channel") {
      const dispenses = well.steps.filter((s) => s.operation === "dispense");
      const last = (dispenses.length ? dispenses : well.steps).slice(-1)[0];
      if (!last) return null;
      return _sampleChannelColor(last.channel);
    }
    if (this.colorMode === "volume" && volumeRange) {
      const span = volumeRange.max - volumeRange.min;
      return _sampleVolumeColor(span > 0 ? (well.current_volume_ul - volumeRange.min) / span : 1);
    }
    if (this.colorMode === "source") {
      const composition = this._wellComposition(well);
      if (composition.length > 1) return this._pieGradient(composition);
    }
    if (well.dominant_source_key === null || well.dominant_source_key === undefined) return null;
    const colorIndex = this.sourceColors[well.dominant_source_key];
    if (colorIndex === undefined) return null;
    const colors = _sampleSourceColors();
    return colors[colorIndex % colors.length];
  }

  _volumeRange(entry) {
    const volumes = Object.values(entry.wells).map((w) => w.current_volume_ul);
    return volumes.length ? { min: Math.min(...volumes), max: Math.max(...volumes) } : null;
  }

  // Legend for the active mode. Shapes carry the meaning: circles are channels, rounded
  // squares are source liquids, a gradient bar is volume -- so a source color is never
  // mistaken for a channel color.
  _renderLegend(entry) {
    const legend = document.createElement("div");
    legend.className = "sample-legend";
    const item = (color, text, shape = "circle") => {
      const el = document.createElement("span");
      el.className = "sample-legend-item";
      const dot = document.createElement("span");
      dot.className = "sample-legend-dot" + (shape === "square" ? " square" : "");
      dot.style.background = color;
      el.appendChild(dot);
      el.appendChild(document.createTextNode(text));
      legend.appendChild(el);
    };
    let hint = "";
    const lastStep = (w) => {
      const dispenses = w.steps.filter((s) => s.operation === "dispense");
      return (dispenses.length ? dispenses : w.steps).slice(-1)[0];
    };
    if (this.colorMode === "channel") {
      const channels = new Set();
      let mph = false;
      Object.values(entry.wells).forEach((w) => {
        const last = lastStep(w);
        if (!last) return;
        if (last.channel === "MPH") mph = true;
        else if (_sampleChannelNumber(last.channel) !== null) channels.add(_sampleChannelNumber(last.channel));
      });
      [...channels].sort((a, b) => a - b).forEach((n) => item(_sampleChannelColor(n), `Ch ${n}`));
      if (mph) item(SAMPLE_MPH_COLOR, "MPH");
      if (!channels.size && !mph) return null;
      hint = "Circles = Pipette Channels";
    } else if (this.colorMode === "volume") {
      const range = this._volumeRange(entry);
      if (!range) return null;
      item(_sampleVolumeColor(0), `Low ${Math.round(range.min)} µL`);
      const bar = document.createElement("span");
      bar.className = "sample-legend-gradient";
      bar.style.background = `linear-gradient(to right, ${_sampleVolumeColor(0)}, ${_sampleVolumeColor(1)})`;
      legend.appendChild(bar);
      item(_sampleVolumeColor(1), `High ${Math.round(range.max)} µL`);
      hint = "Heatmap = Total Well Volume";
    } else {
      const colors = _sampleSourceColors();
      const seen = new Map();
      Object.values(entry.wells).forEach((w) => w.steps.forEach((st) => {
        if (st.operation === "dispense" && st.source_labware && !seen.has(st.source_labware)) seen.set(st.source_labware, st.source_labware);
      }));
      seen.forEach((label, key) => {
        const idx = this.sourceColors[key];
        if (idx !== undefined) item(colors[idx % colors.length], label, "square");
      });
      if (!seen.size) return null;
      hint = "Rounded Squares = Source Reagents";
    }
    const hintEl = document.createElement("span");
    hintEl.className = "sample-legend-hint";
    hintEl.textContent = hint;
    legend.appendChild(hintEl);
    return legend;
  }

  // Dispensed volume per source labware in a well, in first-seen order:
  // [{source, volume, ratio, color}] (empty when nothing with a known source went in).
  _wellComposition(well) {
    const colors = _sampleSourceColors();
    const bySource = new Map();
    well.steps.forEach((st) => {
      if (st.operation !== "dispense" || !st.source_labware) return;
      bySource.set(st.source_labware, (bySource.get(st.source_labware) || 0) + (Number(st.volume) || 0));
    });
    const total = [...bySource.values()].reduce((a, b) => a + b, 0);
    return [...bySource.entries()].map(([source, volume]) => {
      const idx = this.sourceColors[source];
      return {
        source, volume,
        ratio: total > 0 ? volume / total : 1 / bySource.size,
        color: idx === undefined ? "transparent" : colors[idx % colors.length],
      };
    });
  }

  // conic-gradient() splitting a well into one slice per source, from 12 o'clock.
  _pieGradient(composition) {
    let from = 0;
    const stops = composition.map((c, i) => {
      const to = i === composition.length - 1 ? 100 : from + c.ratio * 100;
      const stop = `${c.color} ${from.toFixed(2)}% ${to.toFixed(2)}%`;
      from = to;
      return stop;
    });
    return `conic-gradient(${stops.join(", ")})`;
  }

  _wellHasMultipleSources(well) {
    const sourceKeys = new Set(
      well.steps.filter((s) => s.source_labware).map((s) => s.source_labware),
    );
    return sourceKeys.size > 1;
  }

  // Distinct scanned source barcodes across every dispense into this well
  // (see script_runner.py's source_barcode docs) -- a well can carry more
  // than one if it received transfers from several scanned tubes/plates.
  _wellBarcodes(well) {
    return [...new Set(well.steps.map((s) => s.source_barcode).filter(Boolean))];
  }

  _renderPlateGrid(labwareId, entry) {
    // Outer plain-flow wrapper, not itself a grid: the breakdown panel (below)
    // gets appended here as a normal block sibling of the well grid rather
    // than as a `grid-column: 1 / -1` cell inside it. If it were a grid cell,
    // its width would be capped by the well grid's own fixed-width columns
    // (see below) -- fine for the wells themselves, but it squeezed the
    // breakdown's time/source/volume row into that same narrow width. As a
    // plain sibling it can report its own natural (wider) preferred width,
    // which is what lets .sample-card (width: max-content) expand to fit it.
    const container = document.createElement("div");
    container.className = "sample-plate-grid-container";

    const legend = this._renderLegend(entry);
    if (legend) container.appendChild(legend);
    const volumeRange = this.colorMode === "volume" ? this._volumeRange(entry) : null;

    const wrap = document.createElement("div");
    wrap.className = "sample-plate-grid";
    container.appendChild(wrap);
    // Fixed (capped) well size rather than 1fr: with 1fr, a low-column-count
    // labware (e.g. a single-well liquid_waste) puts all the card's spare
    // width into that one column, and since wells are circles pinned to
    // aspect-ratio 1/1, the row height balloons with it. A capped px size
    // keeps every card's row height determined by row count alone, so a
    // liquid_waste card (8 rows) lines up with a 96-well plate card (also 8
    // rows) instead of dwarfing it.
    wrap.style.gridTemplateColumns = `24px repeat(${entry.cols}, minmax(0, 26px))`;

    // Corner cell + column-number header row.
    wrap.appendChild(document.createElement("div"));
    for (let col = 1; col <= entry.cols; col++) {
      const colLabel = document.createElement("div");
      colLabel.className = "sample-well-label";
      colLabel.textContent = String(col);
      wrap.appendChild(colLabel);
    }

    let breakdownEl = null;
    for (let rowIndex = 0; rowIndex < entry.rows; rowIndex++) {
      const rowLabel = document.createElement("div");
      rowLabel.className = "sample-well-label";
      rowLabel.textContent = entry.numeric_addressing ? "" : _sampleIndexToAlphaLabel(rowIndex);
      wrap.appendChild(rowLabel);

      for (let col = 1; col <= entry.cols; col++) {
        const wellId = _sampleEmitWell(rowIndex, col, entry.rows, entry.cols, entry.numeric_addressing, entry.pattern);
        const well = entry.wells[wellId];
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "sample-well";
        btn.dataset.well = wellId;
        if (well) {
          btn.classList.add("sample-well-active");
          const paint = this._wellColor(well, volumeRange) || "";
          if (paint.startsWith("conic-gradient")) btn.style.backgroundImage = paint;
          else btn.style.backgroundColor = paint;
          if (well.has_error) btn.classList.add("sample-well-error");
          // The Sources Map shows a mix as a pie, so the corner dot is for the other modes.
          if (this.colorMode !== "source" && this._wellHasMultipleSources(well)) btn.classList.add("sample-well-multi-source");
          btn.title = `${labwareId}@${wellId} — ${Math.round(well.current_volume_ul)} µL`;
          const barcodes = this._wellBarcodes(well);
          if (barcodes.length) btn.title += ` — Barcode: ${barcodes.join(", ")}`;
        } else {
          btn.title = `${labwareId}@${wellId}`;
        }
        const isSelected = !!this.selectedWell && this.selectedWell.labware === labwareId && this.selectedWell.well === wellId;
        btn.classList.toggle("sample-well-selected", isSelected);
        btn.addEventListener("click", () => this._toggleWell(labwareId, wellId, well));
        wrap.appendChild(btn);

        if (isSelected && well) breakdownEl = this._renderBreakdown(labwareId, wellId, well);
      }
    }

    if (breakdownEl) container.appendChild(breakdownEl);
    return container;
  }

  _renderTubeList(labwareId, entry) {
    const list = document.createElement("div");
    list.className = "sample-tube-list";
    const wellIds = Object.keys(entry.wells);
    if (wellIds.length === 0) {
      list.appendChild(this._emptyHint("No wells touched yet."));
      return list;
    }
    const legend = this._renderLegend(entry);
    if (legend) list.appendChild(legend);
    const volumeRange = this.colorMode === "volume" ? this._volumeRange(entry) : null;
    wellIds.forEach((wellId) => {
      const well = entry.wells[wellId];
      const row = document.createElement("div");
      row.className = "sample-tube-row";
      if (well.has_error) row.classList.add("sample-well-error");
      row.addEventListener("click", () => this._toggleWell(labwareId, wellId, well));

      const colorDot = document.createElement("span");
      colorDot.className = "sample-source-swatch" + (this.colorMode === "channel" ? "" : " square");
      colorDot.style.background = this._wellColor(well, volumeRange) || "transparent";
      row.appendChild(colorDot);

      const label = document.createElement("span");
      label.className = "sample-tube-well";
      label.textContent = wellId;
      row.appendChild(label);

      const volume = document.createElement("span");
      volume.className = "sample-tube-volume";
      volume.textContent = `${Math.round(well.current_volume_ul)} µL`;
      row.appendChild(volume);

      list.appendChild(row);

      const isSelected = !!this.selectedWell && this.selectedWell.labware === labwareId && this.selectedWell.well === wellId;
      if (isSelected) list.appendChild(this._renderBreakdown(labwareId, wellId, well));
    });
    return list;
  }

  _toggleWell(labwareId, wellId, well) {
    if (!well) return;
    const isSame = !!this.selectedWell && this.selectedWell.labware === labwareId && this.selectedWell.well === wellId;
    this.selectedWell = isSame ? null : { labware: labwareId, well: wellId };
    this._render();
  }

  // Every dispense one channel made out of one aspirate, in order: one entry per
  // dispense command ([{labware, well, event}]). *anchor* is the clicked row,
  // preferred where a command (a head, dispense on the fly) filled several wells.
  _dispenseRounds(anchor, anchorPlace) {
    const isDispense = anchor.operation === "dispense";
    const stepId = isDispense ? anchor.source_step_id : anchor.step_id;
    const transferId = isDispense ? anchor.source_transfer_id : anchor.transfer_id;
    const known = (v) => v !== null && v !== undefined;
    if (!known(stepId) && !known(transferId)) return isDispense ? [{ ...anchorPlace, event: anchor }] : [];
    const rounds = new Map();
    Object.entries(this.labware).forEach(([labware, entry]) => {
      Object.entries(entry.wells).forEach(([well, data]) => {
        data.steps.forEach((e) => {
          if (e.operation !== "dispense" || String(e.channel) !== String(anchor.channel)) return;
          // A transfer id names one channel's aspirate; heads have only the step id.
          const same = known(transferId) ? e.source_transfer_id === transferId : e.source_step_id === stepId;
          if (!same) return;
          const key = e.step_id ?? `${e.transfer_id}@${labware}@${well}`;
          if (!rounds.has(key) || e === anchor) rounds.set(key, { labware, well, event: e });
        });
      });
    });
    // A head's later rounds: show the clicked well wherever a round filled it too.
    if (isDispense) {
      const rows = this.labware[anchorPlace.labware]?.wells[anchorPlace.well]?.steps || [];
      rows.forEach((e) => {
        if (rounds.has(e.step_id) && String(e.channel) === String(anchor.channel)) rounds.set(e.step_id, { ...anchorPlace, event: e });
      });
    }
    const order = (r) => [Date.parse(r.event.timestamp) || 0, Number(String(r.event.step_id || "").slice(1)) || r.event.transfer_id || 0];
    return [...rounds.values()].sort((x, y) => order(x)[0] - order(y)[0] || order(x)[1] - order(y)[1]);
  }

  // What TransferDetailModal shows for one breakdown row: the aspirate and one
  // dispense of that transfer, whichever of the two the row itself is. *round*
  // picks among several dispenses from the same aspirate (default: the row's own,
  // else the first).
  _transferDetails(labwareId, wellId, anchor, round = null) {
    const isDispense = anchor.operation === "dispense";
    const rounds = this._dispenseRounds(anchor, { labware: labwareId, well: wellId });
    const own = rounds.findIndex((r) => r.event === anchor);
    const active = round ?? Math.max(own, 0);
    const dispense = rounds[active] || null;
    // The dispense row being shown (it follows the chosen round).
    const event = isDispense ? dispense?.event || anchor : anchor;
    let aspirate = null; // {labware, well, event}
    if (!isDispense) {
      aspirate = { labware: labwareId, well: wellId, event: anchor };
    } else if (event.source_labware) {
      aspirate = { labware: event.source_labware, well: event.source_well, event: null };
      // The source well's own row, when its labware has a card.
      const rows = Object.values(this.labware[event.source_labware]?.wells || {}).flatMap((w) => w.steps);
      aspirate.event = rows.find((e) => e.operation === "aspirate" && e.transfer_id === event.source_transfer_id) || null;
      if (aspirate.event) aspirate.well = aspirate.event.well;
    }

    const asStep = this._stepsById.get(isDispense ? event.source_step_id : event.step_id);
    const dispStep = this._stepsById.get(dispense?.event.step_id);
    const channel = event.channel;
    const sourceColors = _sampleSourceColors();
    const colorIndex = this.sourceColors[aspirate?.labware];
    const color = colorIndex !== undefined ? sourceColors[colorIndex % sourceColors.length] : null;
    // This transfer's errors, recorded on its rows with the side they happened in.
    // A dispense row also carries its aspirate's errors; an aspirate row has its own.
    const errors = isDispense
      ? event.errors || []
      : (event.errors || []).concat((dispense?.event.errors || []).filter((e) => e.during === "dispense"));
    const errorsFor = (name) => errors.filter((e) => (e.during || (isDispense ? "dispense" : "aspirate")) === name);

    const side = (name, place, step) => {
      if (!place && !step) return null;
      const all = step?.positions || [];
      // The position this transfer used: its channel's, or (heads) the same well.
      let selected = null;
      if (name === "dispense") {
        // Labware ids compare without case (VENUS lower-cases them).
        const same = (a, b) => String(a).toLowerCase() === String(b).toLowerCase();
        selected = all.find((p) => same(p.well, place?.well) && same(p.labware, place?.labware)) || null;
      } else if (channel === "MPH") {
        selected = all.find((p) => p.well === (dispense?.well ?? place?.well)) || null;
      } else {
        const first = String(channel).split(",")[0]; // dispense on the fly lists every channel
        selected = all.find((p) => String(p.channel) === first) || null;
      }
      const position = selected || all[0] || null;
      const labware = selected?.labware || position?.labware || place?.labware || null;
      const well = selected?.well || place?.well || position?.well || null;
      const own = place?.event;
      const card = this.labware[labware];
      const failed = step ? (step.success ? null : step.error) : own && !own.success ? own.error : null;
      return {
        step,
        labware,
        well,
        selected,
        positions: all.filter((p) => p.labware === labware).length
          ? all.filter((p) => p.labware === labware)
          : well && well !== "all" && well !== "*" ? [{ well }] : [],
        layout: step?.labware?.[labware] || card || null,
        barcode: selected?.barcode || (name === "aspirate" ? dispense?.event.source_barcode : null) || null,
        volume: position?.volume ?? own?.volume ?? null,
        volume_requested: position?.volume_requested ?? position?.volume ?? own?.volume ?? null,
        level_mm: position?.liquid_level_mm ?? (name === "aspirate" ? (own || event).liquid_level_mm : null),
        level_volume_ul: position?.liquid_volume_ul ?? (name === "aspirate" ? (own || event).liquid_volume_ul : null),
        liquid_class: position?.liquid_class || event.liquid_class || null,
        settings: position?.settings || null,
        color,
        errors: errorsFor(name),
        failure: failed || null,
        tadm: this._tadmByTransferId.get(name === "aspirate"
          ? (isDispense ? event.source_transfer_id : event.transfer_id)
          : dispense?.event.transfer_id) || null,
      };
    };

    const sides = {
      aspirate: side("aspirate", aspirate, asStep),
      dispense: side("dispense", dispense, dispStep),
    };
    const place = (s) => (s?.labware ? `${s.labware}@${s.well}` : null);
    return {
      title: `Transfer: ${place(sides.aspirate) || "unknown source"} → ${place(sides.dispense) || "no dispense recorded"}`,
      channel,
      volume: dispense?.event.volume ?? event.volume,
      sides,
      rounds: rounds.map((r) => ({
        labware: r.labware,
        well: r.well,
        volume: r.event.volume,
        hasError: !r.event.success || (r.event.errors || []).some((e) => e.during === "dispense"),
      })),
      activeRound: active,
      selectRound: (index) => this._transferDetails(labwareId, wellId, anchor, index),
    };
  }

  _renderBreakdown(labwareId, wellId, well) {
    const panel = document.createElement("div");
    panel.className = "sample-well-breakdown";

    const header = document.createElement("div");
    header.className = "sample-well-breakdown-header";
    header.textContent = `${labwareId}@${wellId} — Current volume: ${Math.round(well.current_volume_ul)} µL`;
    const composition = this._wellComposition(well);
    const mixed = composition.length > 1;
    if (mixed) {
      const badge = document.createElement("span");
      badge.className = "sample-mix-badge";
      badge.textContent = `${composition.length} sources mixed`;
      header.appendChild(badge);
    }
    panel.appendChild(header);
    if (mixed) {
      // Composition strip: one segment per source, sized by its dispensed volume.
      const bar = document.createElement("div");
      bar.className = "sample-composition-bar";
      composition.forEach((c) => {
        const seg = document.createElement("div");
        seg.style.width = `${(c.ratio * 100).toFixed(1)}%`;
        seg.style.background = c.color;
        seg.title = `${c.source}: ${Math.round(c.volume)} µL`;
        bar.appendChild(seg);
      });
      panel.appendChild(bar);
    }

    // Header and transfer rows sit in one bordered box.
    const table = document.createElement("div");
    table.className = "sample-breakdown-table";
    const head = document.createElement("div");
    head.className = "sample-breakdown-step sample-breakdown-head";
    [["sample-breakdown-time", "Timestamp"], ["sample-breakdown-source", "Source liquid"], ["sample-breakdown-fixed sample-breakdown-barcode-col", "Barcode"],
     ["sample-breakdown-fixed sample-breakdown-channel", "Channel"], ["sample-breakdown-fixed sample-breakdown-volume", "Dispensed vol"]].forEach(([cls, text]) => {
      const cell = document.createElement("span");
      cell.className = cls;
      cell.textContent = text;
      head.appendChild(cell);
    });
    table.appendChild(head);

    const colors = _sampleSourceColors();
    well.steps.forEach((step) => {
      const row = document.createElement("div");
      row.className = "sample-breakdown-step";

      const time = document.createElement("span");
      time.className = "sample-breakdown-time";
      time.textContent = this._formatTime(step.timestamp);
      row.appendChild(time);

      // Time | source (the only part that wraps) | channel | volume | badge:
      // a long source or barcode wraps inside its own column instead of
      // pushing the channel/volume/badge onto another line.
      const source = document.createElement("span");
      source.className = "sample-breakdown-source";
      row.appendChild(source);

      if (step.operation === "dispense" && step.source_labware) {
        const swatch = document.createElement("span");
        swatch.className = "sample-source-swatch square";
        const colorIndex = this.sourceColors[step.source_labware];
        const sourceColor = colorIndex !== undefined ? colors[colorIndex % colors.length] : null;
        swatch.style.background = sourceColor || "transparent";
        const pill = document.createElement("span");
        pill.className = "sample-pill sample-pill-source";
        if (sourceColor) pill.style.setProperty("--pill-color", sourceColor);
        pill.appendChild(swatch);
        const sourceLabel = document.createElement("span");
        sourceLabel.textContent = `${step.source_labware}@${step.source_well}`;
        pill.title = sourceLabel.textContent;
        pill.appendChild(sourceLabel);
        source.appendChild(pill);
      } else if (step.operation === "aspirate") {
        const removal = document.createElement("span");
        removal.className = "sample-step-removal";
        const target = this._aspirateTarget(step.transfer_id);
        removal.textContent = target ? `Aspirated out → ${target.labware}@${target.well}` : "Aspirated out";
        source.appendChild(removal);
      } else {
        const unknown = document.createElement("span");
        unknown.textContent = "Unknown source";
        source.appendChild(unknown);
      }

      const barcodeCell = document.createElement("span");
      barcodeCell.className = "sample-breakdown-fixed sample-breakdown-barcode-col";
      if (step.operation === "dispense" && step.source_barcode) {
        const barcodeLabel = document.createElement("span");
        barcodeLabel.className = "sample-breakdown-barcode";
        barcodeLabel.textContent = step.source_barcode;
        barcodeLabel.title = step.source_barcode_type ? `Source barcode (${step.source_barcode_type})` : "Barcode of the source";
        barcodeCell.appendChild(barcodeLabel);
      } else {
        barcodeCell.textContent = "—";
      }
      row.appendChild(barcodeCell);

      const channel = document.createElement("span");
      channel.className = "sample-breakdown-fixed sample-breakdown-channel";
      const channelColor = _sampleChannelColor(step.channel);
      const channelPill = document.createElement("span");
      channelPill.className = "sample-pill sample-pill-channel";
      if (channelColor) {
        channelPill.style.setProperty("--pill-color", channelColor);
        const dot = document.createElement("span");
        dot.className = "sample-source-swatch";
        dot.style.background = channelColor;
        channelPill.appendChild(dot);
      }
      channelPill.appendChild(document.createTextNode(step.channel === "MPH" ? "MPH" : `CH ${step.channel}`));
      channel.appendChild(channelPill);
      row.appendChild(channel);

      const volume = document.createElement("span");
      volume.className = "sample-breakdown-fixed sample-breakdown-volume";
      const sign = step.operation === "dispense" ? "+" : "-";
      volume.textContent = `${sign}${Math.round(step.volume)} µL`;
      row.appendChild(volume);

      const stepErrors = step.errors || [];
      if (!step.success) {
        const errBadge = document.createElement("span");
        errBadge.className = "sample-step-error";
        errBadge.textContent = "Failed";
        errBadge.title = step.error || "The command failed";
        row.appendChild(errBadge);
      } else if (stepErrors.length > 0) {
        const errBadge = document.createElement("span");
        errBadge.className = "sample-step-error";
        errBadge.textContent = "Recovered";
        errBadge.title = "This transfer hit an instrument error and completed after recovery";
        row.appendChild(errBadge);
      }

      // Every row opens the transfer popup (what a run didn't record, it says).
      if (this.transferModal) {
        row.classList.add("sample-breakdown-step-clickable");
        row.title = "View the details of this transfer";
        row.tabIndex = 0;
        const open = () => this.transferModal.show(this._transferDetails(labwareId, wellId, step));
        row.addEventListener("click", open);
        row.addEventListener("keydown", (event) => {
          if (event.key !== "Enter" && event.key !== " ") return;
          event.preventDefault();
          open();
        });
      }

      table.appendChild(row);

      // One line per instrument error the transfer hit: what it was and the
      // recovery submitted (the labware report shows the same details).
      stepErrors.forEach((e) => {
        const line = document.createElement("div");
        line.className = "sample-breakdown-error";
        const recovery = e.recovery
          ? ` → ${e.kind === "action" ? "Action" : "Recovery"}: ${e.recovery}${e.decided_by ? ` (${e.decided_by})` : ""}`
          : "";
        const during = e.during ? e.during.charAt(0).toUpperCase() + e.during.slice(1) : null;
        line.textContent = [during, e.code, e.message || e.title || "Instrument error"].filter(Boolean).join(" · ") + recovery;
        table.appendChild(line);
      });
      if (!step.success) {
        // The failure message can be a whole exception text: its own line, not the badge.
        const line = document.createElement("div");
        line.className = "sample-breakdown-error";
        line.textContent = `Command failed · ${step.error || "no error message reported"}`;
        table.appendChild(line);
      }
    });

    panel.appendChild(table);
    return panel;
  }

  _formatTime(isoString) {
    if (!isoString) return "—";
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return "—";
    return `${date.toLocaleTimeString(undefined, { hour12: false })}.${String(date.getMilliseconds()).padStart(3, "0")}`;
  }

  _emptyHint(text) {
    const el = document.createElement("div");
    el.className = "consumables-empty";
    el.textContent = text;
    return el;
  }
}
