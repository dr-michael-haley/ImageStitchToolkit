"use strict";

let diagram, diagramFrame = 0, diagramZoom = 1, diagramPan = {x: 0, y: 0};
let diagramTransform = null;

// Python's round and NumPy's rint both resolve half-pixel ties to the even pixel.
function pixelOffset(value) {
  const floor = Math.floor(value);
  return value - floor === .5 ? floor + (floor % 2) : Math.round(value);
}

function diagramDimensions(cols, rows) {
  return format(cols) + (cols === 1 ? " column × " : " columns × ") +
    format(rows) + (rows === 1 ? " row" : " rows");
}

function gridDiagramModel() {
  const points = [];
  if (!activeTiles.length) return {points, message: gridProblem()};
  const first = app.slides.get(activeTiles[0]);
  const w = first.width, h = first.height;
  let width, height, caption, warning = "";
  if ($("placement").value === "stage") {
    const issue = gridProblem();
    if (issue) return {points, message: issue};
    const signX = $("invertX").checked ? -1 : 1, signY = $("invertY").checked ? -1 : 1;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const id of activeTiles) {
      const xy = app.slides.get(id).stageUm;
      const x = signX * xy[0] / first.mpp[0], y = signY * xy[1] / first.mpp[1];
      minX = Math.min(x, minX); minY = Math.min(y, minY);
      maxX = Math.max(x, maxX); maxY = Math.max(y, maxY);
      points.push({id, x, y});
    }
    for (const p of points) { p.x -= minX; p.y -= minY; }
    width = pixelOffset(maxX - minX) + w; height = pixelOffset(maxY - minY) + h;
    // Use the same 5% stage-coordinate grouping as the stitcher's stage_axis.
    function rank(axis, tileSize) {
      let previous = -Infinity, n = 0;
      for (const p of [...points].sort((a, b) => a[axis] - b[axis])) {
        if (p[axis] - previous > Math.max(2, tileSize * .05)) {
          previous = p[axis]; n++;
        }
        if (axis === "x") p.col = n;
        else p.row = n;
      }
      return n;
    }
    const cols = rank("x", w), rows = rank("y", h);
    const occupied = new Set(points.map(p => p.col + "/" + p.row));
    if (occupied.size < points.length) warning = "Stage positions repeat. Select one acquisition or use an acquisition grid.";
    for (const p of points) { p.x = pixelOffset(p.x); p.y = pixelOffset(p.y); }
    caption = diagramDimensions(cols, rows);
  } else {
    const cols = $("cols").valueAsNumber, rows = $("rows").valueAsNumber;
    const ox = $("overlapX").valueAsNumber, oy = $("overlapY").valueAsNumber;
    if (![cols, rows].every(v => Number.isSafeInteger(v) && v > 0) ||
        ![ox, oy].every(v => v >= 0 && v < 100)) return {points, message: gridProblem()};
    const dx = w * (1 - ox / 100), dy = h * (1 - oy / 100);
    const scan = $("scan").value, corner = $("corner").value;
    const byRow = scan.endsWith("rows"), inner = byRow ? cols : rows;
    for (let i = 0; i < Math.min(activeTiles.length, cols * rows); i++) {
      const slot = activeGridIndices ? activeGridIndices[i] : i;
      if (slot >= cols * rows) continue;
      const line = Math.floor(slot / inner), step = slot % inner;
      const offset = scan.startsWith("snake") && line % 2 ? inner - 1 - step : step;
      let col = byRow ? offset : line, row = byRow ? line : offset;
      if (corner.endsWith("right")) col = cols - 1 - col;
      if (corner.startsWith("bottom")) row = rows - 1 - row;
      points.push({id: activeTiles[i], col, row, x: pixelOffset(col * w * (1 - ox / 100)), y: pixelOffset(row * h * (1 - oy / 100))});
    }
    if (activeGridIndices && points.length) {
      let xMin = Infinity, yMin = Infinity, xMax = 0, yMax = 0;
      let cMin = cols, rMin = rows, cMax = 0, rMax = 0;
      for (const p of points) {
        xMin = Math.min(xMin, p.x); yMin = Math.min(yMin, p.y);
        xMax = Math.max(xMax, p.x); yMax = Math.max(yMax, p.y);
        cMin = Math.min(cMin, p.col); rMin = Math.min(rMin, p.row);
        cMax = Math.max(cMax, p.col); rMax = Math.max(rMax, p.row);
      }
      for (const p of points) { p.x -= xMin; p.y -= yMin; }
      const areaCols = cMax - cMin + 1, areaRows = rMax - rMin + 1;
      return {points, w, h, width: xMax - xMin + w, height: yMax - yMin + h,
        caption: diagramDimensions(areaCols, areaRows), cols: areaCols, rows: areaRows, dx, dy};
    }
    width = pixelOffset((cols - 1) * w * (1 - ox / 100)) + w;
    height = pixelOffset((rows - 1) * h * (1 - oy / 100)) + h;
    caption = diagramDimensions(cols, rows);
    return {points, w, h, width, height, caption, cols, rows, dx, dy};
  }
  return {points, w, h, width, height, caption, warning};
}

