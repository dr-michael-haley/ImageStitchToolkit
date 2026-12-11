"""Open file pickers and output folders on the workstation desktop."""

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

from readers import IMAGE_SUFFIXES

TITLES = {
    "files": "Choose slide and microscope images",
    "folder": "Choose a folder containing images",
    "scanner": "Choose a scanner folder containing MRXS or VSI data",
    "tree": "Choose a folder to scan, including all subfolders",
    "output": "Choose the experiment output folder",
}

DEFAULT_DRIVE_CONFIG = Path(__file__).with_name("storage-drives.json")


class DriveConfigError(ValueError):
    """A workstation's shortcut file could not be used."""


def drive_shortcuts():
    path = DEFAULT_DRIVE_CONFIG.with_suffix(".local.json")
    try:
        try:
            contents = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            path = DEFAULT_DRIVE_CONFIG
            contents = path.read_text(encoding="utf-8-sig")
        entries = json.loads(contents)
        if not isinstance(entries, list):
            raise ValueError("Expected a JSON list of drive shortcuts.")
        shortcuts = {}
        for index, entry in enumerate(entries, start=1):
            if not isinstance(entry, dict):
                raise ValueError(f"Entry {index} must have a letter and a name.")
            letter, name = entry.get("letter"), entry.get("name")
            if not isinstance(letter, str) or not re.fullmatch(r"[A-Za-z]:?", letter.strip()):
                raise ValueError(f"Entry {index} needs a Windows drive letter such as R:.")
            letter = letter.strip()[0].upper() + ":"
            if letter in shortcuts:
                raise ValueError(f"Entry {index} repeats drive {letter}")
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"Entry {index} needs a display name for {letter}")
            kind = entry.get("type", "network")
            if kind not in ("network", "local"):
                raise ValueError(f"Entry {index} must use type 'network' or 'local'.")
            shortcuts[letter] = (name.strip(), kind)
        return shortcuts
    except (OSError, ValueError) as error:
        raise DriveConfigError(f"Check {path.name}. {error}") from error


def open_output_folder(path):
    """Open an existing output directory in the workstation's file manager."""
    if not path.is_absolute():
        raise ValueError("Enter an absolute workstation path for the output folder.")
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        raise ValueError(
            f"Folder not found: {path}. New output folders are created when the queue runs."
        ) from None
    if not stat.S_ISDIR(mode):
        raise ValueError(f"Choose a folder: {path} is a file.")
    if sys.platform == "win32":
        os.startfile(str(path), "explore")
    else:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.run([opener, str(path)], check=True)


def facility_drives():
    """Report configured shortcuts in order for the current Windows logon session."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    connection = ctypes.windll.mpr.WNetGetConnectionW
    connection.argtypes = (
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    )
    connection.restype = wintypes.DWORD
    remote = ctypes.create_unicode_buffer(256)
    # ERROR_MORE_DATA also confirms a mapping. The remote name is not needed.
    statuses = {0: "mapped", 234: "mapped", 2250: "unmapped", 1201: "disconnected"}
    drives = []
    for letter, (name, kind) in drive_shortcuts().items():
        path = letter + "\\"
        if kind == "local":
            status = "available" if os.path.isdir(path) else "unavailable"
        else:
            size = wintypes.DWORD(len(remote))
            code = connection(letter, remote, ctypes.byref(size))
            status = statuses.get(code, "unavailable")
        drives.append(dict(letter=letter, name=name, path=path, status=status))
    return drives


def browse_folders(data, start):
    """List one workstation directory, or validate the path selected in the browser."""
    action = data.get("action", "list")
    purpose = data.get("purpose")
    if action not in ("initial", "list", "select") or purpose not in (
        "files",
        "scanner",
        "tree",
        "output",
    ):
        raise ValueError("Unknown folder selection")
    value = data.get("directory", "")
    if not isinstance(value, str):
        raise TypeError("Enter a workstation folder path")
    value = value.strip()
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    path = Path(value).expanduser() if value else start
    if (not value and action != "initial") or not path.is_absolute():
        raise ValueError("Enter a full workstation folder path")
    path = path.resolve()
    listing = path
    if purpose == "output" and action in ("initial", "select"):
        # The exporter creates new output folders when the run starts.
        while not listing.exists() and listing.parent != listing:
            listing = listing.parent
    if not listing.is_dir():
        raise ValueError(f"Folder not found or unavailable: {listing}")
    if action == "select":
        return {"directory": str(path)}
    folders = []
    files = []
    with os.scandir(listing) as entries:
        for entry in entries:
            try:
                if entry.is_dir():
                    folders.append({"name": entry.name, "path": entry.path})
                elif purpose == "files" and entry.name.lower().endswith(IMAGE_SUFFIXES) and entry.is_file():
                    files.append({"name": entry.name, "path": entry.path})
            except OSError:
                continue  # A child can be inaccessible or disappear during browsing.
    folders.sort(key=lambda child: child["name"].casefold())
    return {
        "directory": str(path),
        "listing": str(listing),
        "start": str(start),
        "parent": str(listing.parent) if listing.parent != listing else None,
        "roots": os.listdrives() if hasattr(os, "listdrives") else [],
        "folders": folders,
        **({"files": sorted(files, key=lambda child: child["name"].casefold())} if purpose == "files" else {}),
    }


# Pass the starting path as data. It can contain quotes, Unicode or shell characters.
WINDOWS_DIALOG = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try {
    Add-Type -AssemblyName System.Windows.Forms
    if (-not [Environment]::UserInteractive) {
        throw 'Start the workstation in an interactive Windows desktop session.'
    }
    [Windows.Forms.Application]::EnableVisualStyles()
    $handle = [IntPtr]::Zero
    if ($env:IAT_PICK_MODE -ne 'files') {
        Add-Type -LiteralPath $env:IAT_PICK_HELPER
        $handle = [ExplorerFolderPicker]::FindBrowserOwner($env:IAT_PICK_BROWSER)
    }
    if ($handle -eq [IntPtr]::Zero) {
        $owner = [Windows.Forms.Form]::new()
        $owner.ShowInTaskbar = $env:IAT_PICK_MODE -ne 'files'
        $owner.Text = $env:IAT_PICK_TITLE
        $owner.TopMost = $true
        $owner.Opacity = 0
        $owner.Show()
        $owner.Activate()
        $handle = $owner.Handle
    }
    $paths = @()
    if ($env:IAT_PICK_MODE -eq 'files') {
        $dialog = [Windows.Forms.OpenFileDialog]::new()
        $dialog.Title = $env:IAT_PICK_TITLE
        $dialog.InitialDirectory = $env:IAT_PICK_START
        $dialog.Multiselect = $true
        foreach ($drive in ($env:IAT_PICK_DRIVES -split ';')) {
            if ($drive) { [void]$dialog.CustomPlaces.Add($drive) }
        }
        $dialog.Filter = 'Slide and microscope images|*.mrxs;*.vsi;*.tif;*.tiff;*.png;*.jpg;*.jpeg|All files|*.*'
        if ($dialog.ShowDialog($owner) -eq [Windows.Forms.DialogResult]::OK) {
            $paths = @($dialog.FileNames)
        }
    } else {
        $path = [ExplorerFolderPicker]::Choose($handle, $env:IAT_PICK_TITLE, $env:IAT_PICK_START, ($env:IAT_PICK_DRIVES -split ';'))
        if ($path) { $paths = @($path) }
    }
    [Console]::WriteLine((ConvertTo-Json -Compress -InputObject $paths))
} catch {
    [Console]::Error.WriteLine($_.Exception.GetBaseException().Message)
    exit 1
} finally {
    if ($dialog) { $dialog.Dispose() }
    if ($owner) { $owner.Dispose() }
}
"""


