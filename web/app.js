"use strict";

const $ = (id) => document.getElementById(id);
const status = (message) => { $("status").textContent = message; };
const app = { slides: new Map(), library: new Set(), locations: {}, token: null };
const steps = ["slides", "grid", "preview", "output"];
const fields = ["placement", "rows", "cols", "scan", "corner", "overlapX", "overlapY", "method", "channel", "fusion", "pyramid"];
const colorNames = { "#ff0000": "red", "#00ff00": "green", "#0000ff": "blue",
  "#ff00ff": "magenta", "#00ffff": "cyan", "#ffff00": "yellow", "#ffffff": "white" };
const numbers = new Set(["rows", "cols", "overlapX", "overlapY", "channel"]);
const collator = new Intl.Collator("en", { numeric: true, sensitivity: "base" });
const format = (n) => n.toLocaleString();
let activeStep = "slides", libraryGrid, ordered = [], runState = { status: "idle" };
let viewer, previewKey = "", previewRevision = 0, previewView;
let runPending = false, pollTimer;

function imageURL(slide, channel = 0, size = 96, window = null, color = null) {
  const params = new URLSearchParams({ id: slide.id, c: channel, size, signature: slide.signature });
  if (window) params.set("window", window.join(","));
  if (color) params.set("color", color);
  return "/api/thumbnail?" + params;
}

function thumbnail(slide) {
  const wrap = node("div", undefined, "thumb"), image = new Image();
  image.alt = "";
  image.loading = "lazy";
  image.src = imageURL(slide);
  wrap.append(image);
  return wrap;
}

function renderSetup() {
  libraryRows = [...app.slides.values()].filter(s => app.library.has(s.id) !== outsideLibrary()).map(slide => {
    const file = fileDetails(app.locations[slide.id]);
    return { ...file, id: slide.id, slide, name: slide.title, channelCount: slide.channels.length,
      detail: format(slide.width) + " × " + format(slide.height) + " · " + slide.dtype,
      search: [slide.title, file.directory, ...slide.channels].join(" ") };
  });
  libraryGrid.setGridOption("rowData", libraryRows);
  updateLibraryFilter();
  setupButtons();
  showLibraryCount();
}

function setupButtons() {
  if (!libraryGrid) return;
  const count = selectedImages().length;
  $("librarySelection").textContent = count + " selected";
  $("curateLibrary").disabled = !count;
  $("curateLibrary").textContent = outsideLibrary() ? "Restore to library" : "Remove from library";
}

function naturalOrder(a, b) {
  const sa = app.slides.get(a), sb = app.slides.get(b);
  return collator.compare(app.locations[a], app.locations[b]) || sa.series - sb.series;
}

function applyImportDefaults() {
  if (activeTiles.length) {
    $("placement").value = activeTiles.every(id => app.slides.get(id).stageUm && app.slides.get(id).mpp?.every(v => v > 0)) ? "stage" : "grid";
    populateChannels();
    const names = app.slides.get(activeTiles[0]).channels;
    $("channel").value = String(Math.max(0, names.findIndex(c => /\b(dapi|hoechst)\b/i.test(c))));
    if (!app.slides.get(activeTiles[0]).rgb) $("viewChannel").value = $("channel").value;
  }
}

function syncTiles() {
  const firstImport = !ordered.length;
  const kept = ordered.filter(id => app.library.has(id));
  const known = new Set(kept);
  const additions = [...app.library].filter(id => !known.has(id));
  const wasSorted = ordered.every((v, i) => !i || naturalOrder(ordered[i-1], v) <= 0);
  ordered = kept.concat(additions.sort(naturalOrder));
  if (wasSorted) ordered.sort(naturalOrder);
  rebuildSequence();
  if (firstImport) applyImportDefaults();
  renderSetup();
  refreshSettings();
  rememberDraft();
}

function job() {
  const settings = Object.fromEntries(fields.map(id => [
    id, numbers.has(id) ? ($(id).value === "" ? null : Number($(id).value)) : $(id).value
  ]));
  return { schema: "image-stitch-toolkit/job/1", ...settings,
    ...(settings.placement === "grid" && activeGridIndices ? {gridIndices: activeGridIndices.slice()} : {}),
    invertX: $("invertX").checked,
    invertY: $("invertY").checked, tiles: activeTiles.map(id => ({
    path: app.locations[id], series: app.slides.get(id).series, signature: app.slides.get(id).signature
  })) };
}

