"""Two-dimensional grid placement, translation registration and streamed OME-TIFF fusion."""

import json
import math
import os
import tempfile
from collections import OrderedDict
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import lsqr
from scipy.spatial import cKDTree

from catalog import source_signature
from mosaic_export import PYRAMID_MODES, TILE, level_sizes, write_mosaic
from readers import open_slide, source_file

SCHEMA = "image-stitch-toolkit/job/1"
METHODS = ("phase", "ncc", "grid")
FUSIONS = ("linear", "average", "maximum", "overwrite")


@dataclass(frozen=True)
class Tile:
    key: str
    path: Path
    info: dict
    col: int
    row: int
    x: int
    y: int


def grid_cells(rows, cols, scan, corner, indices=None):
    by_row = scan.endswith("rows")
    inner = cols if by_row else rows
    for index in range(rows * cols) if indices is None else indices:
        line, step = divmod(index, inner)
        pos = inner - 1 - step if scan.startswith("snake") and line % 2 else step
        col, row = (pos, line) if by_row else (line, pos)
        yield (
            cols - 1 - col if corner.endswith("right") else col,
            rows - 1 - row if corner.startswith("bottom") else row,
        )


def stage_axis(values, tile_size, inverted):
    """Group nearby stage coordinates into acquisition rows/columns, retaining pixel jitter."""
    sign = -1 if inverted else 1
    coords = np.asarray(values) * sign
    coords -= coords.min()
    ranks = np.zeros(len(coords), dtype=int)
    centers = []
    for i in np.argsort(coords):
        if not centers or coords[i] - centers[-1] > max(2, tile_size * 0.05):
            centers.append(coords[i])
        ranks[i] = len(centers) - 1
    return np.rint(coords).astype(int), ranks


