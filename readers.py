"""2D region readers shared by the landmark viewer and the export worker."""

import base64
import io
import math
import os
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

import numpy as np
from PIL import Image

from channel_colors import channel_colors


def fit_size(width, height, limit):
    scale = min(1, limit / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def crop_level_size(slide, level):
    """Size of the crop at native level sampling, rounded to the nearest pixel."""
    return tuple(
        max(1, (2 * length * n + full) // (2 * full))
        for length, n, full in zip(
            (slide["width"], slide["height"]),
            slide["levels"][level],
            slide["levels"][0],
        )
    )


def resize(array, size):
    if array.shape[:2] == size[::-1]:
        return array
    if array.ndim == 3 and array.dtype != np.uint8:
        return np.stack(
            [resize(plane, size) for plane in array.transpose(2, 0, 1)], axis=-1
        )
    if array.dtype.kind == "i":
        return np.asarray(
            Image.fromarray(array.astype(np.float32)).resize(
                size, Image.Resampling.BILINEAR
            )
        )
    return np.asarray(Image.fromarray(array).resize(size, Image.Resampling.BILINEAR))


class Slide:
    origin = (0, 0)
    mpp = (None, None)
    rgb = False
    colors = None

    @property
    def level_dimensions(self):
        return [(self.width, self.height)]

    def level_spacing(self, level):
        w, h = self.level_dimensions[level]
        return self.width / w, self.height / h

    def read_native(self, level, rect, channel):
        if level != 0:
            raise ValueError("Unknown source level")
        return self.read(rect, rect[2:], channel)

    def read_detail(self, rect, size, channel, level, *, exact=False):
        """Level-zero field of view, with a selected finest native detail level."""
        if level is None:
            return self.read(rect, size, channel)
        dims = self.level_dimensions
        if type(level) is not int or not 0 <= level < len(dims):
            raise ValueError("Unknown source level")
        x, y, w, h = rect
        if not exact:
            nw, nh = dims[min(level + 1, len(dims) - 1)]
            if w * nw >= size[0] * self.width and h * nh >= size[1] * self.height:
                return self.read(rect, size, channel)
        if not exact and level == 0:
            return self.read(rect, size, channel)
        lw, lh = dims[level]
        dx, dy = self.level_spacing(level)
        sx, sy = 1 / dx, 1 / dy
        left, top = math.floor(x * sx), math.floor(y * sy)
        right, bottom = (
            min(lw, math.ceil((x + w) * sx)),
            min(lh, math.ceil((y + h) * sy)),
        )
        block = self.read_native(
            level, (left, top, right - left, bottom - top), channel
        )
        # Preserve the fractional crop origin on the native pixel grid.
        box = (
            max(0.0, x * sx - left),
            max(0.0, y * sy - top),
            min(block.shape[1], (x + w) * sx - left),
            min(block.shape[0], (y + h) * sy - top),
        )
        if block.shape[:2] == size[::-1] and box == (0, 0, size[0], size[1]):
            return block

        def plane(a):
            # Pillow resizes float planes without clipping signed or 16-bit values.
            values = np.asarray(
                Image.fromarray(a.astype(np.float32)).resize(
                    size, Image.Resampling.BILINEAR, box=box
                )
            )
            return (np.rint(values) if a.dtype.kind in "iu" else values).astype(a.dtype)

        return (
            plane(block)
            if block.ndim == 2
            else np.stack([plane(a) for a in block.transpose(2, 0, 1)], axis=-1)
        )

    def overview(self, channel, limit=1400):
        size = fit_size(self.width, self.height, limit)
        return self.read((0, 0, self.width, self.height), size, channel)

    def close(self):
        pass


class CroppedSlide(Slide):
    """A zero-based, bounded view over a reader's level-zero coordinate system."""

    def __init__(self, source, box, detail=None):
        self.source = source
        self.x, self.y, self.width, self.height = box
        self.rgb, self.dtype, self.names = source.rgb, source.dtype, source.names
        self.title, self.mpp = source.title, source.mpp
        self.colors = getattr(source, "colors", None)
        self.detail = detail

    def read(self, rect, size, channel):
        x, y, w, h = rect
        if min(x, y) < 0 or min(w, h) <= 0 or x + w > self.width or y + h > self.height:
            raise ValueError("Requested pixels outside the selected box")
        return self.source.read_detail(
            (self.x + x, self.y + y, w, h), size, channel, self.detail
        )


class Mirax(Slide):
    rgb = True
    dtype = np.dtype("uint8")
    names: ClassVar[list[str]] = ["Red", "Green", "Blue"]

    def __init__(self, path, index):
        import openslide

        if index != 0:
            raise ValueError("MRXS has one main scan")
        self.slide = openslide.OpenSlide(path)
        props = self.slide.properties
        self.width, self.height = (
            int(props.get("openslide.bounds-" + key, default))
            for key, default in zip(("width", "height"), self.slide.dimensions)
        )
        self.origin = tuple(
            int(props.get("openslide.bounds-" + axis, 0)) for axis in "xy"
        )
        self.mpp = tuple(
            float(props.get("openslide.mpp-" + axis, 0)) or None for axis in "xy"
        )
        self.background = props.get("openslide.background-color", "ffffff")
        self.objective = float(props.get("openslide.objective-power", 0)) or None
        self.title = path.name
        if (
            props.get("mirax.GENERAL.SLIDE_TYPE", "").upper()
            == "SLIDE_TYPE_FLUORESCENCE"
        ):
            try:
                self.names, self.bands, self.colors = mirax_filters(props)
            except (ValueError, KeyError):
                self.slide.close()
                raise
            self.rgb = False
            self.background = "000000"

    def read(self, rect, size, channel):
        x, y, w, h = rect
        level = self.slide.get_best_level_for_downsample(min(w / size[0], h / size[1]))
        scale = self.slide.level_downsamples[level]
        array = self._region(
            level, (x, y), (math.ceil(w / scale), math.ceil(h / scale)), channel
        )
        return resize(array, size)

    @property
    def level_dimensions(self):
        return [
            (math.ceil(self.width / s), math.ceil(self.height / s))
            for s in self.slide.level_downsamples
        ]

    def read_native(self, level, rect, channel):
        x, y, w, h = rect
        scale = self.slide.level_downsamples[level]
        return self._region(
            level, (round(x * scale), round(y * scale)), (w, h), channel
        )

    def _region(self, level, location, size, channel):
        region = self.slide.read_region(
            tuple(o + i for o, i in zip(self.origin, location)), level, size
        )
        background = Image.new("RGB", region.size, "#" + self.background)
        background.paste(region, mask=region.getchannel("A"))
        array = np.asarray(background)
        if self.rgb:
            return array if channel is None else array[:, :, channel]
        return array[:, :, self.bands[channel]]

    def level_spacing(self, level):
        return (self.slide.level_downsamples[level],) * 2

    def close(self):
        self.slide.close()


def mirax_filters(props):
    """Map the named filters of a single packed MIRAX leaf to OpenSlide RGB."""
    prefix = "mirax.HIERARCHICAL."
    layers = range(int(props.get(prefix + "HIER_COUNT", 0)))
    layer = next(
        (
            n
            for n in layers
            if props.get(f"{prefix}HIER_{n}_NAME", "").lower() == "slide filter level"
        ),
        None,
    )
    bits = int(props.get("mirax.GENERAL.VIMSLIDE_SLIDE_BITDEPTH", 8))
    if layer is None or bits != 8:
        raise ValueError(
            "This fluorescence MRXS needs a channel-preserving OME-TIFF conversion (unknown filter layout or non-8-bit acquisition)."
        )
    names, bands, colors, groups = [], [], [], set()
    key = f"{prefix}HIER_{layer}"
    for i in range(int(props[key + "_COUNT"])):
        section = "mirax." + props[f"{key}_VAL_{i}_SECTION"] + "."
        groups.add(props.get(section + "DATA_IN_THIS_FILTER_LEVEL"))
        channel_number = props.get(section + "STORING_CHANNEL_NUMBER")
        if channel_number not in ("0", "1", "2"):
            raise ValueError(
                "Unknown fluorescence storage channel. Open a channel-preserving OME-TIFF exported from the scanner."
            )
        band = 2 - int(channel_number)
        if band not in (0, 1, 2) or band in bands or len(groups) > 1:
            raise ValueError(
                "This fluorescence MRXS stores filters in multiple image groups. Open a multichannel OME-TIFF exported from the scanner."
            )
        bands.append(band)
        names.append(props.get(section + "FILTER_NAME") or f"Filter {i + 1}")
        color = [int(props.get(section + "COLOR_" + c, 0)) for c in "RGB"]
        colors.append(
            "#" + bytes(color).hex()
            if any(color) and all(0 <= v <= 255 for v in color)
            else None
        )
    if not bands or (None in groups and len(bands) > 1):
        raise ValueError(
            "Fluorescence storage groups are missing from the MRXS metadata."
        )
    return names, bands, colors


class Olympus(Slide):
    def __init__(self, path, index):
        import slideio

        self.slide = slideio.open_slide(str(path), "VSI")
        self.scene = self.slide.get_scene(index)
        scene = self.scene
        self.objective = scene.magnification if scene.magnification > 0 else None
        if scene.num_z_slices != 1 or scene.num_t_frames != 1:
            raise ValueError(
                "This scene contains multiple Z or time planes. Supply a 2D scene."
            )
        self.origin, (self.width, self.height) = scene.rect[:2], scene.rect[2:]
        self.mpp = tuple(
            value * 1e6 if value > 0 else None for value in scene.resolution
        )
        self.names = [
            scene.get_channel_name(i) or f"Channel {i + 1}"
            for i in range(scene.num_channels)
        ]
        types = {
            np.dtype(scene.get_channel_data_type(i)) for i in range(scene.num_channels)
        }
        if len(types) != 1:
            raise ValueError("This scene has mixed channel data types.")
        self.dtype = types.pop()
        self.title = f"{path.name} · {scene.name or f'Scene {index + 1}'}"

    @property
    def level_dimensions(self):
        sizes = [
            self.scene.get_zoom_level_info(i).size
            for i in range(self.scene.num_zoom_levels)
        ]
        return [(size.width, size.height) for size in sizes] or [
            (self.width, self.height)
        ]

    def read_native(self, level, rect, channel):
        return self.scene.read_block_from_level(level, rect, channel_indices=[channel])

    def read(self, rect, size, channel):
        # SlideIO takes scene-relative coordinates, even for a scene with a slide offset.
        return self.scene.read_block(rect, size=size, channel_indices=[channel])

    def close(self):
        self.scene = self.slide = None


class OmeTiff(Slide):
    def __init__(self, path, index, *, container=None, images=None):
        import tifffile
        import zarr

        self.file = container if container is not None else tifffile.TiffFile(path)
        self.owns_file = container is None
        self.stores = []
        self.planes = {}
        try:
            series = self.file.series[index]
            self.series = series
            if any(page is None for page in series.pages):
                raise ValueError(
                    "Missing TIFF plane(s). This incomplete tile was skipped."
                )
            self.axes = series.axes
            shape = dict(zip(self.axes, series.shape))
            if (
                not {"Y", "X"} <= shape.keys()
                or any(shape[a] != 1 for a in self.axes if a not in "YXCS")
                or (shape.get("S", 1) > 1 and shape.get("C", 1) > 1)
            ):
                raise ValueError(
                    f"Expected a 2D image with channels, got {self.axes} {series.shape}."
                )
            self.width, self.height = shape["X"], shape["Y"]
            self.dtype = series.dtype
            self.rgb = shape.get("S") == 3 and series.pages[0].photometric.name == "RGB"
            count = max(shape.get("C", 1), shape.get("S", 1))
            self.names = (
                ["Red", "Green", "Blue"]
                if self.rgb
                else [f"Channel {i + 1}" for i in range(count)]
            )
            self.title = (
                path.name
                if len(self.file.series) == 1
                else f"{path.name} · {series.name or index + 1}"
            )
            if images is not None or self.file.ome_metadata:
                ome = None
                if images is None:
                    ome = ET.fromstring(self.file.ome_metadata)
                    images = ome.findall("{*}Image")
                image = images[index]
                settings = image.find("{*}ObjectiveSettings")
                if settings is not None:
                    if ome is None:
                        ome = ET.fromstring(self.file.ome_metadata)
                    objective = next(
                        (
                            el
                            for el in ome.findall(".//{*}Objective")
                            if el.get("ID") == settings.get("ID")
                        ),
                        None,
                    )
                    if objective is not None:
                        self.objective = (
                            float(objective.get("NominalMagnification") or 0) or None
                        )
                pixels = image.find("{*}Pixels")
                units = {"µm": 1, "um": 1, "nm": 0.001, "mm": 1000, "m": 1e6}

                def spacing(axis):
                    key = "PhysicalSize" + axis
                    unit = units.get(pixels.get(key + "Unit", "µm"))
                    return (
                        float(pixels.get(key)) * unit
                        if unit and pixels.get(key)
                        else None
                    )

                self.mpp = tuple(spacing(axis) for axis in "XY")
                # Some acquisition software omits Plane position units. Keep the
                # assumption visible to the operator when interpreting these as µm.
                plane = pixels.find("{*}Plane")
                if plane is not None and all(
                    plane.get("Position" + a) is not None for a in "XY"
                ):
                    stage = []
                    for axis in "XY":
                        key = "Position" + axis
                        unit = units.get(plane.get(key + "Unit", "µm"))
                        if unit is not None:
                            stage.append(float(plane.get(key)) * unit)
                    if (
                        len(stage) == 2
                        and all(math.isfinite(v) for v in stage)
                        and all(self.mpp)
                    ):
                        self.stage_um = stage
                        self.assumed_stage_units = any(
                            plane.get("Position" + a + "Unit") is None for a in "XY"
                        )
                channels = pixels.findall("{*}Channel")
                if len(channels) == count and not self.rgb:
                    self.fluors = [ch.get("Fluor") for ch in channels]
                    self.names = [
                        ch.get("Name") or self.fluors[i] or self.names[i]
                        for i, ch in enumerate(channels)
                    ]
                    self.colors = [
                        f"#{(int(ch.get('Color')) & 0xFFFFFFFF) >> 8:06x}"
                        if ch.get("Color") is not None
                        else None
                        for ch in channels
                    ]
            elif series.pages[0].resolutionunit in (2, 3):
                unit = 25400 if series.pages[0].resolutionunit == 2 else 10000
                self.mpp = tuple(
                    unit / density if density else None
                    for density in series.pages[0].resolution
                )
            elif (self.file.imagej_metadata or {}).get("unit", "").lower() in (
                "micron",
                "microns",
                "um",
                "µm",
            ):
                self.mpp = tuple(
                    1 / d if d else None for d in series.pages[0].resolution
                )
                self.imagej_spacing = True
            self.levels = []
            # One uncompressed, contiguous plane per channel is common in
            # microscope OME acquisitions. Slice its memory map directly.
            self.mapped = (
                len(series.levels) == 1
                and self.axes in ("YX", "CYX", "YXS")
                and len(series.pages) == shape.get("C", 1)
                and all(
                    page.is_memmappable
                    and len(page.shape) == (3 if self.axes == "YXS" else 2)
                    for page in series.pages
                )
            )
            if self.mapped:
                return
            for level in series.levels:
                store = level.aszarr(level=0)
                self.stores.append(store)
                self.levels.append(zarr.open_array(store, mode="r"))
        except BaseException:
            self.close()
            raise

    @property
    def level_dimensions(self):
        if self.mapped:
            return [(self.width, self.height)]
        return [
            (a.shape[self.axes.index("X")], a.shape[self.axes.index("Y")])
            for a in self.levels
        ]

    def read_native(self, level, rect, channel):
        x, y, w, h = rect
        if self.mapped:
            if level != 0:
                raise ValueError("Unknown source level")
            index = (channel or 0) if self.axes == "CYX" else 0
            if index not in self.planes:
                self.planes[index] = self.series.pages[index].asarray(out="memmap")
            block = self.planes[index][y : y + h, x : x + w]
            if self.axes == "YXS" and (channel is not None or not self.rgb):
                block = block[..., channel or 0]
            return block
        idx = {
            "X": slice(x, x + w),
            "Y": slice(y, y + h),
            "C": channel or 0,
            "S": slice(None) if self.rgb and channel is None else channel or 0,
        }
        array = self.levels[level]
        keys = tuple(idx.get(a, 0) for a in self.axes)
        axes = [a for a, k in zip(self.axes, keys) if isinstance(k, slice)]
        return np.asarray(array[keys]).transpose(
            [axes.index(a) for a in ("YXS" if "S" in axes else "YX")]
        )

    def read(self, rect, size, channel):
        x, y, w, h = rect
        if self.mapped:
            block = self.read_native(0, rect, channel)
            # Decimate huge fields before interpolation for bounded thumbnail memory.
            stride = max(1, min(w // size[0], h // size[1]) // 2)
            return resize(block[::stride, ::stride], size)
        ax, ay = self.axes.index("X"), self.axes.index("Y")
        level = self.levels[0]
        for candidate in self.levels[1:]:
            if (
                candidate.shape[ax] * w / self.width >= size[0]
                and candidate.shape[ay] * h / self.height >= size[1]
            ):
                level = candidate
        bounds = {}
        for axis, start, length, full, index in (
            ("X", x, w, self.width, ax),
            ("Y", y, h, self.height, ay),
        ):
            scale = level.shape[index] / full
            bounds[axis] = slice(
                math.floor(start * scale), math.ceil((start + length) * scale)
            )
        bounds.update(
            C=channel or 0,
            S=slice(None) if self.rgb and channel is None else channel or 0,
        )
        idx = tuple(
            bounds.get(a, 0) if level.shape[i] > 1 or a in "XY" else 0
            for i, a in enumerate(self.axes)
        )
        remaining = "".join(
            a for a, key in zip(self.axes, idx) if isinstance(key, slice)
        )
        # Bound the decoded region even with a single-level or shallow input.
        if (bounds["X"].stop - bounds["X"].start) * (
            bounds["Y"].stop - bounds["Y"].start
        ) > max(4_194_304, size[0] * size[1] * 4):
            result_shape = (
                (size[1], size[0], 3) if channel is None and self.rgb else size[::-1]
            )
            result = np.empty(result_shape, self.dtype)
            for oy in range(0, size[1], 32):
                for ox in range(0, size[0], 32):
                    nx, ny = min(32, size[0] - ox), min(32, size[1] - oy)
                    # One representative native sample per display pixel for very coarse previews.
                    xs = np.minimum(
                        x + (np.arange(ox, ox + nx) + 0.5) * w / size[0], self.width - 1
                    )
                    ys = np.minimum(
                        y + (np.arange(oy, oy + ny) + 0.5) * h / size[1],
                        self.height - 1,
                    )
                    sample = list(idx)
                    sample[ax] = (xs * level.shape[ax] / self.width).astype(int)
                    sample[ay] = (ys * level.shape[ay] / self.height).astype(int)
                    block = level.oindex[tuple(sample)]
                    result[oy : oy + ny, ox : ox + nx] = block.transpose(
                        [
                            remaining.index(a)
                            for a in ("YXS" if block.ndim == 3 else "YX")
                        ]
                    )
            return result
        block = np.asarray(level[idx])
        return resize(
            block.transpose(
                [remaining.index(a) for a in ("YXS" if block.ndim == 3 else "YX")]
            ),
            size,
        )

    def close(self):
        self.planes.clear()
        for store in self.stores:
            store.close()
        if self.owns_file:
            self.file.close()


class Raster(Slide):
    """Single-resolution microscope images, decoded by Pillow."""

    def __init__(self, path, index):
        self.image = Image.open(path)
        try:
            if index or getattr(self.image, "n_frames", 1) != 1:
                raise ValueError("Choose a single-frame image")
            if self.image.mode not in ("L", "I;16", "I;16B", "RGB", "RGBA", "LA"):
                raise ValueError(
                    f"Unsupported PNG/JPEG colour mode {self.image.mode}. Supply grayscale or RGB."
                )
            if self.image.format == "PNG" and len(self.image.getbands()) > 1:
                with path.open("rb") as stream:
                    if stream.read(25)[24] == 16:
                        raise ValueError(
                            "For 16-bit multichannel PNGs, supply a 16-bit TIFF to preserve all channel values."
                        )
            self.width, self.height = self.image.size
            self.title = path.name
            self.rgb = self.image.mode == "RGB"
            self.dtype = np.dtype(
                "uint16" if self.image.mode.startswith("I;16") else "uint8"
            )
            self.names = (
                list(self.image.getbands())
                if self.image.mode.endswith("A")
                else ["Red", "Green", "Blue"]
                if self.rgb
                else ["Intensity"]
            )
        except BaseException:
            self.image.close()
            raise

    def read(self, rect, size, channel):
        x, y, w, h = rect
        block = self.image.crop((x, y, x + w, y + h))
        if len(self.names) > 1 and channel is not None:
            block = block.getchannel(channel)
        return resize(np.asarray(block).astype(self.dtype, copy=False), size)

    def close(self):
        self.image.close()


RASTER_SUFFIXES = (".png", ".jpg", ".jpeg")
IMAGE_SUFFIXES = (".vsi", ".mrxs", ".tif", ".tiff", *RASTER_SUFFIXES)


def scanner_companion_markers(folder):
    """Resolve a selected MRXS or VSI data directory back to its marker."""
    names = {folder.name.casefold() + ".mrxs"}
    if folder.name.startswith("_") and folder.name.endswith("_"):
        names.add(folder.name[1:-1].casefold() + ".vsi")
    return sorted(
        p for p in folder.parent.iterdir() if p.name.casefold() in names and p.is_file()
    )


def discover(root, *, scope=None, onerror=None):
    if scope in ("scanner", "tree"):
        owners = scanner_companion_markers(root)
        if owners:
            yield from owners
            return
    if scope == "scanner":
        yield from sorted(
            p
            for p in root.iterdir()
            if p.suffix.lower() in (".mrxs", ".vsi") and p.is_file()
        )
        return
    for folder, dirs, files in os.walk(root, onerror=onerror):
        if scope != "tree" and "job.json" in files and "results.json" in files:
            dirs.clear()
            continue
        markers = {
            Path(f).stem.casefold() for f in files if f.lower().endswith(".mrxs")
        }
        markers.update(
            "_" + Path(f).stem.casefold() + "_"
            for f in files
            if f.lower().endswith(".vsi")
        )
        dirs[:] = sorted(
            d
            for d in dirs
            if (scope == "tree" or not d.startswith("."))
            and d.casefold() not in markers
            and not Path(folder, d).is_junction()
        )
        for name in sorted(files):
            if name.lower().endswith(IMAGE_SUFFIXES):
                yield Path(folder, name)


def series_count(path):
    if path.suffix.lower() in RASTER_SUFFIXES:
        return 1
    if path.suffix.lower() == ".vsi":
        import slideio

        try:
            count = slideio.open_slide(str(path), "VSI").num_scenes
            if count:
                return count
            raise ValueError("No main image scenes found")
        except Exception as error:
            raise ValueError(
                f"Could not read VSI scenes. Keep the original _{path.stem}_ companion folder beside the .vsi file. {error}"
            ) from error
    if path.suffix.lower() == ".mrxs":
        if not path.with_suffix("").is_dir():
            raise ValueError(
                f"Keep the original {path.stem} companion folder beside the .mrxs file."
            )
        return 1
    import tifffile

    with tifffile.TiffFile(path) as tif:
        return len(tif.series)


def open_slide(path, index, **options):
    reader = {
        ".mrxs": Mirax,
        ".vsi": Olympus,
        **dict.fromkeys(RASTER_SUFFIXES, Raster),
    }.get(path.suffix.lower(), OmeTiff)(path, index, **options)
    if reader.dtype.name not in (
        "uint8",
        "uint16",
        "int8",
        "int16",
        "int32",
        "float32",
        "float64",
    ):
        reader.close()
        raise ValueError(f"Unsupported pixel type {reader.dtype}")
    return reader


@contextmanager
def source_file(path):
    """Share TIFF directories and OME metadata when opening multiple tile series."""
    if path.suffix.lower() not in (".tif", ".tiff"):
        yield series_count(path), {}
        return
    import tifffile

    with tifffile.TiffFile(path) as container:
        images = (
            ET.fromstring(container.ome_metadata).findall("{*}Image")
            if container.ome_metadata
            else None
        )
        yield len(container.series), dict(container=container, images=images)


def descriptor(slide, path, root, index):
    relative = path.relative_to(root).as_posix()
    return {
        "id": f"{relative}#{index}",
        "path": relative,
        "series": index,
        "title": slide.title,
        "width": slide.width,
        "height": slide.height,
        "levels": [list(size) for size in slide.level_dimensions],
        "origin": list(slide.origin),
        "mpp": list(slide.mpp),
        **(
            {"stageUm": slide.stage_um, "assumedStageUnits": slide.assumed_stage_units}
            if hasattr(slide, "stage_um")
            else {}
        ),
        **({"imagejSpacing": True} if getattr(slide, "imagej_spacing", False) else {}),
        "objective": getattr(slide, "objective", None),
        "channels": slide.names,
        "colors": channel_colors(
            slide.names, getattr(slide, "fluors", None), slide.colors, rgb=slide.rgb
        ),
        "rgb": slide.rgb,
        "dtype": slide.dtype.name,
        "bytes": path.stat().st_size,
    }


def display_image(raw, window):
    if window is None:
        return Image.fromarray(raw)
    low, high = window
    return Image.fromarray(
        np.uint8(np.clip((raw.astype(np.float32) - low) * (255 / (high - low)), 0, 255))
    )


def contrast_window(raw):
    window = None
    if raw.ndim == 2 or raw.dtype != np.uint8:
        finite = raw[np.isfinite(raw)]
        if not finite.size:
            low, high = 0, 1
        else:
            low, high = np.percentile(finite, (0.5, 99.8))
            if high <= low:
                low, high = float(finite.min()), float(finite.max())
        window = [float(low), float(high) if high > low else float(low) + 1]
    return window


def image_url(image):
    payload = io.BytesIO()
    image.save(payload, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(payload.getvalue()).decode()


def preview(slide, channel):
    raw = slide.overview(channel)
    window = contrast_window(raw)
    return {"window": window, "url": image_url(display_image(raw, window))}
