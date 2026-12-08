"use strict";

let sequenceGrid, activeTiles = [], sequenceRows = new Map();
let rangeStart = 1, rangeEnd = null, skipped = new Set(), focusedTile = null;
let gridSlots = new Map(), activeGridIndices = null;

function restoreSequence(draft) {
  rangeStart = Number.isSafeInteger(draft?.rangeStart) ? draft.rangeStart : 1;
  rangeEnd = Number.isSafeInteger(draft?.rangeEnd) ? draft.rangeEnd : null;
  skipped = new Set(Array.isArray(draft?.skipped) ? draft.skipped : []);
  gridSlots = new Map(draft?.gridSlots || []);
  focusedTile = null;
}

function rebuildSequence() {
  const total = ordered.length;
  rangeStart = Math.min(Math.max(1, rangeStart), Math.max(1, total));
  if (rangeEnd !== null) rangeEnd = Math.min(total, Math.max(rangeStart, rangeEnd)) || null;
  const end = rangeEnd ?? total;
  const known = new Set(ordered);
  skipped = new Set([...skipped].filter(id => known.has(id)));
  activeTiles = ordered.slice(rangeStart - 1, end).filter(id => !skipped.has(id));
  for (const id of gridSlots.keys()) if (!known.has(id)) gridSlots.delete(id);
  if (gridSlots.size && activeTiles.some(id => !gridSlots.has(id))) gridSlots.clear();
  activeGridIndices = gridSlots.size ? activeTiles.map(id => gridSlots.get(id)) : null;
  // Assign the spectrum in source order so a tile keeps its colour when moved.
  const colors = new Map([...activeTiles].sort(naturalOrder).map((id, i) =>
    [id, "hsl(" + (5 + 285 * i / Math.max(1, activeTiles.length - 1)) + " 80% 67%)"]));
  sequenceRows = new Map(ordered.map((id, index) => [id, {
    id, position: index + 1, title: app.slides.get(id).title, color: colors.get(id),
    inRange: index + 1 >= rangeStart && index + 1 <= end,
  }]));
  if (!known.has(focusedTile)) focusedTile = null;
  sequenceGrid.setGridOption("rowData", [...sequenceRows.values()]);
  sequenceGrid.refreshCells({columns: ["include", "title"], force: true});
  for (const [field, value] of [["rangeStart", rangeStart], ["rangeEnd", end]]) {
    $(field).value = total ? value : "";
    $(field).max = total;
    $(field).disabled = !total;
  }
  $("allTiles").disabled = activeTiles.length === total;
  $("sequenceCount").textContent = format(activeTiles.length) + " of " + format(total);
  updateSequenceTools();
}

function sequenceChanged() {
  rebuildSequence();
  refreshSettings();
  rememberDraft();
}

function updateSequenceTools() {
  const row = sequenceRows.get(focusedTile);
  $("startHere").disabled = !row;
  $("endHere").disabled = !row;
  $("tileUp").disabled = !row || row.position === 1;
  $("tileDown").disabled = !row || row.position === ordered.length;
}

function focusSequenceTile(id, reveal = false) {
  focusedTile = id;
  const row = sequenceGrid.getRowNode(id);
  if (row && !row.isSelected()) row.setSelected(true);
  if (row && reveal) sequenceGrid.ensureNodeVisible(row);
  if (!reveal) revealDiagramTile(id);
  updateSequenceTools();
  scheduleDiagramDraw();
}

function setSequenceOrder(ids) {
  if (gridSlots.size) {
    // Move tile identities among the existing acquisition slots, including any skipped rows.
    const slots = ordered.filter(id => gridSlots.has(id)).map(id => gridSlots.get(id));
    ids.filter(id => gridSlots.has(id)).forEach((id, i) => gridSlots.set(id, slots[i]));
  }
  ordered = ids;
  sequenceChanged();
}

