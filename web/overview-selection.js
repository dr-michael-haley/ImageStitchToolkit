"use strict";

let overviewSelection = null, overviewDrag = null, overviewKeyIndex = -1;
const selectionBoxes = new Map();

function updateOverviewCount() {
  const count = overviewSelection.size;
  $("overviewCount").textContent = format(count) + " of " + format(previewView.tiles.length) + " selected";
  $("applyOverview").disabled = !count;
}

function pickOverviewTile(tile, include) {
  if (include) overviewSelection.add(tile.id);
  else overviewSelection.delete(tile.id);
  selectionBoxes.get(tile.id)?.classList.toggle("picked", include);
}

function endOverviewSelection() {
  if (!overviewSelection) return;
  overviewSelection = null;
  overviewDrag = null;
  overviewKeyIndex = -1;
  $("overviewSelectionTools").hidden = $("overviewPickLayer").hidden = $("overviewMarquee").hidden = true;
  $("selectOverview").setAttribute("aria-pressed", "false");
  $("overviewHint").textContent = "Drag to pan · Scroll to zoom";
  populateChannels();
  drawOutlines();
}

function beginOverviewSelection() {
  if (!previewView) return;
  overviewSelection = new Set();
  $("overviewSelectionTools").hidden = $("overviewPickLayer").hidden = false;
  $("selectOverview").setAttribute("aria-pressed", "true");
  $("viewChannel").disabled = true;
  $("overviewHint").textContent = "Click to toggle tiles or drag around their centres to add a group. Use ← / → and Space for keyboard selection.";
  drawOutlines();
  updateOverviewCount();
  $("overviewPickLayer").focus({preventScroll: true});
}

function applyOverviewSelection() {
  if (!overviewSelection?.size) return;
  if ($("placement").value === "grid" && !activeGridIndices && overviewSelection.size < activeTiles.length) {
    // Capture this preview's scan slots before removing tiles, including previous range/skip edits.
    gridSlots = new Map(activeTiles.map((id, slot) => [id, slot]));
  }
  for (const id of activeTiles) if (!overviewSelection.has(id)) skipped.add(id);
  endOverviewSelection();
  rebuildSequence();
  showStep("grid", true);
  focusSequenceTile(activeTiles[0], true);
  if (location.hash) history.replaceState(null, "", "#grid");
}

function bindOverviewSelection() {
  const layer = $("overviewPickLayer"), box = $("overviewMarquee");
  function screenPoint(event) {
    const rect = layer.getBoundingClientRect();
    return new OpenSeadragon.Point(event.clientX - rect.left, event.clientY - rect.top);
  }
  function imagePoint(point) {
    return viewer.viewport.pointFromPixel(point, true).times(previewView.tileWidth);
  }
  function cancel() {
    endOverviewSelection();
    $("selectOverview").focus();
  }
  $("selectOverview").onclick = () => overviewSelection ? cancel() : beginOverviewSelection();
  $("cancelOverview").onclick = cancel;
  $("applyOverview").onclick = applyOverviewSelection;
  layer.onpointerdown = event => {
    if (!overviewSelection || event.button !== 0 || overviewDrag) return;
    overviewDrag = {start: screenPoint(event), pointer: event.pointerId};
    layer.setPointerCapture(event.pointerId);
    layer.focus({preventScroll: true});
  };
  layer.onpointermove = event => {
    if (event.pointerId !== overviewDrag?.pointer) return;
    const {start} = overviewDrag, end = screenPoint(event);
    const dx = end.x - start.x, dy = end.y - start.y;
    box.hidden = Math.hypot(dx, dy) < 5;
    Object.assign(box.style, {left: Math.min(start.x, end.x) + "px", top: Math.min(start.y, end.y) + "px",
      width: Math.abs(dx) + "px", height: Math.abs(dy) + "px"});
  };
  layer.onpointerup = event => {
    if (event.pointerId !== overviewDrag?.pointer) return;
    const {start} = overviewDrag, end = screenPoint(event);
    overviewDrag = null;
    box.hidden = true;
    const a = imagePoint(start), b = imagePoint(end);
    const {tiles, tileWidth: w, tileHeight: h} = previewView;
    if (start.distanceTo(end) < 5) {
      // The last image is on top where source tiles overlap.
      const hit = tiles.findLast(t => b.x >= t.x && b.x < t.x + w && b.y >= t.y && b.y < t.y + h);
      if (hit) pickOverviewTile(hit, !overviewSelection.has(hit.id));
    } else {
      const left = Math.min(a.x, b.x), right = Math.max(a.x, b.x);
      const top = Math.min(a.y, b.y), bottom = Math.max(a.y, b.y);
      for (const tile of tiles) {
        const x = tile.x + w / 2, y = tile.y + h / 2;
        if (x >= left && x <= right && y >= top && y <= bottom) pickOverviewTile(tile, true);
      }
    }
    updateOverviewCount();
  };
  layer.onlostpointercapture = event => {
    if (event.pointerId === overviewDrag?.pointer) { overviewDrag = null; box.hidden = true; }
  };
  layer.addEventListener("wheel", event => {
    event.preventDefault();
    if (!overviewDrag && event.deltaY) {
      viewer.viewport.zoomBy(event.deltaY < 0 ? 1.2 : 1 / 1.2, viewer.viewport.pointFromPixel(screenPoint(event), true));
      viewer.viewport.applyConstraints();
    }
  }, {passive: false});
  layer.onkeydown = event => {
    if (!overviewSelection) return;
    const tiles = previewView.tiles;
    if (event.key === "Escape") cancel();
    else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      selectionBoxes.get(tiles[overviewKeyIndex]?.id)?.classList.remove("key-tile");
      overviewKeyIndex = Math.max(0, Math.min(tiles.length - 1, overviewKeyIndex + (event.key === "ArrowLeft" ? -1 : 1)));
      const tile = tiles[overviewKeyIndex], unit = previewView.tileWidth;
      selectionBoxes.get(tile.id)?.classList.add("key-tile");
      const center = new OpenSeadragon.Point(tile.x / unit + .5, (tile.y + previewView.tileHeight / 2) / unit);
      if (!viewer.viewport.getBounds(true).containsPoint(center)) viewer.viewport.panTo(center);
      $("overviewCount").textContent = "Tile " + sequenceRows.get(tile.id).position + " · " + format(overviewSelection.size) + " selected";
    } else if (event.key === " " && overviewKeyIndex >= 0) {
      const tile = tiles[overviewKeyIndex];
      pickOverviewTile(tile, !overviewSelection.has(tile.id));
      updateOverviewCount();
    } else return;
    event.preventDefault();
  };
}
