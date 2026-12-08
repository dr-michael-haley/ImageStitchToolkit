import io
import json
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import numpy as np
import tifffile
from PIL import Image

from catalog import Catalog
from channel_colors import channel_colors
from mosaic_export import AUTO_PYRAMID_EDGE, level_sizes
from stitch import Handler, Workstation, load_sources
from stitching import SCHEMA, execute, grid_cells, plan_grid


class GridTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / "results"
        self.settings = dict(
            schema=SCHEMA,
            rows=2,
            cols=2,
            scan="snake-rows",
            corner="top-left",
            overlapX=25,
            overlapY=25,
            method="phase",
            fusion="linear",
            channel=0,
        )

    def catalog(self, files, **settings):
        catalog = Catalog(self.root, [])
        keys, warnings = catalog.add_inputs(files)
        self.assertEqual(warnings, [])
        job = dict(self.settings, **settings)
        job["tiles"] = [
            dict(path=str(catalog.paths[k]), series=catalog.slides[k]["series"])
            for k in keys
        ]
        return catalog, job

    def test_ui_assets_replace_previously_cached_versions(self):
        for name in ("index.html", "app.js", "stitch.css"):
            (self.root / name).write_bytes(b"current")
        handler = partial(Handler, directory=str(self.root))
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                client = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                self.addCleanup(client.close)
                for path in ("/", "/index.html", "/app.js?v=grid2", "/stitch.css"):
                    with self.subTest(path=path):
                        client.request("HEAD", path)
                        cached = client.getresponse()
                        modified = cached.getheader("Last-Modified")
                        cached.read()
                        self.assertIsNotNone(modified)
                        client.request("GET", path, headers={"If-Modified-Since": modified})
                        current = client.getresponse()
                        self.assertEqual(current.status, 200)
                        self.assertEqual(current.getheader("Cache-Control"), "no-store")
                        self.assertEqual(current.read(), b"current")
            finally:
                server.shutdown()
                worker.join()

    def test_image_file_picker_with_desktop_dialog_already_open(self):
        ws = Workstation(self.root, self.out)
        first = self.root / "tile 1.PNG"
        second = self.root / "tile 2.png"
        for path in (first, second):
            Image.new("L", (16, 16)).save(path)
        sub = self.root / "subfolder"
        sub.mkdir()
        (sub / "nested.ome.tif").touch()
        (self.root / "notes.txt").touch()
        with ws.picker_lock:
            listing = ws.post("/api/browse-folders", {"purpose": "files", "action": "initial"})
            self.assertEqual([f["path"] for f in listing["files"]], [str(first), str(second)])
            self.assertEqual([f["path"] for f in listing["folders"]], [str(sub)])
            self.assertEqual(ws.post("/api/browse-folders", {
                "purpose": "files", "directory": str(sub)
            })["files"][0]["name"], "nested.ome.tif")
            selection = {"mode": "paths", "paths": [str(second), str(first)]}
            found = ws.post("/api/discover-slides", selection)
            self.assertEqual([f["path"] for f in found["files"]], selection["paths"])
            self.assertEqual(ws.catalog.slides, {})
            imported = ws.post("/api/add-slides", selection)
            self.assertEqual(set(imported["locations"].values()), {str(first), str(second)})

    def test_scan_orders_and_corners(self):
        self.assertEqual(
            list(grid_cells(2, 3, "snake-rows", "top-left")),
            [(0, 0), (1, 0), (2, 0), (2, 1), (1, 1), (0, 1)],
        )
        self.assertEqual(
            list(grid_cells(2, 3, "snake-columns", "bottom-right")),
            [(2, 1), (2, 0), (1, 0), (1, 1), (0, 1), (0, 0)],
        )
        for scan in ("rows", "columns", "snake-rows", "snake-columns"):
            for corner in ("top-left", "top-right", "bottom-left", "bottom-right"):
                self.assertEqual(len(set(grid_cells(3, 4, scan, corner))), 12)

    def test_overview_selection_preserves_scan_slots_and_empty_pixels(self):
        paths = [self.root / f"tile{i}.png" for i in range(3)]
        for i, path in enumerate(paths):
            Image.new("L", (16, 16), 20 * (i + 1)).save(path)
        # A crop of the right two columns of a four-column snake, with one hole.
        catalog, job = self.catalog(paths, rows=3, cols=4, gridIndices=[2, 3, 5],
                                    overlapX=0, overlapY=0, method="grid")
        tiles = plan_grid(job, catalog)
        self.assertEqual([(t.col, t.row) for t in tiles], [(2, 0), (3, 0), (2, 1)])
        result = execute(job, catalog, self.out)
        directory = Path(result["directory"])
        pixels = tifffile.imread(directory / "mosaic.ome.tif")
        self.assertEqual(pixels.shape, (32, 32))
        self.assertEqual(pixels[8::16, 8::16].tolist(), [[20, 40], [60, 0]])
        saved = json.loads((directory / "job.json").read_text())
        self.assertEqual(saved["gridIndices"], [2, 3, 5])
        fresh = Catalog(self.root, [])
        self.assertEqual(load_sources(saved, fresh), [t.key for t in tiles])
        for bad in ([2, 3], [2, 2, 5], [2, 3, 12], [True, 3, 5]):
            with self.subTest(indices=bad), self.assertRaisesRegex(ValueError, "distinct position"):
                plan_grid(dict(job, gridIndices=bad), catalog)
        separated = dict(job, gridIndices=[0, 3, 9], method="phase")
        self.assertEqual(execute(separated, catalog, self.out)["pairs"], 0)

    def test_match_separate_files_and_reconstruct_16bit(self):
        # Genuine non-uniform offsets in both axes, plus uncovered boundary pixels.
        original = np.random.default_rng(32).integers(
            0, 65536, (340, 345), dtype=np.uint16
        )
        positions = [(2, 3), (147, 0), (150, 145), (0, 146)]
        paths, expected = [], np.zeros_like(original)
        for i, (x, y) in enumerate(positions):
            crop = original[y : y + 192, x : x + 192]
            path = self.root / f"tile{i}.png"
            Image.fromarray(crop).save(path)
            paths.append(path)
            expected[y : y + 192, x : x + 192] = crop
        catalog, job = self.catalog(paths)
        for method in ("phase", "ncc"):
            with self.subTest(method=method):
                result = execute(dict(job, method=method), catalog, self.out)
                directory = Path(result["directory"])
                self.assertEqual(result["accepted"], 4)
                self.assertEqual(
                    [
                        (p["x"], p["y"])
                        for p in json.loads((directory / "positions.json").read_text())[
                            "tiles"
                        ]
                    ],
                    positions,
                )
                np.testing.assert_array_equal(
                    tifffile.imread(directory / "mosaic.ome.tif"), expected[:338, :342]
                )

    def test_multiseries_stage_preview_and_save_load(self):
        path = self.root / "tiles.ome.tif"
        with tifffile.TiffWriter(path, ome=True) as writer:
            for i, (x, y) in enumerate([(100, 100), (108, 100), (108, 92)]):
                img = np.full((2, 20, 20), 1000 + i, np.uint16)
                img[1] += 5000
                writer.write(
                    img,
                    photometric="minisblack",
                    metadata={
                        "axes": "CYX",
                        "PhysicalSizeX": 0.5,
                        "PhysicalSizeY": 0.5,
                        "Channel": {"Name": ["DAPI", "Cy3"]},
                        "Plane": {
                            "PositionX": [x, x],
                            "PositionY": [y, y],
                            "PositionXUnit": ["µm"] * 2,
                            "PositionYUnit": ["µm"] * 2,
                        },
                    },
                )
        catalog, job = self.catalog(
            [path], placement="stage", invertX=True, invertY=True, method="grid"
        )
        ws = Workstation(self.root, self.out)
        ws.catalog = catalog
        with (
            patch("stitching.register", side_effect=AssertionError),
            patch("stitching.fused_blocks", side_effect=AssertionError),
        ):
            view = ws.post("/api/preview", job)
        self.assertEqual((view["width"], view["height"]), (36, 36))
        self.assertEqual(
            [(v["x"], v["y"]) for v in view["tiles"]], [(16, 0), (0, 0), (0, 16)]
        )
        self.assertFalse(self.out.exists())
        fresh = Catalog(self.root, [])
        load_sources(json.loads(json.dumps(job)), fresh)
        result = execute(job, fresh, self.out)
        with tifffile.TiffFile(Path(result["directory"]) / "mosaic.ome.tif") as tif:
            arr = tif.asarray()
            self.assertEqual(arr.shape, (2, 36, 36))
            self.assertEqual(arr.dtype, np.uint16)
            self.assertEqual(arr[:, 33, 5].tolist(), [1002, 6002])
            self.assertEqual(arr[:, 30, 30].tolist(), [0, 0])
            self.assertIn('PhysicalSizeX="0.5"', tif.ome_metadata)
            self.assertIn('Name="Cy3"', tif.ome_metadata)

    def test_fusions_handle_negative_intensity(self):
        paths = []
        for i, level in enumerate((-8, -4)):
            path = self.root / f"{i}.tif"
            tifffile.imwrite(path, np.full((32, 32), level, np.int16))
            paths.append(path)
        catalog, job = self.catalog(paths, rows=1, cols=2, overlapX=50, method="grid")
        for fusion, value in (
            ("linear", -7),
            ("average", -6),
            ("maximum", -4),
            ("overwrite", -4),
        ):
            result = execute(dict(job, fusion=fusion), catalog, self.out)
            data = tifffile.imread(Path(result["directory"]) / "mosaic.ome.tif")
            self.assertEqual((data[16, 4], data[16, 19], data[16, 40]), (-8, value, -4))
        with self.assertRaisesRegex(ValueError, "0 of 1"):
            execute(dict(job, method="phase"), catalog, self.out)

    def test_stage_only_tile_is_reported_and_preview_uses_one_display_range(self):
        src = np.random.default_rng(81).integers(
            200, 60000, (128, 224), dtype=np.uint16
        )
        path = self.root / "partial.ome.tif"
        with tifffile.TiffWriter(path, ome=True) as writer:
            for index, plane in enumerate(
                (src[:, :128], src[:, 96:], np.zeros((128, 128), np.uint16))
            ):
                writer.write(
                    plane,
                    tile=(32, 32),
                    compression="deflate",
                    metadata={
                        "axes": "YX",
                        "PhysicalSizeX": 1.0,
                        "PhysicalSizeY": 1.0,
                        "Plane": {"PositionX": [96.0 * index], "PositionY": [0.0]},
                    },
                )
        catalog, job = self.catalog(
            [path], placement="stage", invertX=False, invertY=False
        )
        ws = Workstation(self.root, self.out)
        ws.catalog = catalog
        self.addCleanup(ws.thumb_readers.__exit__, None, None, None)
        view = ws.post("/api/preview", dict(job, viewChannel=0))
        self.assertEqual(view["window"][0], 0)
        self.assertGreater(view["window"][1], 30000)
        self.assertFalse(self.out.exists())
        result = execute(job, catalog, self.out)
        self.assertEqual((result["accepted"], result["stageOnly"]), (1, 1))
        record = json.loads((Path(result["directory"]) / "positions.json").read_text())
        self.assertEqual(record["stageOnlyTiles"], [2])
        self.assertEqual(record["tiles"][2]["x"], 192)

    def test_rgb_and_validation_and_partial_cleanup(self):
        path = self.root / "rgb.png"
        pixels = np.random.default_rng(8).integers(0, 256, (79, 321, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(path)
        catalog, job = self.catalog([path], rows=1, cols=1)
        result = execute(job, catalog, self.out)
        np.testing.assert_array_equal(
            tifffile.imread(Path(result["directory"]) / "mosaic.ome.tif"), pixels
        )
        for changes in (
            dict(cols=2),
            dict(overlapX=100),
            dict(channel=-1),
            dict(placement="stage"),
        ):
            with self.assertRaises(ValueError):
                plan_grid(dict(job, **changes), catalog)
        with (
            patch("tifffile.TiffWriter.write", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            execute(job, catalog, self.out)
        self.assertEqual(list(self.out.iterdir()), [Path(result["directory"])])

    def test_pyramid_policy_and_odd_sized_multichannel_export(self):
        threshold = AUTO_PYRAMID_EDGE
        self.assertEqual(level_sizes(threshold - 1, 30, "auto"), [(threshold - 1, 30)])
        self.assertGreater(len(level_sizes(31, threshold, "auto")), 1)
        self.assertEqual(level_sizes(threshold, 30, "never"), [(threshold, 30)])
        self.assertEqual(level_sizes(25, 27, "always"), [(25, 27), (13, 14)])
        self.assertEqual(level_sizes(1, 1, "always"), [(1, 1)])
        path = self.root / "fluorescence.ome.tif"
        rng = np.random.default_rng(23)
        data = rng.integers(0, 65535, (3, 259, 515), dtype=np.uint16)
        names = ["Cy3", "Nuclear stain", "Cy5"]
        tifffile.imwrite(
            path,
            data,
            photometric="minisblack",
            metadata={
                "axes": "CYX",
                "PhysicalSizeX": 0.4,
                "PhysicalSizeY": 0.6,
                "Channel": {
                    "Name": names,
                    "Fluor": ["Cy3", "DAPI", "Cy5"],
                    "Color": [-1, -1, -1],
                },
            },
        )
        catalog, job = self.catalog([path], rows=1, cols=1, pyramid="always")
        info = next(iter(catalog.slides.values()))
        self.assertEqual(info["colors"], ["#ff0000", "#0000ff", "#ff00ff"])
        ws = Workstation(self.root, self.out)
        ws.catalog = catalog
        self.addCleanup(ws.thumb_readers.__exit__, None, None, None)
        for c, mask in enumerate(((1, 0, 0), (0, 0, 1), (1, 0, 1))):
            with Image.open(io.BytesIO(ws.thumbnail(info["id"], c, 96))) as thumb:
                observed = np.asarray(thumb).max(axis=(0, 1)) > 0
                np.testing.assert_array_equal(observed, mask)
        result = execute(job, catalog, self.out)
        self.assertEqual(result["levels"], 3)
        with tifffile.TiffFile(Path(result["directory"]) / "mosaic.ome.tif") as tif:
            self.assertEqual(len(tif.series), 1)
            self.assertEqual(len(tif.pages), 3)
            for page in tif.pages:
                self.assertEqual(len(page.subifds), 2)
            pixels = ET.fromstring(tif.ome_metadata).find("{*}Image/{*}Pixels")
            channels = pixels.findall("{*}Channel")
            self.assertEqual([c.get("Name") for c in channels], names)
            rgba = [f"{int(c.get('Color')) & 0xFFFFFFFF:08x}" for c in channels]
            self.assertEqual(rgba, ["ff0000ff", "0000ffff", "ff00ffff"])
            expected = data
            for level, series in enumerate(tif.series[0].levels):
                if level:
                    self.assertTrue(series.pages[0].is_reduced)
                    _, h, w = expected.shape
                    padded = np.pad(
                        expected, ((0, 0), (0, h % 2), (0, w % 2)), mode="edge"
                    )
                    expected = np.rint(
                        (
                            padded[:, ::2, ::2].astype(float)
                            + padded[:, 1::2, ::2]
                            + padded[:, ::2, 1::2]
                            + padded[:, 1::2, 1::2]
                        )
                        / 4
                    ).astype(data.dtype)
                np.testing.assert_array_equal(series.asarray(), expected)
                for tag, mpp in (("XResolution", 0.4), ("YResolution", 0.6)):
                    a, b = series.pages[0].tags[tag].value
                    self.assertAlmostEqual(a / b, 10000 / (mpp * 2**level), places=3)
        with self.assertRaisesRegex(ValueError, "resolution pyramid"):
            plan_grid(dict(job, pyramid="invalid"), catalog)

    def test_automatic_rgb_pyramid_and_lut_fallback(self):
        # A wide strip crosses the auto threshold without a large test fixture.
        path = self.root / "strip.png"
        rgb = np.random.default_rng(12).integers(
            0, 255, (17, AUTO_PYRAMID_EDGE, 3), np.uint8
        )
        Image.fromarray(rgb).save(path)
        catalog, job = self.catalog([path], rows=1, cols=1)
        for settings in ({}, {"pyramid": "never"}):
            result = execute(dict(job, **settings), catalog, self.out)
            with tifffile.TiffFile(Path(result["directory"]) / "mosaic.ome.tif") as tif:
                series = tif.series[0]
                self.assertEqual(series.axes, "YXS")
                self.assertEqual(len(series.levels), 1 if settings else 5)
                np.testing.assert_array_equal(series.asarray(), rgb)
                if not settings:
                    np.testing.assert_equal(
                        series.levels[1].asarray()[0, 0],
                        np.rint(rgb[:2, :2].mean(axis=(0, 1))).astype(np.uint8),
                    )
        self.assertEqual(channel_colors(["Intensity"], None, None), ["#ffffff"])
        colors = channel_colors(
            ["Unknown", "CD3-AF488", "Marker", "Hoechst 33342"],
            None,
            [None, None, "#008080", None],
        )
        self.assertEqual(colors, ["#ff0000", "#00ff00", "#00ffff", "#0000ff"])


if __name__ == "__main__":
    unittest.main()