function moveSequenceTile(id, to) {
  const from = ordered.indexOf(id);
  if (from < 0 || to < 0 || to >= ordered.length || from === to) return;
  const ids = ordered.slice();
  ids.splice(from, 1);
  ids.splice(to, 0, id);
  setSequenceOrder(ids);
  focusSequenceTile(id, true);
}

function setSequenceBoundary(start, position) {
  if (start) {
    rangeStart = position;
    if (rangeEnd !== null && rangeEnd < position) rangeEnd = position;
  } else {
    rangeEnd = position === ordered.length ? null : position;
    rangeStart = Math.min(rangeStart, position);
  }
  sequenceChanged();
}

function initSequenceGrid(theme) {
  sequenceGrid = agGrid.createGrid($("sequence"), {
    theme, rowData: [], getRowId: p => p.data.id, rowHeight: 37, headerHeight: 28,
    animateRows: false, rowDragManaged: true, suppressMoveWhenRowDragging: true,
    rowSelection: {mode: "singleRow", checkboxes: false, enableClickSelection: true},
    defaultColDef: {sortable: false, suppressMovable: true, resizable: false},
    rowClassRules: {"tile-excluded": p => !p.data?.color},
    onRowClicked: e => focusSequenceTile(e.data.id),
    onCellFocused: e => {
      const row = e.api.getDisplayedRowAtIndex(e.rowIndex);
      if (row) focusSequenceTile(row.id);
    },
    onRowDragEnd: e => {
      const ids = [];
      e.api.forEachNodeAfterFilterAndSort(row => ids.push(row.id));
      setSequenceOrder(ids);
      focusSequenceTile(e.node.id, true);
    },
    columnDefs: [
      {colId: "grip", headerName: "", width: 28, rowDrag: true, cellClass: "grip-cell"},
      {colId: "include", headerName: "Use", width: 43, cellRenderer: p => {
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = Boolean(p.data.color);
        box.disabled = !p.data.inRange;
        box.setAttribute("aria-label", "Include tile " + p.data.position);
        box.onchange = () => {
          if (box.checked) skipped.delete(p.data.id);
          else skipped.add(p.data.id);
          sequenceChanged();
        };
        return box;
      }},
      {field: "position", headerName: "#", width: 60, cellClass: "position-cell"},
      {field: "title", headerName: "Tile", flex: 1, minWidth: 98, tooltipValueGetter: p => app.locations[p.data.id],
        cellRenderer: p => {
          const label = node("span", undefined, "sequence-title");
          const swatch = node("i");
          swatch.style.backgroundColor = p.data.color || "transparent";
          label.append(swatch, node("span", p.value));
          return label;
        }},
    ],
    localeText: {noRowsToShow: "Import images to build a tile sequence."},
  });
  for (const [id, start] of [["rangeStart", true], ["rangeEnd", false]]) {
    const field = $(id);
    field.oninput = () => {
      const n = field.valueAsNumber;
      if (Number.isSafeInteger(n) && n >= 1 && n <= ordered.length &&
          (start ? n <= (rangeEnd ?? ordered.length) : n >= rangeStart)) setSequenceBoundary(start, n);
    };
    field.onchange = () => {
      const n = field.valueAsNumber;
      if (Number.isSafeInteger(n) && ordered.length)
        setSequenceBoundary(start, Math.max(1, Math.min(n, ordered.length)));
      else rebuildSequence();
    };
  }
  $("allTiles").onclick = () => {
    rangeStart = 1;
    rangeEnd = null;
    skipped.clear();
    if (activeGridIndices && ordered.length === $("rows").valueAsNumber * $("cols").valueAsNumber) gridSlots.clear();
    sequenceChanged();
  };
  $("startHere").onclick = () => setSequenceBoundary(true, sequenceRows.get(focusedTile).position);
  $("endHere").onclick = () => setSequenceBoundary(false, sequenceRows.get(focusedTile).position);
  $("tileUp").onclick = () => moveSequenceTile(focusedTile, ordered.indexOf(focusedTile) - 1);
  $("tileDown").onclick = () => moveSequenceTile(focusedTile, ordered.indexOf(focusedTile) + 1);
}
