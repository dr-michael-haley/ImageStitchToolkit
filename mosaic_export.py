"""Write a full-resolution mosaic and optional tiled OME-TIFF SubIFD overviews."""

import math
import tempfile
from contextlib import ExitStack

import numpy as np
import tifffile

TILE = 256
AUTO_PYRAMID_EDGE = 4096
PYRAMID_MODES = ("auto", "always", "never")


def level_sizes(width, height, mode):
    if mode not in PYRAMID_MODES:
        raise ValueError(
            "Choose Automatic, Always or Never for the resolution pyramid."
        )
    sizes = [(width, height)]
    edge = max(width, height)
    if mode == "never" or edge == 1 or (mode == "auto" and edge < AUTO_PYRAMID_EDGE):
        return sizes
    while True:
        width, height = (width + 1) // 2, (height + 1) // 2
        sizes.append((width, height))
        if max(width, height) <= TILE:
            return sizes


def reduce_tile(tile):
    """ImageAlignToolkit's 2 × 2 intensity mean, including its odd-edge rule."""
    h, w = tile.shape[:2]
    if h % 2 or w % 2:
        tile = np.pad(
            tile, [(0, h % 2), (0, w % 2)] + [(0, 0)] * (tile.ndim - 2), mode="edge"
        )
    hh, ww = tile.shape[:2]
    reduced = tile.reshape(hh // 2, 2, ww // 2, 2, *tile.shape[2:]).mean(
        axis=(1, 3), dtype=np.float64
    )
    if tile.dtype.kind in "iu":
        np.rint(reduced, out=reduced)
    return reduced.astype(tile.dtype)


def write_mosaic(path, sizes, info, blocks, progress):
    rgb = info["rgb"]
    planes = 1 if rgb else len(info["channels"])
    samples = (3,) if rgb else ()
    metadata = {"axes": "YXS" if rgb else "CYX" if planes > 1 else "YX"}
    if not rgb:
        metadata["Channel"] = [
            {
                "Name": name,
                "Color": int.from_bytes(
                    bytes.fromhex(color[1:] + "ff"), "big", signed=True
                ),
            }
            for name, color in zip(info["channels"], info["colors"], strict=True)
        ]
    for axis, spacing in zip("XY", info["mpp"]):
        if spacing is not None:
            metadata.update(
                {f"PhysicalSize{axis}": spacing, f"PhysicalSize{axis}Unit": "µm"}
            )

    count = planes * sum(math.ceil(w / TILE) * math.ceil(h / TILE) for w, h in sizes)
    done = 0

    def tiles(level, width, height, previous, following):
        nonlocal done
        for c in range(planes):
            for y in range(0, height, TILE):
                for x in range(0, width, TILE):
                    h, w = min(TILE, height - y), min(TILE, width - x)
                    tile = (
                        next(blocks)[:h, :w]
                        if level == 0
                        else previous[c, y : y + h, x : x + w]
                    )
                    if following is not None:
                        following[
                            c, y // 2 : (y + h + 1) // 2, x // 2 : (x + w + 1) // 2
                        ] = reduce_tile(tile)
                    done += 1
                    if done == count or done % 32 == 1:
                        message = (
                            "Writing mosaic"
                            if not level
                            else f"Writing pyramid level {level} of {len(sizes) - 1}"
                        )
                        progress(
                            f"{message} · block {done} of {count}",
                            0.4 + 0.59 * done / count,
                        )
                    yield np.ascontiguousarray(tile)

    # Only reduced levels use scratch space. Each mapped file is released after
    # it has supplied the next level, including on a failed or interrupted write.
    with (
        ExitStack() as scratch,
        tifffile.TiffWriter(path, bigtiff=True, ome=True) as writer,
    ):
        previous = None
        previous_files = None
        for level, (w, h) in enumerate(sizes):
            following = None
            following_files = None
            if level + 1 < len(sizes):
                nw, nh = sizes[level + 1]
                following_files = scratch.enter_context(ExitStack())
                file = following_files.enter_context(
                    tempfile.TemporaryFile(dir=path.parent)
                )
                following = np.memmap(
                    file,
                    dtype=info["dtype"],
                    mode="w+",
                    shape=(planes, nh, nw, *samples),
                )
                following_files.callback(following._mmap.close)
            options = (
                {"subifds": len(sizes) - 1, "metadata": metadata}
                if level == 0
                else {"subfiletype": 1}
            )
            if all(info["mpp"]):
                options.update(
                    resolution=tuple(10000 / (v * 2**level) for v in info["mpp"]),
                    resolutionunit="CENTIMETER",
                )
            shape = ((planes,) if planes > 1 else ()) + (h, w) + samples
            writer.write(
                tiles(level, w, h, previous, following),
                shape=shape,
                dtype=info["dtype"],
                tile=(TILE, TILE),
                photometric="rgb" if rgb else "minisblack",
                compression="deflate",
                **options,
            )
            if previous_files is not None:
                previous_files.close()
            previous, previous_files = following, following_files