function updateGridDiagram() {
  diagram = gridDiagramModel();
  $("diagramEmpty").hidden = Boolean(diagram.points.length);
  $("diagramEmpty").textContent = diagram.message || "";
  $("diagramSummary").textContent = diagram.caption || "Grid arrangement";
  if (diagram.warning) {
    $("gridCount").textContent = diagram.warning;
    $("gridCount").className = "notice";
  }
  scheduleDiagramDraw();
}

function scheduleDiagramDraw() {
  if (diagramFrame || !diagram || activeStep !== "grid") return;
  diagramFrame = requestAnimationFrame(() => { diagramFrame = 0; drawGridDiagram(); });
}

function revealDiagramTile(id) {
  if (!diagramTransform || diagramZoom <= 1 || activeStep !== "grid") return;
  const p = diagram.points.find(tile => tile.id === id);
  if (!p) return;
  const canvas = $("gridDiagram"), {left, top, scale} = diagramTransform;
  const x = left + (p.x + diagram.w / 2) * scale, y = top + (p.y + diagram.h / 2) * scale;
  if (x < 0 || x > canvas.clientWidth || y < 0 || y > canvas.clientHeight) {
    diagramPan.x = (diagram.width / 2 - p.x - diagram.w / 2) * scale;
    diagramPan.y = (diagram.height / 2 - p.y - diagram.h / 2) * scale;
  }
}

function drawGridDiagram() {
  const canvas = $("gridDiagram"), cw = canvas.clientWidth, ch = canvas.clientHeight;
  if (!cw || !ch) return;
  const ratio = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(cw * ratio) || canvas.height !== Math.round(ch * ratio)) {
    canvas.width = Math.round(cw * ratio); canvas.height = Math.round(ch * ratio);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, cw, ch);
  const {points, width, height, w, h} = diagram;
  diagramTransform = null;
  $("diagramFit").disabled = !points.length;
  $("diagramOut").disabled = !points.length || diagramZoom <= 1;
  $("diagramIn").disabled = !points.length || diagramZoom >= 1024;
  if (!points.length) return;
  const scale = Math.min((cw - 36) / width, (ch - 36) / height) * diagramZoom;
  const limitX = Math.max(0, (width * scale - cw) / 2 + 18);
  const limitY = Math.max(0, (height * scale - ch) / 2 + 18);
  diagramPan.x = Math.max(-limitX, Math.min(limitX, diagramPan.x));
  diagramPan.y = Math.max(-limitY, Math.min(limitY, diagramPan.y));
  const left = (cw - width * scale) / 2 + diagramPan.x, top = (ch - height * scale) / 2 + diagramPan.y;
  const tw = w * scale, th = h * scale;
  diagramTransform = {left, top, scale};
  ctx.strokeStyle = "#47585c"; ctx.lineWidth = 1;
  ctx.strokeRect(left, top, width * scale, height * scale);
  if (diagram.cols * diagram.rows <= 1500 && points.length < diagram.cols * diagram.rows) {
    ctx.setLineDash([3, 4]);
    for (let r = 0; r < diagram.rows; r++) for (let c = 0; c < diagram.cols; c++)
      ctx.strokeRect(left + c * diagram.dx * scale, top + r * diagram.dy * scale, tw, th);
    ctx.setLineDash([]);
  }
  function visible(p) {
    const x = left + p.x * scale, y = top + p.y * scale;
    return x < cw && y < ch && x + tw >= 0 && y + th >= 0;
  }
  const gap = Math.min(2, tw * .04, th * .04);
  for (const p of points) {
    if (!visible(p)) continue;
    const x = left + p.x * scale, y = top + p.y * scale;
    ctx.fillStyle = sequenceRows.get(p.id).color;
    ctx.fillRect(x + gap, y + gap, tw - 2 * gap, th - 2 * gap);
    if (Math.min(tw, th) > 8) {
      ctx.strokeStyle = "#172326"; ctx.lineWidth = 1;
      ctx.strokeRect(x + gap, y + gap, tw - 2 * gap, th - 2 * gap);
    }
  }
  if ($("diagramArrows").checked) {
    ctx.strokeStyle = ctx.fillStyle = "#172326";
    for (let i = 1; i < points.length; i++) {
      const a = points[i - 1], b = points[i];
      const x = left + (a.x + w / 2) * scale, y = top + (a.y + h / 2) * scale;
      const dx = (b.x - a.x) * scale, dy = (b.y - a.y) * scale;
      if (Math.max(x, x + dx) < -8 || Math.min(x, x + dx) > cw + 8 ||
          Math.max(y, y + dy) < -8 || Math.min(y, y + dy) > ch + 8) continue;
      const dist = Math.hypot(dx, dy);
      if (dist < 4) continue;
      const ux = dx / dist, uy = dy / dist;
      const inset = Math.min(dist * .29, Math.min(tw, th) * .28);
      const endX = x + dx - ux * inset, endY = y + dy - uy * inset;
      const head = Math.min(7, dist * .19, Math.min(tw, th) * .22);
      const weight = Math.max(.65, head * .26);
      ctx.beginPath(); ctx.moveTo(x + ux * inset, y + uy * inset);
      ctx.lineTo(endX - ux * head * .65, endY - uy * head * .65);
      if (dist > 1.5 * Math.max(tw, th)) {
        ctx.strokeStyle = "#a4b7b5"; ctx.lineWidth = weight + 1.5; ctx.stroke();
      }
      ctx.strokeStyle = "#172326"; ctx.lineWidth = weight; ctx.stroke();
      ctx.beginPath(); ctx.moveTo(endX, endY);
      ctx.lineTo(endX - ux * head - uy * head * .57, endY - uy * head + ux * head * .57);
      ctx.lineTo(endX - ux * head + uy * head * .57, endY - uy * head - ux * head * .57);
      ctx.closePath(); ctx.fill();
    }
  }
  ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.font = "600 " + Math.min(16, Math.max(9, Math.min(tw, th) * .25)) + "px Segoe UI, sans-serif";
  for (const p of points) {
    if (!visible(p)) continue;
    const x = left + p.x * scale, y = top + p.y * scale;
    const label = String(sequenceRows.get(p.id).position);
    if (th > 16 && tw > label.length * 8 + 6) {
      ctx.fillStyle = "#142024";
      ctx.fillText(label, x + tw / 2, y + th / 2);
    }
    if (p.id === focusedTile) {
      ctx.strokeStyle = "#142024"; ctx.lineWidth = 4; ctx.strokeRect(x+2,y+2,tw-4,th-4);
      ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 2; ctx.strokeRect(x+2,y+2,tw-4,th-4);
    }
  }
}