function rememberDraft() {
  if (!app.token) return;
  try {
    sessionStorage.setItem("stitch-draft:" + app.token,
      JSON.stringify({ ordered, rangeStart, rangeEnd, skipped: [...skipped], gridSlots: [...gridSlots], settings: Object.fromEntries(fields.map(id => [id, $(id).value])),
        invertX: $("invertX").checked, invertY: $("invertY").checked,
        output: $("outputDir").value, viewChannel: $("viewChannel").value, step: activeStep }));
  } catch { /* The current tab remains usable without storage. */ }
}

function populateChannels() {
  const first = app.slides.get(activeTiles[0] ?? ordered[0]);
  const choices = (first?.channels || []).map((name, i) => option(String(i), name));
  const set = (el, choices) => {
    const current = choices.some(o => o.value === el.value) ? el.value : (choices[0]?.value ?? "");
    selectOptions(el, choices, current);
  };
  set($("channel"), choices);
  $("channel").disabled = !first || $("method").value === "grid";
  set($("viewChannel"), first?.rgb ? [option("0", "RGB composite")] : choices.map((o, i) => {
    const color = colorNames[first?.colors?.[i]];
    return option(o.value, color ? o.text + " · " + color : o.text);
  }));
}

function gridProblem() {
  const n = activeTiles.length;
  if (!n) return ordered.length ? "Include at least one tile in the sequence." : "Import tile images to set up the grid.";
  if ($("placement").value === "stage") {
    return activeTiles.every(id => app.slides.get(id).stageUm && app.slides.get(id).mpp?.every(v => v > 0)) ? "" :
      "Some tiles lack calibrated stage positions. Choose Acquisition grid.";
  }
  const cols = $("cols").valueAsNumber, rows = $("rows").valueAsNumber;
  if (![cols, rows].every(v => Number.isSafeInteger(v) && v > 0))
    return "Enter positive whole numbers for rows and columns.";
  if (activeGridIndices?.some(slot => slot >= cols * rows))
    return "The selected tile positions exceed this grid. Increase the rows or columns.";
  if (!activeGridIndices && n !== cols * rows) return "The grid needs " + format(cols * rows) + " tiles. The sequence includes " + format(n) + ".";
  if (!["overlapX", "overlapY"].every(id => $(id).valueAsNumber >= 0 && $(id).valueAsNumber < 100))
    return "Enter X and Y overlaps from 0 to less than 100 percent.";
  return "";
}

function refreshSettings() {
  populateChannels();
  const stage = $("placement").value === "stage";
  $("stageFields").hidden = !stage;
  $("gridFields").hidden = stage;
  $("sequenceHelp").textContent = stage
    ? "Drag to change sequence order. Tiles keep their recorded stage positions."
    : "Drag a grip to reorder. Uncheck a tile to skip it.";
  $("stageHelp").textContent = activeTiles.some(id => app.slides.get(id).assumedStageUnits)
    ? "Stage coordinates have no unit in this file. Placement assumes micrometres. Check the extent and orientation in Preview."
    : "Stage X and Y are converted to pixels using the recorded pixel size. Check orientation in Preview.";
  const issue = gridProblem();
  $("saveJob").disabled = Boolean(issue);
  $("gridCount").textContent = issue || format(activeTiles.length) + (activeTiles.length === 1 ? " tile assigned" : " tiles assigned");
  $("gridCount").className = issue ? "notice" : "count";
  $("methodHelp").textContent = {
    phase: "Estimate neighbour translations from the phase shift in overlapping image regions.",
    ncc: "Search each overlap for the best match to a patch from its neighbour.",
    grid: "Write the mosaic at the positions defined by the acquisition grid."
  }[$("method").value];
  $("runHint").textContent = issue;
  updateRunButton();
  if (activeStep === "grid") updateGridDiagram();
  if (activeStep === "output") outputFacts();
}

