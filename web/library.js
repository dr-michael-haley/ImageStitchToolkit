"use strict";

function fileDetails(path, round = false, isFolder = false) {
  const normalized = path.replaceAll("\\", "/");
  const split = normalized.lastIndexOf("/");
  const directory = isFolder
    ? normalized
    : normalized.slice(0, Math.max(0, split));
  const basename = normalized.slice(split + 1);
  const ext = basename.split(".").pop().toLowerCase();
  const type = round
    ? "Cyclic IF round"
    : /\.ome\.tiff?$/i.test(basename)
      ? "OME-TIFF"
      : { tif: "TIFF", tiff: "TIFF", jpg: "JPEG", jpeg: "JPEG" }[ext] ||
        ext.toUpperCase();
  return { directory, type, basename };
}

// Folder choices include ancestors. Full path keys distinguish matching leaf names across studies.
function folderPrefixes(directory) {
  if (!directory) return [""];
  const folders = [directory];
  let pos = directory.lastIndexOf("/");
  while (pos > 0 && directory[pos - 1] !== "/") {
    folders.push(directory.slice(0, pos));
    pos = directory.lastIndexOf("/", pos - 1);
  }
  return folders;
}

function createBrowserFilters(container, changed) {
  const folder = node("select"),
    type = node("select");
  for (const [name, control] of [
    ["Folder", folder],
    ["File type", type],
  ]) {
    const label = node("label", name);
    label.append(control);
    control.onchange = changed;
    container.append(label);
  }
  container.classList.add("browser-filters");
  function choices(select, items, all, label) {
    const value = select.value;
    const keys = [...items.keys()].sort((a, b) =>
      a.localeCompare(b, undefined, { numeric: true }),
    );
    selectOptions(
      select,
      [
        option("", all),
        ...keys.map((k) =>
          option("v" + k, label(k) + " (" + items.get(k) + ")"),
        ),
      ],
      value.startsWith("v") && items.has(value.slice(1)) ? value : "",
    );
  }
  function matchesFolder(row) {
    return (
      !folder.value ||
      folderPrefixes(row.directory).includes(folder.value.slice(1))
    );
  }
  return {
    update(rows) {
      const folders = new Map(),
        types = new Map();
      for (const row of rows) {
        for (const dir of folderPrefixes(row.directory))
          folders.set(dir, (folders.get(dir) || 0) + 1);
      }
      choices(folder, folders, "All folders", (d) => d || "Workspace root");
      for (const row of rows.filter(matchesFolder))
        types.set(row.type, (types.get(row.type) || 0) + 1);
      choices(type, types, "All file types", (t) => t);
    },
    matches: (row) =>
      matchesFolder(row) && (!type.value || type.value === "v" + row.type),
    active: () => Boolean(folder.value || type.value),
    reset() {
      folder.value = type.value = "";
    },
  };
}

let libraryFilters,
  importFilters,
  libraryRows = [];
let candidates = new Map(),
  selectedFiles = new Set(),
  importBusy = false,
  importGeneration = 0;