def plan_grid(job, catalog):
    if not isinstance(job, dict) or job.get("schema") != SCHEMA:
        raise ValueError("Open an ImageStitchToolkit job JSON.")
    records = job.get("tiles")
    if not isinstance(records, list) or not records:
        raise ValueError("Import at least one tile.")
    mode = job.get("placement", "grid")
    if mode not in ("grid", "stage"):
        raise ValueError("Choose a tile placement method.")
    rows, cols = job.get("rows"), job.get("cols")
    if mode == "stage":
        rows, cols = 1, len(records)
    if any(type(v) is not int or v < 1 for v in (rows, cols)):
        raise ValueError("Rows and columns must be positive whole numbers.")
    indices = job.get("gridIndices")
    if indices is not None:
        if (mode != "grid" or not isinstance(indices, list) or len(indices) != len(records)
                or any(type(i) is not int or not 0 <= i < rows * cols for i in indices)
                or len(set(indices)) != len(records)):
            raise ValueError("Each selected tile needs a distinct position in the acquisition grid.")
    elif len(records) != rows * cols:
        raise ValueError(
            f"The grid needs {rows * cols} tiles ({rows} rows × {cols} columns)."
        )
    scan, corner = (
        ("rows", "top-left")
        if mode == "stage"
        else (job.get("scan"), job.get("corner"))
    )
    if scan not in ("rows", "columns", "snake-rows", "snake-columns"):
        raise ValueError("Choose an acquisition order.")
    if corner not in ("top-left", "top-right", "bottom-left", "bottom-right"):
        raise ValueError("Choose the first tile's corner.")
    ox, oy = (0, 0) if mode == "stage" else (job.get("overlapX"), job.get("overlapY"))
    if any(type(v) not in (int, float) or not 0 <= v < 100 for v in (ox, oy)):
        raise ValueError("Enter X and Y overlaps from 0 to less than 100 percent.")
    if job.get("method") not in METHODS or job.get("fusion") not in FUSIONS:
        raise ValueError("Choose a supported registration and fusion method.")
    if job.get("pyramid", "auto") not in PYRAMID_MODES:
        raise ValueError(
            "Choose Automatic, Always or Never for the resolution pyramid."
        )
    tiles, seen = [], set()
    for record, (col, row) in zip(records, grid_cells(rows, cols, scan, corner, indices)):
        if not isinstance(record, dict) or not isinstance(record.get("path"), str):
            raise ValueError("Each tile needs a source path.")
        path, series = Path(record["path"]), record.get("series", 0)
        if not path.is_absolute() or type(series) is not int or series < 0:
            raise ValueError(
                "Each tile needs an absolute path and a valid series index."
            )
        keys = catalog.by_file.get(path, ())
        key = next((k for k in keys if catalog.slides[k]["series"] == series), None)
        if key is None:
            raise ValueError(
                f"Import {path}, series {series + 1}, before opening this grid."
            )
        if key in seen:
            raise ValueError(f"Tile appears twice: {path.name}, series {series + 1}.")
        seen.add(key)
        info = catalog.slides[key]
        if record.get("signature", info["signature"]) != info["signature"]:
            raise ValueError(f"The source differs from the saved job: {path}.")
        first = tiles[0].info if tiles else info
        for field in ("width", "height", "dtype", "rgb", "channels"):
            if info[field] != first[field]:
                raise ValueError(
                    f"{info['title']} differs from the first tile ({field}). Use matching tiles."
                )
        for a, b in zip(first["mpp"], info["mpp"]):
            if (a is None) != (b is None) or (
                a is not None and not math.isclose(a, b, rel_tol=0.001)
            ):
                raise ValueError(f"{info['title']} has different pixel calibration.")
        x = round(col * info["width"] * (1 - ox / 100))
        y = round(row * info["height"] * (1 - oy / 100))
        tiles.append(Tile(key, path, info, col, row, x, y))
    channel = job.get("channel")
    if type(channel) is not int or not 0 <= channel < len(tiles[0].info["channels"]):
        raise ValueError("Choose a matching channel available in every tile.")
    if mode == "stage":
        if not all(
            "stageUm" in t.info and all(p and p > 0 for p in t.info["mpp"])
            for t in tiles
        ):
            raise ValueError(
                "Each tile needs OME stage X/Y and pixel calibration. Choose acquisition grid."
            )
        axes = []
        for k, (size, flip) in enumerate((("width", "invertX"), ("height", "invertY"))):
            inverted = job.get(flip, True)
            if type(inverted) is not bool:
                raise ValueError("Stage inversion must be on or off.")
            axes.append(
                stage_axis(
                    [t.info["stageUm"][k] / first["mpp"][k] for t in tiles],
                    first[size],
                    inverted,
                )
            )
        (xs, cols), (ys, rows) = axes
        tiles = [
            Tile(t.key, t.path, t.info, int(col), int(row), int(x), int(y))
            for t, col, row, x, y in zip(tiles, cols, rows, xs, ys)
        ]
        if len({(t.col, t.row) for t in tiles}) != len(tiles):
            raise ValueError(
                "Several tiles occupy the same stage position. Select one acquisition or use the manual grid."
            )
    return tiles


def layout(tiles, positions):
    points = np.asarray(positions, dtype=np.int64)
    points = points - points.min(axis=0)
    info = tiles[0].info
    width, height = (points.max(axis=0) + [info["width"], info["height"]]).tolist()
    return dict(
        width=width,
        height=height,
        tileWidth=info["width"],
        tileHeight=info["height"],
        tiles=[
            dict(
                id=t.key,
                title=t.info["title"],
                col=t.col,
                row=t.row,
                x=int(x),
                y=int(y),
            )
            for t, (x, y) in zip(tiles, points)
        ],
    )


