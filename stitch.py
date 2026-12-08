"""Local ImageStitchToolkit workstation and headless job runner."""

import argparse
import io
import json
import secrets
import sys
import threading
import webbrowser
from functools import lru_cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np
from PIL import ImageOps

from catalog import Catalog, discover_inputs
from channel_colors import PALETTE
from mosaic_export import AUTO_PYRAMID_EDGE
from pick_inputs import browse_folders, choose, facility_drives, open_output_folder
from readers import contrast_window, display_image
from stitching import SCHEMA, Tile, TileReaders, execute, layout, plan_grid

WEB = Path(__file__).resolve().with_name("web")
DEFAULT_OUTPUT = Path.home() / "ImageStitchToolkit-results"


def load_sources(job, catalog):
    if (
        not isinstance(job, dict)
        or job.get("schema") != SCHEMA
        or not isinstance(job.get("tiles"), list)
    ):
        raise ValueError("Choose a saved ImageStitchToolkit job.")
    paths = []
    for tile in job["tiles"]:
        if not isinstance(tile, dict) or not isinstance(tile.get("path"), str):
            raise ValueError("Each saved tile must specify a file path.")
        path = Path(tile["path"])
        if not path.is_absolute() or not path.is_file():
            raise ValueError(f"Source tile unavailable: {path}")
        paths.append(path)
    _, warnings = catalog.add_inputs(dict.fromkeys(paths))
    try:
        tiles = plan_grid(job, catalog)
    except ValueError as error:
        if warnings:
            raise ValueError("\n".join([str(error), *warnings])) from error
        raise
    return [t.key for t in tiles]


class Workstation:
    def __init__(self, root, output):
        self.catalog = Catalog(root, [])
        self.output = output.resolve()
        self.token = secrets.token_urlsafe()
        self.picker_title = "ImageStitchToolkit · " + self.token[:8]
        self.lock = threading.Lock()
        self.picker_lock = threading.Lock()
        self.thumb_lock = threading.Lock()
        self.thumb_readers = TileReaders()
        self.state = {"status": "idle"}

    def manifest(self, keys):
        with self.catalog.catalog_lock:
            keys = list(keys)
            return dict(
                slides=[self.catalog.slides[k] for k in keys],
                locations={k: str(self.catalog.paths[k]) for k in keys},
            )

    def pick(self, mode, initial):
        if not self.picker_lock.acquire(blocking=False):
            raise ValueError("A workstation file picker is already open.")
        try:
            start = Path(initial or self.catalog.root).expanduser()
            if not start.is_dir():
                start = self.catalog.root
            return choose(mode, start, browser_title=self.picker_title)
        finally:
            self.picker_lock.release()

    @lru_cache(maxsize=256)
    def thumbnail(self, key, channel, size, window=None, color=None):
        info = self.catalog.slides[key]
        if channel < 0 or channel >= len(info["channels"]) or size not in (96, 512):
            raise ValueError("Invalid tile preview size or channel.")
        color = info["colors"][channel] if color is None else color
        if color not in PALETTE:
            raise ValueError("Invalid microscopy display colour.")
        tile = Tile(key, self.catalog.paths[key], info, 0, 0, 0, 0)
        with self.thumb_lock:
            reader = self.thumb_readers.get(tile)
            raw = reader.overview(None if info["rgb"] else channel, limit=size)
        buf = io.BytesIO()
        image = display_image(raw, window or contrast_window(raw))
        if not info["rgb"] and color != "#ffffff":
            image = ImageOps.colorize(image, "black", color)
        image.save(buf, "PNG")
        return buf.getvalue()

    @lru_cache(maxsize=12)
    def display_window(self, keys, channel):
        """Share a display scale across tiles. Sample a bounded number of small overviews."""
        first = self.catalog.slides[keys[0]]
        if first["rgb"] and first["dtype"] == "uint8":
            return None
        if not 0 <= channel < len(first["channels"]):
            raise ValueError("Invalid preview channel.")
        samples = []
        for i in np.linspace(0, len(keys) - 1, min(25, len(keys)), dtype=int):
            key = keys[i]
            tile = Tile(
                key, self.catalog.paths[key], self.catalog.slides[key], 0, 0, 0, 0
            )
            with self.thumb_lock:
                thumb = self.thumb_readers.get(tile).overview(
                    None if first["rgb"] else channel, limit=96
                )
                samples.append(thumb.ravel().copy())
        return contrast_window(np.concatenate(samples)[None, :])

    def run(self, job, output):
        plan_grid(job, self.catalog)
        if not output or not Path(output).expanduser().is_absolute():
            raise ValueError("Choose an absolute output folder.")
        with self.lock:
            if self.state["status"] == "running":
                raise ValueError("A stitch is already running on this workstation.")
            self.state = {
                "status": "running",
                "message": "Checking tile sources…",
                "progress": 0.0,
            }

        def report(message, progress):
            with self.lock:
                self.state.update(message=message, progress=progress)

        def worker():
            try:
                result = execute(job, self.catalog, output, report)
                state = dict(
                    status="complete",
                    message="Mosaic written",
                    progress=1,
                    result=result,
                )
            except Exception as error:
                state = dict(status="failed", message=str(error))
            with self.lock:
                self.state = state

        threading.Thread(target=worker, name="grid-stitch").start()
        return {"started": True}

    def post(self, endpoint, data):
        if endpoint == "/api/browse-folders":
            return browse_folders(data, self.catalog.root)
        if endpoint == "/api/storage-drives":
            return {"drives": facility_drives()}
        if endpoint == "/api/pick-folder":
            mode = data.get("purpose")
            if mode not in ("scanner", "tree", "output"):
                raise ValueError("Choose a folder type.")
            paths = self.pick(mode, data.get("directory"))
            return {"directory": paths[0] if paths else None}
        if endpoint == "/api/open-output-folder":
            open_output_folder(Path(data["directory"]))
            return {"opened": True}
        if endpoint in ("/api/add-slides", "/api/discover-slides"):
            paths = data.get("paths")
            if data.get("mode") == "files":
                paths = self.pick("files", self.catalog.root)
                if not paths:
                    return {"cancelled": True}
            if (
                not isinstance(paths, list)
                or not paths
                or not all(isinstance(p, str) and p.strip() for p in paths)
            ):
                raise ValueError("Enter one image or folder path per line.")
            scope = data.get("scope")
            if scope not in (None, "scanner", "tree"):
                raise ValueError("Unknown folder scan type.")
            if endpoint == "/api/discover-slides":
                files, warnings = discover_inputs(paths, scope=scope)
                return dict(
                    files=[
                        dict(path=str(p), imported=p in self.catalog.by_file)
                        for p in files
                    ],
                    warnings=warnings,
                )
            keys, warnings = self.catalog.add_inputs(paths, scope=scope)
            return dict(**self.manifest(keys), warnings=warnings)
        if endpoint == "/api/load":
            keys = load_sources(data, self.catalog)
            return dict(**self.manifest(keys), order=keys)
        if endpoint == "/api/preview":
            tiles = plan_grid(data, self.catalog)
            view = layout(tiles, [(t.x, t.y) for t in tiles])
            if "viewChannel" in data:
                view["window"] = self.display_window(
                    tuple(t.key for t in tiles), int(data["viewChannel"])
                )
            return view
        if endpoint == "/api/run":
            return self.run(data["job"], data["output"])
        raise KeyError("Unknown workstation request.")