// The catalog retains hidden sources so that removal can be undone.
function workspaceLibrary(slides, token) {
  const ids = new Set(slides.keys());
  if (token) {
    try {
      const hidden = JSON.parse(
        sessionStorage.getItem("ist-library:" + token) || "[]",
      );
      for (const [id, signature] of hidden) {
        if (slides.get(id)?.signature === signature) ids.delete(id);
      }
    } catch {
      /* Storage may be unavailable in a private browser. */
    }
  }
  return ids;
}
function rememberLibrary() {
  if (!app.token) return;
  try {
    const hidden = [...app.slides.values()]
      .filter((s) => !app.library.has(s.id))
      .map((s) => [s.id, s.signature]);
    const key = "ist-library:" + app.token;
    if (hidden.length) sessionStorage.setItem(key, JSON.stringify(hidden));
    else sessionStorage.removeItem(key);
  } catch {
    /* The saved experiment also records membership. */
  }
}
function outsideLibrary() {
  return $("libraryView").value === "outside";
}
function libraryNotice(message, undo) {
  $("libraryNotice").textContent = message;
  if (undo) $("libraryNotice").append(action("Undo removal", undo));
  $("libraryNotice").hidden = !message;
}
function curateImages(ids, restore) {
  if (!ids.length) return;
  for (const id of ids) {
    if (restore) app.library.add(id);
    else app.library.delete(id);
  }
  const count = ids.length + (ids.length === 1 ? " image" : " images");
  libraryGrid.deselectAll();
  rememberLibrary();
  refreshImportMembership();
  syncTiles();
  libraryNotice(
    restore
      ? count + " restored to the library."
      : count + " removed from the library.",
    restore ? null : () => curateImages(ids, true),
  );
}
function updateImportControls() {
  $("importChoices").hidden = !app.canImport;
  $("scannerUpgrade").hidden = app.scopedImport;
  $("addPaths").textContent = app.importReview
    ? "Review paths"
    : "Import paths";
  if (!app.canImport)
    $("importStatus").textContent =
      "Connect to the workstation to import image files.";
}
// A file can expose several series. Allow import if any indexed series is outside the library.
function libraryFilePaths() {
  const paths = new Set(),
    incomplete = new Set();
  for (const [id, path] of Object.entries(app.locations || {})) {
    if (app.slides.get(id)?.cycleSources) continue;
    (app.library.has(id) ? paths : incomplete).add(path);
  }
  for (const path of incomplete) paths.delete(path);
  return paths;
}
function refreshImportMembership() {
  if (!candidates.size) return;
  const paths = libraryFilePaths();
  for (const [path, row] of candidates) {
    const imported = paths.has(path);
    if (row.imported !== imported) candidates.set(path, { ...row, imported });
    if (imported) selectedFiles.delete(path);
  }
  renderImport();
}
function updateLibraryFilter() {
  libraryFilters.update(libraryRows);
  libraryGrid.onFilterChanged();
}
function libraryMatches(row) {
  return libraryFilters.matches(row);
}
function showLibraryCount() {
  if (!libraryGrid) return;
  const n = libraryGrid.getDisplayedRowCount(),
    total = outsideLibrary()
      ? app.slides.size - app.library.size
      : app.library.size;
  $("libraryGrid").style.setProperty(
    "--row-fit",
    Math.max(142, 34 + n * 58) + "px",
  );
  $("libraryCount").textContent =
    (n === total ? total : n + " of " + total) +
    (total === 1 ? " image" : " images") +
    (outsideLibrary() ? " outside" : "");
  const filtered = libraryFilters.active() || $("libraryView").value !== "all";
  $("libraryFilterButton").classList.toggle("active-filters", filtered);
  $("libraryFilterButton").setAttribute(
    "aria-label",
    filtered ? "Filters, active" : "Filters",
  );
}

function initImageBrowser() {
  updateImportControls();
  libraryFilters = createBrowserFilters(
    $("libraryBrowse"),
    updateLibraryFilter,
  );
  importFilters = createBrowserFilters($("importBrowse"), renderImport);
  $("importSearch").oninput = renderImport;
  $("libraryFilterButton").onclick = () => {
    const panel = $("libraryFiltersPanel");
    panel.hidden = !panel.hidden;
    $("libraryFilterButton").setAttribute(
      "aria-expanded",
      String(!panel.hidden),
    );
  };
  $("curateLibrary").onclick = () =>
    curateImages(selectedImages(), outsideLibrary());
  $("libraryView").onchange = () => {
    libraryGrid.deselectAll();
    libraryNotice("");
    renderSetup();
    updateLibraryFilter();
  };
  for (const [id, mode] of [
    ["chooseFiles", "files"],
    ["chooseFolder", "scanner"],
    ["chooseTree", "tree"],
    ["addPaths", "paths"],
  ])
    $(id).onclick = () => importImages(mode);
  for (const [id, select] of [
    ["selectShown", true],
    ["clearShown", false],
  ]) {
    $(id).onclick = () => {
      for (const row of visibleFiles()) {
        if (!row.imported)
          select ? selectedFiles.add(row.path) : selectedFiles.delete(row.path);
      }
      renderImport();
    };
  }
  $("importSelected").onclick = () => importImages("selected");
}

