"""ImageAlignToolkit discovery and cataloguing for workstation tile sources."""

import hashlib
from contextlib import closing
from pathlib import Path
from threading import RLock

from readers import IMAGE_SUFFIXES, descriptor, discover, open_slide, source_file


def source_signature(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        digest.update(stream.read(65536))
        stream.seek(max(0, path.stat().st_size - 65536))
        digest.update(stream.read(65536))
    companion = {".vsi": "_" + path.stem + "_", ".mrxs": path.stem}.get(
        path.suffix.lower()
    )
    if companion and (path.parent / companion).is_dir():
        for file in sorted((path.parent / companion).rglob("*")):
            if file.is_file():
                digest.update(
                    f"{file.relative_to(path.parent).as_posix()}\0{file.stat().st_size}\n".encode()
                )
    return digest.hexdigest()


def discover_inputs(inputs, *, scope=None):
    """List image markers and their import roots without opening any images."""
    warnings = []
    paths = {}
    suffixes = (".mrxs", ".vsi") if scope == "scanner" else IMAGE_SUFFIXES

    def warn(error):
        warnings.append(str(error))

    for item in inputs:
        path = Path(item).expanduser().resolve()
        if path.is_dir():
            try:
                for marker in discover(path, scope=scope, onerror=warn):
                    paths.setdefault(marker.resolve(), path)
            except OSError as error:
                warn(error)
        elif path.is_file() and path.suffix.lower() in suffixes:
            paths.setdefault(path, path.parent)
        else:
            warnings.append(f"Choose a supported image file or a folder containing images: {path}")
    return paths, warnings


class Catalog:
    def __init__(self, root, inputs=None):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Supply a slide project directory")
        self.slides = {}
        self.warnings = []

        self.paths = {}
        self.by_file = {}
        self.catalog_lock = RLock()

        _, self.warnings = self.add_inputs([self.root] if inputs is None else inputs)

    def add_inputs(self, inputs, *, scope=None):
        selected = []
        paths, warnings = discover_inputs(inputs, scope=scope)
        for path, base in paths.items():
            with self.catalog_lock:
                if path in self.by_file:
                    selected.extend(self.by_file[path])
                    continue
            try:
                signature = source_signature(path)
                items = []
                with source_file(path) as (count, options):
                    for index in range(count):
                        try:
                            with closing(open_slide(path, index, **options)) as slide:
                                item = descriptor(
                                    slide,
                                    path,
                                    self.root
                                    if path.is_relative_to(self.root)
                                    else base,
                                    index,
                                )
                            item["signature"] = signature
                            items.append(item)
                        except Exception as err:
                            warnings.append(f"{path.name}, series {index + 1}: {err}")
                with self.catalog_lock:
                    if items and path not in self.by_file:
                        keys = []
                        for item in items:
                            # Files with the same basename may live in different study folders.
                            if item["id"] in self.slides:
                                label = hashlib.sha256(str(path).encode()).hexdigest()[
                                    :12
                                ]
                                item["path"] = f"{label}/{item['path']}"
                                item["id"] = f"{item['path']}#{item['series']}"
                            key = item["id"]
                            self.slides[key] = item
                            self.paths[key] = path

                            keys.append(key)
                        self.by_file[path] = keys
                    selected.extend(self.by_file.get(path, []))
            except Exception as err:  # noqa: BLE001 - isolate failures in native readers
                warnings.append(f"{path.name}: {err}")
        return selected, warnings