class Handler(SimpleHTTPRequestHandler):
    def is_ui_asset(self):
        path = getattr(self, "path", "").partition("?")[0]
        return path == "/" or (
            path.count("/") == 1 and path.endswith((".html", ".js", ".css"))
        )

    def send_head(self):
        if self.is_ui_asset():
            # Old tabs can send a timestamp from a different edit in the same second.
            del self.headers["If-Modified-Since"]
        return super().send_head()

    def end_headers(self):
        if self.is_ui_asset():
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def reply(self, data, mime="application/json", code=200):
        body = (
            json.dumps(data, allow_nan=False).encode()
            if mime == "application/json"
            else data
        )
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Cache-Control",
            "no-store" if mime == "application/json" else "private, max-age=3600",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        return self.headers.get("Host") in {
            f"{host}:{self.server.server_port}" for host in ("127.0.0.1", "localhost")
        }

    def do_GET(self):
        if not self.local():
            return self.send_error(403)
        url = urlsplit(self.path)
        if not url.path.startswith("/api/"):
            return super().do_GET()
        ws = self.server.workstation
        try:
            if url.path == "/api/workspace":
                return self.reply(
                    dict(
                        **ws.manifest(ws.catalog.slides),
                        output=str(ws.output),
                        autoPyramidEdge=AUTO_PYRAMID_EDGE,
                        token=ws.token,
                        fileBrowser=True,
                        facilityStorage=sys.platform == "win32",
                        desktopFolderPicker="windows"
                        if sys.platform == "win32"
                        else "desktop",
                        folderPickerWindowTitle=ws.picker_title,
                    )
                )
            if url.path == "/api/status":
                with ws.lock:
                    state = ws.state.copy()
                return self.reply(state)
            if url.path == "/api/thumbnail":
                query = parse_qs(url.query)
                window = None
                if "window" in query:
                    low, high = map(float, query["window"][0].split(","))
                    if not np.isfinite([low, high]).all() or low >= high:
                        raise ValueError("Invalid preview display range.")
                    window = (low, high)
                return self.reply(
                    ws.thumbnail(
                        query["id"][0],
                        int(query.get("c", ["0"])[0]),
                        int(query.get("size", ["96"])[0]),
                        window,
                        query.get("color", [None])[0],
                    ),
                    "image/png",
                )
            return self.send_error(404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as error:
            self.reply({"error": str(error)}, code=400)

    def do_POST(self):
        ws = self.server.workstation
        if not self.local() or self.headers.get("X-Stitch-Session") != ws.token:
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8 * 1024**2:
                raise ValueError("Request must be between 1 byte and 8 MiB.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object.")
            self.reply(ws.post(urlsplit(self.path).path, data))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as error:
            self.reply({"error": str(error)}, code=400)

    def log_request(self, code="-", size="-"):
        if isinstance(code, int) and code >= 400:
            super().log_request(code, size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Start the local workstation")
    serve.add_argument("--port", type=int, default=0)
    serve.add_argument(
        "--open", action="store_true", help="Open the workstation in a browser"
    )
    serve.add_argument(
        "--root", type=Path, default=Path.home(), help="Folder picker starting location"
    )
    serve.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    run = commands.add_parser("run", help="Stitch a saved job")
    run.add_argument("job", type=Path)
    run.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if args.command == "run":
        job = json.loads(args.job.read_text(encoding="utf-8-sig"))
        catalog = Catalog(Path.cwd(), [])
        load_sources(job, catalog)
        result = execute(job, catalog, args.output.resolve())
        print(result["directory"])
        return
    ws = Workstation(args.root, args.output)
    with ThreadingHTTPServer(
        ("127.0.0.1", args.port), partial(Handler, directory=str(WEB))
    ) as server:
        server.workstation = ws
        url = f"http://127.0.0.1:{server.server_port}/"
        print(
            f"ImageStitchToolkit: {url}\nKeep this console open while stitching.",
            flush=True,
        )
        if args.open:
            webbrowser.open_new_tab(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            ws.thumb_readers.__exit__(None, None, None)


if __name__ == "__main__":
    main()