class TileReaders(AbstractContextManager):
    """Reuse region readers across nearby output blocks with a bounded file count."""

    def __init__(self):
        self.opened = OrderedDict()
        self.files = OrderedDict()

    def get(self, tile):
        reader = self.opened.pop(tile.key, None)
        if reader is None:
            if len(self.opened) >= 8:
                self.opened.popitem(last=False)[1].close()
            if tile.path not in self.files and len(self.files) >= 8:
                old, (ctx, _) = self.files.popitem(last=False)
                for key, cached in list(self.opened.items()):
                    if cached.path == old:
                        self.opened.pop(key).close()
                ctx.__exit__(None, None, None)
            if tile.path not in self.files:
                ctx = source_file(tile.path)
                _, options = ctx.__enter__()
                self.files[tile.path] = ctx, options
            self.files.move_to_end(tile.path)
            reader = open_slide(
                tile.path, tile.info["series"], **self.files[tile.path][1]
            )
            reader.path = tile.path
        self.opened[tile.key] = reader
        return reader

    def __exit__(self, *exc):
        for reader in self.opened.values():
            reader.close()
        for ctx, _ in self.files.values():
            ctx.__exit__(*exc)


def match_pair(readers, a, b, channel, method):
    """Compare a central region of the nominal overlap in full-resolution pixels."""
    dx, dy = b.x - a.x, b.y - a.y
    width, height = a.info["width"] - abs(dx), a.info["height"] - abs(dy)
    w, h = min(width, 1536), min(height, 1536)
    if min(w, h) < 12:
        return None
    x, y = max(0, -dx) + (width - w) // 2, max(0, -dy) + (height - h) // 2
    left = readers.get(a).read_native(0, (x + dx, y + dy, w, h), channel)
    right = readers.get(b).read_native(0, (x, y, w, h), channel)

    def normalize(data):
        data = data.astype(np.float64)
        std = data.std()
        if not np.isfinite(std) or std == 0:
            return None
        return np.ascontiguousarray((data - data.mean()) / std, dtype=np.float32)

    left, right = normalize(left), normalize(right)
    if left is None or right is None:
        return None
    mx, my = min(128, w // 3), min(128, h // 3)
    if method == "phase":
        window = cv2.createHanningWindow((w, h), cv2.CV_32F)
        shift, _ = cv2.phaseCorrelate(right.copy(), left.copy(), window)
        if not all(map(math.isfinite, shift)):
            return None
        sx, sy = map(round, shift)
    else:
        template = right[my : h - my, mx : w - mx]
        if template.std() < 1e-6:
            return None
        scores = cv2.matchTemplate(left, template, cv2.TM_CCOEFF_NORMED)
        px, py = cv2.minMaxLoc(scores)[3]
        sx, sy = px - mx, py - my
    if abs(sx) > mx or abs(sy) > my:
        return None
    ax, ay = max(0, sx), max(0, sy)
    bx, by = max(0, -sx), max(0, -sy)
    nx, ny = w - abs(sx), h - abs(sy)
    p = left[ay : ay + ny, ax : ax + nx]
    q = right[by : by + ny, bx : bx + nx]
    p, q = p - p.mean(), q - q.mean()
    denom = np.linalg.norm(p) * np.linalg.norm(q)
    score = float(np.sum(p * q) / denom) if denom else 0.0
    return (dx + sx, dy + sy, min(score, 1.0)) if score >= 0.35 else None


def register(tiles, readers, job, progress):
    nominal = [(t.x, t.y) for t in tiles]
    if job["method"] == "grid" or len(tiles) == 1:
        return nominal, []
    cells = {(t.col, t.row): i for i, t in enumerate(tiles)}
    pairs = [
        (i, cells[neighbor])
        for i, t in enumerate(tiles)
        for neighbor in ((t.col + 1, t.row), (t.col, t.row + 1))
        if neighbor in cells
    ]
    if job.get("placement") == "stage":
        # Skipping a stage row can make physically distant tiles adjacent in rank.
        pairs = [(i, j) for i, j in pairs
                 if abs(tiles[i].x - tiles[j].x) < tiles[i].info["width"]
                 and abs(tiles[i].y - tiles[j].y) < tiles[i].info["height"]]
    if not pairs and (job.get("gridIndices") is not None or job.get("placement") == "stage"):
        return nominal, []
    links, diagnostics = [], []
    for n, (i, j) in enumerate(pairs):
        progress(f"Matching neighbours {n + 1} of {len(pairs)}", 0.4 * n / len(pairs))
        result = match_pair(readers, tiles[i], tiles[j], job["channel"], job["method"])
        entry = dict(a=i, b=j, accepted=result is not None)
        if result:
            dx, dy, score = result
            links.append((i, j, dx, dy, score))
            entry.update(dx=dx, dy=dy, correlation=score)
        diagnostics.append(entry)
    n = len(tiles)
    ii, jj = [v[0] for v in links], [v[1] for v in links]
    graph = coo_matrix((np.ones(len(links)), (ii, jj)), shape=(n, n)).tocsr()
    count, labels = connected_components(graph, directed=False)
    expected_components = 1
    if count > 1 and job.get("gridIndices") is not None:
        pi, pj = zip(*pairs)
        planned = coo_matrix((np.ones(len(pairs)), (pi, pj)), shape=(n, n))
        expected_components = connected_components(planned, directed=False, return_labels=False)
    if not links or (count > expected_components and job.get("placement") != "stage"):
        raise ValueError(
            f"Only {len(links)} of {len(pairs)} neighbour matches passed. "
            "Check order, overlap and matching channel in Preview, or use grid positions."
        )
    # Solve corrections to the nominal positions. Pin one tile per component,
    # including textureless stage tiles which have no accepted neighbours.
    m = len(links)
    matrix = coo_matrix(
        ([-1.0] * m + [1.0] * m, (list(range(m)) * 2, ii + jj)), shape=(m, n)
    ).tocsr()
    nominal = np.asarray(nominal)
    deltas = np.array([[v[2], v[3]] for v in links]) - matrix @ nominal
    free = np.ones(n, dtype=bool)
    free[np.unique(labels, return_index=True)[1]] = False
    matrix = matrix[:, free]
    weights = np.array([v[4] for v in links])
    # Downweight edges with large closure errors in grids with redundant links.
    for _ in range(3):
        weighted = matrix.multiply(weights[:, None]).tocsr()
        fit = np.column_stack(
            [
                lsqr(
                    weighted,
                    axis * weights,
                    atol=1e-10,
                    btol=1e-10,
                    iter_lim=max(100, 2 * n),
                )[0]
                for axis in deltas.T
            ]
        )
        residuals = np.linalg.norm(matrix @ fit - deltas, axis=1)
        weights = np.array([v[4] for v in links]) / np.sqrt(
            np.maximum(1.0, residuals / 2)
        )
    for entry, residual in zip((e for e in diagnostics if e["accepted"]), residuals):
        entry["residualPx"] = round(float(residual), 3)
    corrections = np.zeros((n, 2))
    corrections[free] = fit
    for group in range(count):
        inside = labels == group
        corrections[inside] -= np.rint(np.median(corrections[inside], axis=0))
    return nominal + np.rint(corrections).astype(int), diagnostics


def fused_blocks(view, tiles, readers, fusion, block=TILE):
    width, height = view["width"], view["height"]
    tw, th = view["tileWidth"], view["tileHeight"]
    info = tiles[0].info
    dtype = np.dtype(info["dtype"])
    coords = np.array([(t["x"], t["y"]) for t in view["tiles"]])
    index = cKDTree(coords / [tw + block, th + block])
    channels = [None] if info["rgb"] else range(len(info["channels"]))
    for channel in channels:
        for y in range(0, height, block):
            for x in range(0, width, block):
                shape = (block, block, 3) if channel is None else (block, block)
                weighted = fusion in ("linear", "average")
                acc = np.zeros(shape, np.float64 if weighted else dtype)
                cover = np.zeros((block, block), np.float64)
                center = np.array([x + (block - tw) / 2, y + (block - th) / 2])
                nearby = index.query_ball_point(
                    center / [tw + block, th + block], 0.5000000001, p=np.inf
                )
                for i in sorted(nearby):
                    tx, ty = coords[i]
                    l, t = max(x, tx), max(y, ty)
                    r, b = min(x + block, tx + tw), min(y + block, ty + th)
                    if l >= r or t >= b:
                        continue
                    u, v = l - tx, t - ty
                    rect = tuple(map(int, (u, v, r - l, b - t)))
                    pixels = readers.get(tiles[i]).read_native(0, rect, channel)
                    out = acc[t - y : b - y, l - x : r - x]
                    weight = cover[t - y : b - y, l - x : r - x]
                    if weighted:
                        w = 1.0
                        if fusion == "linear":
                            xs, ys = np.arange(u, r - tx), np.arange(v, b - ty)
                            w = np.minimum(
                                np.minimum(xs + 1, tw - xs),
                                np.minimum(ys + 1, th - ys)[:, None],
                            )
                        weight += w
                        out += pixels.astype(np.float64) * (
                            w[..., None]
                            if channel is None and fusion == "linear"
                            else w
                        )
                    elif fusion == "maximum":
                        used = weight.astype(bool)
                        out[:] = np.where(
                            used[..., None] if channel is None else used,
                            np.maximum(out, pixels),
                            pixels,
                        )
                        weight[:] = 1
                    else:
                        out[:] = pixels
                if weighted:
                    cover[cover == 0] = 1
                    acc /= cover[..., None] if channel is None else cover
                    if dtype.kind in "iu":
                        np.rint(acc, out=acc)
                yield acc.astype(dtype, copy=False)


def execute(job, catalog, output, progress=lambda text, fraction: None):
    tiles = plan_grid(job, catalog)
    for path, signature in {(t.path, t.info["signature"]) for t in tiles}:
        if source_signature(path) != signature:
            raise ValueError(
                f"Tile changed after import: {path}. Reopen the workstation and import it again."
            )
    output = Path(output).expanduser()
    if not output.is_absolute():
        raise ValueError("Choose an absolute output folder.")
    with TileReaders() as readers:
        positions, links = register(tiles, readers, job, progress)
        view = layout(tiles, positions)
        matched = {
            edge[key] for edge in links if edge["accepted"] for key in ("a", "b")
        }
        stage_only = []
        if job.get("placement") == "stage" and job["method"] != "grid" and len(tiles) > 1:
            stage_only = [i for i in range(len(tiles)) if i not in matched]
        h, w = view["height"], view["width"]
        info = tiles[0].info
        sizes = level_sizes(w, h, job.get("pyramid", "auto"))
        output.mkdir(parents=True, exist_ok=True)
        destination = output / ("grid-" + uuid4().hex[:12])
        # Publish the whole directory only after the TIFF and positions both finish.
        with tempfile.TemporaryDirectory(dir=output, prefix=".stitch-") as tmp:
            staging = Path(tmp) / "result"
            staging.mkdir()
            write_mosaic(
                staging / "mosaic.ome.tif",
                sizes,
                info,
                fused_blocks(view, tiles, readers, job["fusion"]),
                progress,
            )
            for name, value in (
                ("job", {"pyramid": "auto", **job}),
                (
                    "positions",
                    dict(**view, neighbours=links, stageOnlyTiles=stage_only),
                ),
            ):
                (staging / f"{name}.json").write_text(
                    json.dumps(value, indent=2), encoding="utf-8"
                )
            os.rename(staging, destination)
    return dict(
        directory=str(destination),
        width=w,
        height=h,
        levels=len(sizes),
        accepted=sum(e["accepted"] for e in links),
        pairs=len(links),
        stageOnly=len(stage_only),
    )