function facts(el, entries) {
  el.replaceChildren(...entries.flatMap(([name, value]) => [node("dt", name), node("dd", value)]));
}
function gridFacts() {
  if ($("placement").value === "stage") {
    const axes = ["X", "Y"].filter(a => $("invert" + a).checked);
    return [["Placement", "OME stage positions"], ["Tiles", format(activeTiles.length)],
      ["Inverted axes", axes.join(" and ") || "None"]];
  }
  return [["Grid", $("cols").value + " columns × " + $("rows").value + " rows"],
    ["Tiles", format(activeTiles.length)], ["Order", $("scan").selectedOptions[0].text],
    ["First tile", $("corner").selectedOptions[0].text],
    ["Overlap (X / Y)", $("overlapX").value + "% / " + $("overlapY").value + "%"]];
}
function outputFacts() {
  facts($("jobFacts"), [...gridFacts(), ["Registration", $("method").selectedOptions[0].text],
    ["Fusion", $("fusion").selectedOptions[0].text]]);
  const tile = app.slides.get(activeTiles[0]);
  $("channelLegend").hidden = !tile || tile.rgb || !app.autoPyramidEdge;
  $("channelColors").replaceChildren(...(!tile || tile.rgb ? [] : tile.channels.map((name, index) => {
    const item = node("li"), swatch = node("span");
    const color = tile.colors?.[index];
    swatch.style.backgroundColor = color || "transparent";
    swatch.setAttribute("aria-hidden", "true");
    item.append(swatch, name + (colorNames[color] ? " · " + colorNames[color] : ""));
    return item;
  })));
  $("pyramidHelp").textContent = !app.autoPyramidEdge
    ? "Relaunch ImageStitchToolkit to use the updated exporter."
    : { auto: "Build a pyramid when the stitched width or height reaches " + format(app.autoPyramidEdge) + " pixels.",
        always: "Add downsampled levels for zooming and browsing.",
        never: "Write one full-resolution image level." }[$("pyramid").value];
}

function showStep(step, focus = false) {
  if (!steps.includes(step)) return;
  if (step === "grid" && overviewSelection?.size) {
    applyOverviewSelection();
    return;
  }
  if (step !== "preview") endOverviewSelection();
  activeStep = step;
  $("stepPicker").value = step;
  for (const key of steps) {
    const tab = $("tab-" + key), active = key === step;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    $("step-" + key).hidden = !active;
  }
  if (focus) {
    const tab = $("tab-" + step);
    (tab.getClientRects().length ? tab : $("stepPicker")).focus({ preventScroll: true });
  }
  document.querySelector("main.workflow").scrollTop = 0;
  refreshSettings();
  if (step === "preview") renderPreview();
  rememberDraft();
}

function previewControls(ready) {
  for (const id of ["zoomOut", "zoomIn", "fitView", "outlines", "selectOverview"]) $(id).disabled = !ready;
}
function previewFailure(message) {
  endOverviewSelection();
  $("previewMessage").textContent = message;
  $("previewEmpty").hidden = false;
  $("previewStatus").textContent = "Layout unavailable";
  $("fixPreview").textContent = ordered.length ? "Grid setup" : "Import images";
  previewControls(false);
}

function drawOutlines() {
  if (!viewer) return;
  viewer.clearOverlays();
  selectionBoxes.clear();
  if ((!$("outlines").checked && !overviewSelection) || !previewView) return;
  const { tiles, tileWidth: unit, tileHeight: h } = previewView;
  tiles.forEach((tile, i) => {
    const box = node("div", undefined, "tile-outline");
    const position = sequenceRows.get(tile.id)?.position ?? i + 1;
    box.title = position + " · " + tile.title;
    box.append(node("span", String(position)));
    if (overviewSelection) {
      box.classList.toggle("picked", overviewSelection.has(tile.id));
      box.classList.toggle("key-tile", i === overviewKeyIndex);
      selectionBoxes.set(tile.id, box);
    }
    viewer.addOverlay({ element: box, location: new OpenSeadragon.Rect(tile.x / unit, tile.y / unit, 1, h / unit) });
  });
}