function initGridDiagram() {
  const canvas = $("gridDiagram");
  new ResizeObserver(scheduleDiagramDraw).observe(canvas);
  function zoom(factor) {
    const next = Math.min(1024, Math.max(1, diagramZoom * factor));
    diagramPan.x *= next / diagramZoom; diagramPan.y *= next / diagramZoom;
    diagramZoom = next;
    scheduleDiagramDraw();
  }
  $("diagramIn").onclick = () => zoom(1.6);
  $("diagramOut").onclick = () => zoom(1 / 1.6);
  $("diagramFit").onclick = () => { diagramZoom = 1; diagramPan = {x: 0, y: 0}; scheduleDiagramDraw(); };
  $("diagramArrows").onchange = scheduleDiagramDraw;
  canvas.onkeydown = e => {
    const offset = {ArrowLeft: [50, 0], ArrowRight: [-50, 0], ArrowUp: [0, 50], ArrowDown: [0, -50]}[e.key];
    if (!offset || diagramZoom <= 1) return;
    e.preventDefault();
    diagramPan.x += offset[0]; diagramPan.y += offset[1];
    scheduleDiagramDraw();
  };
  let drag = null;
  canvas.onpointerdown = e => {
    if (e.button !== 0 || !diagramTransform) return;
    canvas.setPointerCapture(e.pointerId);
    drag = {x: e.clientX, y: e.clientY, pan: {...diagramPan}, moved: false};
  };
  canvas.onpointermove = e => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (Math.hypot(dx, dy) > 3) drag.moved = true;
    if (drag.moved) { diagramPan = {x: drag.pan.x + dx, y: drag.pan.y + dy}; scheduleDiagramDraw(); }
  };
  canvas.onpointerup = e => {
    if (drag && !drag.moved && diagramTransform) {
      const rect = canvas.getBoundingClientRect(), t = diagramTransform;
      const x = (e.clientX - rect.left - t.left) / t.scale, y = (e.clientY - rect.top - t.top) / t.scale;
      const hit = diagram.points.findLast(p => x >= p.x && x < p.x + diagram.w && y >= p.y && y < p.y + diagram.h);
      if (hit) focusSequenceTile(hit.id, true);
    }
    drag = null;
  };
  canvas.onpointercancel = () => { drag = null; };
}