function resetImageBrowser() {
  importGeneration++;
  importBusy = false;
  candidates.clear();
  selectedFiles.clear();
  libraryFilters.reset();
  importFilters.reset();
  $("libraryView").value = "all";
  libraryNotice("");
  $("importSearch").value =
    $("sourcePaths").value =
    $("importStatus").textContent =
      "";
  renderImport();
  updateImportControls();
}

function visibleFiles() {
  const search = $("importSearch").value.trim().toLowerCase();
  return [...candidates.values()].filter(
    (row) =>
      importFilters.matches(row) && row.path.toLowerCase().includes(search),
  );
}
function renderImport() {
  $("importReview").hidden = !candidates.size;
  importFilters.update([...candidates.values()]);
  const rows = visibleFiles();
  // Only mount the visible part of a large selection. The grid retains row IDs across filters.
  $("importFiles").style.setProperty(
    "--row-fit",
    Math.max(142, 34 + rows.length * 52) + "px",
  );
  renderImportGrid(rows);
  importSelectionSummary(rows);
}
function importSelectionSummary(rows) {
  const available = rows.filter((r) => !r.imported);
  $("selectShown").disabled =
    importBusy || !available.some((r) => !selectedFiles.has(r.path));
  $("clearShown").disabled =
    importBusy || !available.some((r) => selectedFiles.has(r.path));
  $("importCount").textContent =
    rows.length + " shown · " + selectedFiles.size + " selected";
  $("importSelected").disabled = importBusy || !selectedFiles.size;
  $("importStorageSlot").inert = importBusy;
  for (const id of ["chooseFiles", "chooseTree", "addPaths"])
    $(id).disabled = importBusy;
  $("chooseFolder").disabled = importBusy || !app.scopedImport;
}

let importGrid;
function renderImportGrid(rows) {
  if (!importGrid && !rows.length) return;
  if (!importGrid) {
    importGrid = agGrid.createGrid($("importFiles"), {
      theme: libraryGrid.getGridOption("theme"),
      getRowId: (p) => p.data.path,
      headerHeight: 32,
      rowHeight: 52,
      animateRows: false,
      columnDefs: [
        {
          headerName: "Add",
          width: 56,
          sortable: false,
          cellRenderer: (p) => {
            const box = node("input");
            box.type = "checkbox";
            box.setAttribute("aria-label", "Import " + p.data.path);
            box.checked = selectedFiles.has(p.data.path);
            box.disabled = p.data.imported || importBusy;
            box.onchange = () => {
              box.checked
                ? selectedFiles.add(p.data.path)
                : selectedFiles.delete(p.data.path);
              importSelectionSummary(visibleFiles());
            };
            return box;
          },
        },
        {
          field: "basename",
          headerName: "File",
          flex: 1,
          minWidth: 140,
          cellRenderer: (p) => {
            const cell = node("div", undefined, "file-description");
            cell.title = p.data.path;
            cell.append(
              node("strong", p.data.basename),
              node(
                "small",
                (p.data.imported ? "In library · " : "") + p.data.directory,
              ),
            );
            return cell;
          },
        },
        { field: "type", headerName: "Type", width: 100 },
      ],
      localeText: { noRowsToShow: "No matching files" },
    });
  }
  importGrid.setGridOption("rowData", rows);
  importGrid.refreshCells({
    force: true,
    columns: [importGrid.getColumns()[0]],
  });
}