def dialog_result(command, **options):
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        **options,
    )
    if result.returncode:
        raise RuntimeError(
            result.stderr.strip() or f"Dialog exited with code {result.returncode}"
        )
    paths = json.loads(result.stdout)
    if not isinstance(paths, list) or not all(isinstance(p, str) and p for p in paths):
        raise ValueError("The picker returned an invalid path list.")
    return paths


def choose(mode, folder, *, browser_title=""):
    title = TITLES[mode]
    failures = []
    if sys.platform == "win32":
        powershell = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        try:
            try:
                shortcuts = facility_drives()
            except DriveConfigError:
                # Shared storage displays the error. The native picker can still open.
                shortcuts = []
            return dialog_result(
                [
                    str(powershell),
                    "-NoProfile",
                    "-NonInteractive",
                    "-STA",
                    "-Command",
                    WINDOWS_DIALOG,
                ],
                env={
                    **os.environ,
                    "IAT_PICK_START": str(folder),
                    "IAT_PICK_MODE": mode,
                    "IAT_PICK_TITLE": title,
                    "IAT_PICK_BROWSER": browser_title,
                    "IAT_PICK_DRIVES": ";".join(
                        drive["path"] for drive in shortcuts
                        if drive["status"] in ("mapped", "available")
                    ),
                    "IAT_PICK_HELPER": str(
                        Path(__file__).resolve().with_name("ExplorerFolderPicker.cs")
                    ),
                },
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except (OSError, RuntimeError, ValueError) as error:
            failures.append(f"Windows dialog: {error}")
    try:
        # Tk requires its own main thread, separate from the HTTP request handler.
        return dialog_result(
            [sys.executable, "-X", "utf8", __file__, mode, str(folder)]
        )
    except (OSError, RuntimeError, ValueError) as error:
        failures.append(f"Tk dialog: {error}")
    action = (
        "Enter the output path directly."
        if mode == "output"
        else "Use Enter workstation paths to continue."
    )
    raise RuntimeError(
        f"Could not open the workstation picker. {action} " + " | ".join(failures)
    )


def tk_dialog(mode, folder):
    from tkinter import Tk, filedialog

    window = Tk()
    window.withdraw()
    try:
        window.attributes("-topmost", True)
        options = {"parent": window, "initialdir": folder}
        if mode != "files":
            path = filedialog.askdirectory(
                title=TITLES[mode],
                **options,
            )
            return [path] if path else []
        return list(
            filedialog.askopenfilenames(
                title=TITLES[mode],
                filetypes=[
                    (
                        "Slide and microscope images",
                        "*.mrxs *.vsi *.tif *.tiff *.png *.jpg *.jpeg",
                    ),
                    ("All files", "*"),
                ],
                **options,
            )
        )
    finally:
        window.destroy()


if __name__ == "__main__":
    try:
        print(json.dumps(tk_dialog(*sys.argv[1:])))
    except Exception as error:  # noqa: BLE001 - report toolkit startup failures to the workstation
        sys.exit(f"{type(error).__name__}: {error}")