async function renderPreview() {
  const current = job(), displayChannel = Number($("viewChannel").value);
  const key = JSON.stringify([current, displayChannel]);
  if (key === previewKey && previewView) {
    drawOutlines();
    viewer.viewport?.goHome(true);
    return;
  }
  const rev = ++previewRevision;
  endOverviewSelection();
  previewView = null;
  previewKey = key;
  viewer?.destroy();
  viewer = null;
  previewControls(false);
  facts($("previewFacts"), gridFacts());
  const problem = gridProblem();
  if (problem) return previewFailure(problem);
  $("previewEmpty").hidden = true;
  $("previewStatus").textContent = "Placing tiles…";
  try {
    const view = await request("/api/preview", { ...current, viewChannel: displayChannel });
    if (rev !== previewRevision) return;
    const unit = view.tileWidth;
    const osd = viewer = OpenSeadragon({ element: $("tileViewer"), showNavigationControl: false,
      sequenceMode: false, animationTime: 0.18, blendTime: 0, visibilityRatio: 0.2,
      maxZoomPixelRatio: 4, gestureSettingsTouch: { pinchToZoom: true }, crossOriginPolicy: false });
    function failed() {
      if (rev !== previewRevision) return;
      previewView = null;
      previewFailure("A tile overview could not be read. Check the source files and reopen Preview.");
    }
    osd.addHandler("open-failed", failed);
    osd.addHandler("open", () => {
      if (rev !== previewRevision) return;
      if (osd.world.getItemCount() !== view.tiles.length) return failed();
      previewView = view;
      drawOutlines();
      osd.viewport.goHome(true);
      const shape = new Set(view.tiles.map(t => t.col)).size + " columns × " + new Set(view.tiles.map(t => t.row)).size + " rows";
      facts($("previewFacts"), [...gridFacts(), ...(current.placement === "stage" ? [["Grid", shape]] : []),
        ["Extent", format(view.width) + " × " + format(view.height) + " px"]]);
      $("previewStatus").textContent = format(view.tiles.length) + " tiles · " +
        (current.placement === "stage" ? "OME stage positions" : "Nominal grid positions");
      previewControls(true);
    });
    osd.addHandler("tile-load-failed", failed);
    // Use the export channel palette even if individual files specify different LUTs.
    const palette = app.slides.get(view.tiles[0].id).colors;
    osd.open(view.tiles.map(t => ({ tileSource: { type: "image",
      url: imageURL(app.slides.get(t.id), displayChannel, 512, view.window, palette?.[displayChannel]), buildPyramid: false },
      x: t.x / unit, y: t.y / unit, width: 1 })));
  } catch (error) {
    if (rev === previewRevision) previewFailure(error.message);
  }
}

function updateRunButton() {
  $("runJob").disabled = !app.token || (!app.autoPyramidEdge && $("pyramid").value !== "never") || !!gridProblem() || !$("outputDir").value.trim() ||
    runPending || runState.status === "running";
}
function showRun(state) {
  runState = state;
  updateRunButton();
  $("result").hidden = state.status === "idle";
  $("activityDetails").hidden = state.status !== "running";
  $("openResult").hidden = state.status !== "complete";
  $("runProgress").hidden = state.status === "failed";
  $("runProgress").value = state.progress || 0;
  $("runTitle").textContent = { running: "Stitching", complete: "Stitch complete", failed: "Stitch failed" }[state.status] || "";
  const result = state.result;
  $("runMessage").textContent = result
    ? format(result.width) + " × " + format(result.height) + " px" +
      (result.levels ? " · " + result.levels + (result.levels === 1 ? " resolution level" : " resolution levels") : "") +
      (result.pairs ? " · " + result.accepted + " of " + result.pairs + " neighbour matches accepted" : "") +
      (result.stageOnly ? "\n" + result.stageOnly + " tiles retained their recorded stage positions without a neighbour match." : "") + "\n" + result.directory
    : state.message || "";
  if (state.status !== "idle") status(state.message);
}
async function pollRun() {
  clearTimeout(pollTimer);
  try {
    const state = await request("/api/status");
    showRun(state);
    if (state.status === "running") pollTimer = setTimeout(pollRun, 650);
  } catch (error) {
    status("Reconnecting to workstation…");
    pollTimer = setTimeout(pollRun, 2000);
  }
}