async function importImages(mode, initialFolder = "") {
  if (!app.canImport || importBusy) return;
  const selected = mode === "selected";
  let paths = selected
    ? [...selectedFiles]
    : $("sourcePaths")
        .value.split(/\r?\n/)
        .map((p) => p.trim().replace(/^"(.*)"$/, "$1"))
        .filter(Boolean);
  if ((mode === "paths" || selected) && !paths.length) {
    $("importStatus").textContent = "Choose files or enter a workstation path.";
    return;
  }
  const generation = importGeneration;
  const isFolder = mode === "scanner" || mode === "tree";
  const pickFiles = mode === "files" && app.fileBrowser;
  let folder;
  if (pickFiles || (isFolder && app.folderBrowser)) {
    const choice = await pickWorkstationPath(mode, initialFolder);
    if (generation !== importGeneration) return;
    if (!choice) {
      $("importStatus").textContent = "Selection cancelled.";
      return;
    }
    if (pickFiles) paths = choice;
    else folder = choice;
  }
  const review = app.importReview && !selected;
  let focusReview = false;
  importBusy = true;
  renderImport();
  $("importStatus").textContent = review
    ? "Looking for image files on the workstation…"
    : "Reading image metadata…";
  try {
    const result = await request(
      review ? "/api/discover-slides" : "/api/add-slides",
      isFolder
        ? folder
          ? { mode: "paths", paths: [folder], scope: mode }
          : { mode: "folder", scope: mode }
        : mode === "paths"
          ? { mode, paths, scope: "tree" }
          : selected || pickFiles
            ? { mode: "paths", paths }
            : { mode },
    );
    if (generation !== importGeneration) return;
    if (result.cancelled) {
      $("importStatus").textContent = "Selection cancelled.";
      return;
    }
    let message;
    if (review) {
      const libraryPaths = libraryFilePaths();
      for (const file of result.files) {
        const imported = file.imported && libraryPaths.has(file.path);
        const alreadyListed = candidates.has(file.path);
        candidates.set(file.path, {
          ...file,
          imported,
          ...fileDetails(file.path),
        });
        if (imported) selectedFiles.delete(file.path);
        else if (!alreadyListed || mode === "files")
          selectedFiles.add(file.path);
      }
      if (result.files.length) {
        focusReview = activeStep === "slides";
        $("pathEntry").open = false;
      }
      message = result.files.length
        ? result.files.every((file) => candidates.get(file.path).imported)
          ? "These files are already in the library."
          : "Check the files you want to add, then choose Import selected."
        : mode === "scanner"
          ? "No MRXS or VSI files found here. Choose the folder containing the files or use Scan folder and subfolders to search more widely."
          : mode === "tree" || mode === "paths"
            ? "No supported image files found in the selected paths."
            : "No image files selected.";
    } else {
      const was = app.library.size;
      Object.assign(app.locations, result.locations);
      const imported = new Set(Object.values(result.locations));
      for (const slide of result.slides) {

        app.slides.set(slide.id, slide);
        app.library.add(slide.id);
      }
      for (const path of imported) {
        if (candidates.has(path))
          candidates.set(path, { ...candidates.get(path), imported: true });
        selectedFiles.delete(path);
      }
      const added = app.library.size - was;
      rememberLibrary();
      syncTiles();
      message =
        added +
        (added === 1 ? " tile added" : " tiles added") +
        " to the library.";
      if (!result.warnings.length && result.slides.length) {
        const inImport = $("libraryImport").contains(document.activeElement);
        if (activeStep === "slides") {
          if (inImport) $("librarySearch").focus({ preventScroll: true });
          $("libraryView").value = "all";
          libraryFilters.reset();
          $("librarySearch").value = "";
          libraryGrid.setGridOption("quickFilterText", "");
          renderSetup();
          updateLibraryFilter();
          libraryNotice("");
        }
        candidates.clear();
        selectedFiles.clear();
        importFilters.reset();
        $("importSearch").value = "";
      }
    }
    $("importStatus").textContent = [message, ...result.warnings].join("\n");
    if (!review) status($("importStatus").textContent);
    if (!result.warnings.length) $("sourcePaths").value = "";
  } catch (error) {
    if (generation === importGeneration)
      $("importStatus").textContent = error.message;
  } finally {
    if (generation === importGeneration) {
      importBusy = false;
      renderImport();
      if (focusReview) $("importReviewHeading").focus();
    }
  }
}