function safe(fn) {
  return async (...args) => {
    try { await fn(...args); }
    catch (error) { status(error.message); }
  };
}
function bind() {
  bindOverviewSelection();
  for (const [i, step] of steps.entries()) {
    const tab = $("tab-" + step);
    $("stepPicker").add(option(step, tab.textContent.trim()));
    tab.onclick = () => showStep(step);
    tab.onkeydown = event => {
      const dest = { ArrowLeft: (i + steps.length - 1) % steps.length,
        ArrowRight: (i + 1) % steps.length, Home: 0, End: steps.length - 1 }[event.key];
      if (dest !== undefined) { event.preventDefault(); showStep(steps[dest], true); }
    };
  }
  $("stepPicker").onchange = e => showStep(e.target.value, true);
  for (const button of document.querySelectorAll("[data-step]"))
    button.onclick = () => showStep(button.dataset.step, true);
  $("librarySearch").oninput = e => libraryGrid.setGridOption("quickFilterText", e.target.value);
  for (const id of [...fields, "invertX", "invertY"]) $(id).oninput = () => { refreshSettings(); rememberDraft(); };
  $("viewChannel").onchange = () => { rememberDraft(); renderPreview(); };
  $("outlines").onchange = drawOutlines;
  $("zoomIn").onclick = () => viewer.viewport.zoomBy(1.5);
  $("zoomOut").onclick = () => viewer.viewport.zoomBy(1 / 1.5);
  $("fitView").onclick = () => viewer.viewport.goHome();
  $("fixPreview").onclick = () => showStep(ordered.length ? "grid" : "slides", true);
  $("outputDir").oninput = () => { updateRunButton(); rememberDraft(); };
  $("browseOutput").onclick = safe(async () => {
    const folder = await pickWorkstationPath("output", $("outputDir").value);
    if (folder) { $("outputDir").value = folder; $("outputDir").oninput(); }
  });
  $("runJob").onclick = async () => {
    runPending = true;
    updateRunButton();
    try {
      await request("/api/run", { job: job(), output: $("outputDir").value.trim() });
      await pollRun();
    } catch (error) {
      $("runHint").textContent = error.message;
      status(error.message);
    } finally {
      runPending = false;
      updateRunButton();
    }
  };
  $("activityDetails").onclick = () => showStep("output", true);
  $("openResult").onclick = safe(() => request("/api/open-output-folder", { directory: runState.result.directory }));
  $("saveJob").onclick = safe(async () => {
    const documentToSave = job();
    await request("/api/preview", documentToSave);
    const url = URL.createObjectURL(new Blob([JSON.stringify(documentToSave, null, 2)], { type: "application/json" }));
    const link = node("a");
    link.href = url;
    link.download = "grid-job.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("loadJob").onclick = () => $("jobFile").click();
  $("jobFile").onchange = safe(async () => {
    const file = $("jobFile").files[0];
    $("jobFile").value = "";
    if (!file) return;
    const saved = JSON.parse(await file.text());
    const sources = await request("/api/load", saved);
    endOverviewSelection();
    Object.assign(app.locations, sources.locations);
    for (const slide of sources.slides) app.slides.set(slide.id, slide);
    ordered = sources.order;
    restoreSequence();
    if (saved.gridIndices) gridSlots = new Map(ordered.map((id, i) => [id, saved.gridIndices[i]]));
    rebuildSequence();
    app.library = new Set(ordered);
    rememberLibrary();
    resetImageBrowser();
    for (const id of fields.filter(k => k !== "channel")) $(id).value = saved[id] ?? ({ placement: "grid", pyramid: "auto" }[id] ?? "");
    for (const id of ["invertX", "invertY"]) $(id).checked = saved[id] ?? true;
    populateChannels();
    $("channel").value = saved.channel;
    renderSetup();
    showStep("grid", true);
    status("Opened " + file.name);
  });
}

async function start() {
  const workspace = await request("/api/workspace");
  document.title = `${location.port || "80"} · ImageStitchToolkit`;
  app.autoPyramidEdge = workspace.autoPyramidEdge;
  Object.assign(app, { token: workspace.token, locations: workspace.locations, canImport: true,
    importReview: true, scopedImport: true, folderBrowser: true, fileBrowser: workspace.fileBrowser, desktopFolderPicker: workspace.desktopFolderPicker,
    folderPickerWindowTitle: workspace.folderPickerWindowTitle });
  app.slides = new Map(workspace.slides.map(s => [s.id, s]));
  app.library = workspaceLibrary(app.slides, app.token);
  let draft;
  try { draft = JSON.parse(sessionStorage.getItem("stitch-draft:" + app.token)); } catch {}
  ordered = (draft?.ordered || []).filter(id => app.library.has(id));
  const restored = new Set(ordered);
  ordered.push(...[...app.library].filter(id => !restored.has(id)).sort(naturalOrder));
  restoreSequence(draft);
  $("outputDir").value = draft?.output ?? workspace.output;
  initSetup();
  rebuildSequence();
  initGridDiagram();
  initSharedStorage(workspace.facilityStorage);
  bind();
  if (!draft) applyImportDefaults();
  populateChannels();
  for (const id of fields) if (draft?.settings?.[id] !== undefined) $(id).value = draft.settings[id];
  for (const id of ["invertX", "invertY"]) $(id).checked = draft?.[id] ?? true;
  if (draft?.viewChannel != null) $("viewChannel").value = draft.viewChannel;
  renderSetup();
  const linkedStep = location.hash.slice(1);
  showStep(steps.includes(linkedStep) ? linkedStep : steps.includes(draft?.step) ? draft.step : "slides");
  window.addEventListener("hashchange", () => {
    const step = location.hash.slice(1);
    if (steps.includes(step)) showStep(step);
  });
  $("sessionMode").textContent = "Live workstation";
  status("Ready");
  await pollRun();
}
const helpTutorials = $("helpTutorials");
helpTutorials.onclick = event => {
  if (event.target.closest("a")) helpTutorials.hidePopover();
};
start().catch(error => { $("sessionMode").textContent = "Workstation unavailable"; status(error.message); });
