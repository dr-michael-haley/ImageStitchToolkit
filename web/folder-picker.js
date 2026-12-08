"use strict";

async function pickWorkstationPath(purpose, initial = "") {
  const dialog = $("folderPicker");
  if (dialog.open) return null;
  const form = $("folderPickerForm");
  const field = $("folderPath");
  const filter = $("folderFilter");
  const children = $("folderChildren");
  const message = $("folderMessage");
  const desktop = $("folderDesktop");
  const select = $("folderSelect");
  const pickingFiles = purpose === "files";
  const chosenFiles = new Set();
  const session = app.token;
  const browserTitle = app.desktopFolderPicker === "windows" && app.folderPickerWindowTitle;
  const fromDrive = document.activeElement?.closest("#storageDrives button")?.dataset.path;
  const history = [];
  let at = -1;
  let revision = 0;
  let location = null;
  let selected = null;
  let visibleRows = [];
  let originalTitle;

  const [title, help, action] = {
    files: ["Choose image files", "Click a file to select it or click it again to clear it. Double-click a folder to browse. You can select files from several folders.", "Review selected files"],
    scanner: ["Find scanner slides", "Choose the folder directly containing the .mrxs or .vsi files, or select a slide’s companion folder. To search nested folders, use Scan folder and subfolders.", "Find scanner slides"],
    tree: ["Scan folder and subfolders", "Choose the top folder of your acquisition. Scan folder lists supported files throughout its subfolders for review.", "Scan folder"],
    output: ["Choose output folder", "Choose where to save results. For a new folder, paste its path and select Use folder.", "Use folder"],
  }[purpose];
  $("folderPickerTitle").textContent = title;
  $("folderHelp").textContent = help;
  select.textContent = action;
  desktop.hidden = pickingFiles || !app.desktopFolderPicker;
  $("folderChoiceLabel").textContent = pickingFiles ? "Selected files" : "Selected folder";
  children.setAttribute("aria-label", pickingFiles ? "Folders and image files" : "Subfolders");
  children.setAttribute("aria-multiselectable", String(pickingFiles));
  filter.placeholder = pickingFiles ? "Filter folders and images" : "Filter folders by name";
  filter.setAttribute("aria-label", filter.placeholder);
  desktop.disabled = false;
  desktop.querySelector("span").textContent =
    app.desktopFolderPicker === "windows" ? "Browse in File Explorer…" : "Browse on desktop…";
  dialog.returnValue = "";
  field.value = initial;
  filter.value = "";
  filter.disabled = true;
  $("clearFolderFilter").hidden = true;
  $("folderPlacesHeading").textContent = $("sharedStorage").hidden ? "Locations" : "Other locations";
  $("folderPlaces").replaceChildren();
  children.replaceChildren();
  children.removeAttribute("aria-activedescendant");
  $("folderEmpty").hidden = true;

  function updateChoice(row = null) {
    if (selected) {
      selected.classList.remove("active-option");
      if (!pickingFiles) selected.setAttribute("aria-selected", "false");
    }
    selected = row;
    if (row) {
      row.classList.add("active-option");
      if (!pickingFiles) row.setAttribute("aria-selected", "true");
      children.setAttribute("aria-activedescendant", row.id);
    } else {
      children.removeAttribute("aria-activedescendant");
    }
    $("folderGo").disabled = !field.value.trim();
    if (pickingFiles) {
      const summary = chosenFiles.size === 1 ? [...chosenFiles][0] : chosenFiles.size + " files selected";
      $("folderSelection").textContent = summary;
      $("folderSelection").title = summary;
      select.disabled = !chosenFiles.size;
      return;
    }
    const filtering = Boolean(filter.value.trim());
    const path = row?.dataset.path ?? (filtering ? "" : field.value.trim());
    $("folderSelection").textContent = path || (filtering ? "Select a matching folder" : "Choose a folder");
    $("folderSelection").title = path;
    select.disabled = !path;
  }

  function filterFolders() {
    const query = filter.value.trim().toLocaleLowerCase();
    $("clearFolderFilter").hidden = !filter.value;
    visibleRows = [];
    for (const row of children.children) {
      row.hidden = !row.dataset.name.includes(query);
      if (!row.hidden) visibleRows.push(row);
    }
    updateChoice(selected?.isConnected && !selected.hidden ? selected : null);
    const empty = $("folderEmpty");
    empty.textContent = pickingFiles
      ? (query ? "No matching folders or images." : "No folders or supported images here.")
      : (query ? "No matching folders in this location." : "No subfolders here.");
    empty.hidden = visibleRows.length > 0;
  }

  function updateArrows() {
    $("folderBack").disabled = at <= 0;
    $("folderForward").disabled = at + 1 >= history.length;
    $("folderUp").disabled = !location?.parent;
  }

  function showLocations(data) {
    const places = [];
    function shortcut(path, name, icon) {
      const button = document.createElement("button");
      button.type = "button";
      button.title = path;
      if (icon === "drive") button.dataset.root = path;
      button.append(planIcon(icon), name);
      if (path === data.listing) button.setAttribute("aria-current", "location");
      button.onclick = () => openPath(path);
      places.push(button);
    }
    if (data.start) shortcut(data.start, "Workspace", "folder");
    for (const root of data.roots) shortcut(root, root, "drive");
    $("folderPlaces").replaceChildren(...places);
    hidePinnedDriveDuplicates();
  }

  const isCurrent = (id) => dialog.open && id === revision && session === app.token;
  async function openPath(directory, action = "list", historyIndex = null) {
    const id = ++revision;
    select.disabled = true;
    message.textContent = action === "select" ? "Checking folder…" : "Loading folder contents…";
    try {
      const data = await request("/api/browse-folders", { purpose, directory, action });
      if (!isCurrent(id)) return;
      if (action === "select") {
        dialog.close(data.directory);
        return;
      }
      filter.value = "";
      location = data;
      field.value = data.directory;
      field.scrollLeft = field.scrollWidth;
      if (historyIndex !== null) at = historyIndex;
      else if (history[at] !== data.listing) {
        history.splice(at + 1, Infinity, data.listing);
        at = history.length - 1;
      }
      updateArrows();
      showLocations(data);
      const rows = document.createDocumentFragment();
      function addRow(item, isFile) {
        const row = document.createElement("div");
        row.id = "folder-option-" + rows.childElementCount;
        row.setAttribute("role", "option");
        row.setAttribute("aria-selected", String(isFile && chosenFiles.has(item.path)));
        row.dataset.path = item.path;
        row.dataset.name = item.name.toLocaleLowerCase();
        if (isFile) {
          row.dataset.file = "";
          row.title = item.path;
          const check = document.createElement("span");
          check.className = "file-check";
          check.setAttribute("aria-hidden", "true");
          row.append(check, item.name);
        } else {
          row.title = "Double-click to open " + item.name;
          row.append(planIcon("folder"), item.name);
        }
        rows.append(row);
      }
      for (const item of data.folders) addRow(item, false);
      for (const item of data.files || []) addRow(item, true);
      children.replaceChildren(rows);
      children.scrollTop = 0;
      filter.disabled = false;
      filterFolders();
      message.textContent = "";
    } catch (error) {
      if (isCurrent(id)) {
        if (action === "initial" && directory && !location) {
          // A drive can disconnect between the mapping check and the click.
          await openPath("", "initial");
          if (isCurrent(id + 1) && location) message.textContent = error.message + " Showing the workspace folder.";
          return;
        }
        updateChoice(selected);
        message.textContent = error.message;
      }
    }
  }

  function selectRow(row) {
    if (!row) return;
    ++revision;
    field.value = location.listing;
    updateChoice(row);
    row.scrollIntoView({ block: "nearest" });
    message.textContent = "";
  }
  function toggleFile(row) {
    const path = row.dataset.path;
    if (chosenFiles.has(path)) chosenFiles.delete(path);
    else chosenFiles.add(path);
    row.setAttribute("aria-selected", String(chosenFiles.has(path)));
    updateChoice(row);
  }
  function openRow(row) {
    if (!row) return;
    if (!row.hasAttribute("data-file")) return openPath(row.dataset.path);
    chosenFiles.add(row.dataset.path);
    dialog.close("files");
  }
  children.onclick = (event) => {
    const row = event.target.closest('[role="option"]');
    selectRow(row);
    if (row?.hasAttribute("data-file") && event.detail <= 1) toggleFile(row);
    children.focus({ preventScroll: true });
  };
  children.ondblclick = (event) => {
    const row = event.target.closest('[role="option"]');
    openRow(row);
  };
  children.onkeydown = (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const index = visibleRows.indexOf(selected);
    switch (event.key) {
      case "ArrowDown": selectRow(visibleRows[index + 1] || selected); break;
      case "ArrowUp": selectRow(index < 0 ? visibleRows.at(-1) : visibleRows[Math.max(0, index - 1)]); break;
      case "Home": selectRow(visibleRows[0]); break;
      case "End": selectRow(visibleRows.at(-1)); break;
      case " ": if (!selected?.hasAttribute("data-file")) return; toggleFile(selected); break;
      case "Enter": openRow(selected); break;
      default: return;
    }
    event.preventDefault();
  };

  filter.oninput = () => {
    ++revision;
    filterFolders();
    message.textContent = "";
  };
  $("clearFolderFilter").onclick = () => {
    filter.value = "";
    filter.oninput();
    filter.focus();
  };
  filter.onkeydown = (event) => {
    if (event.key === "Escape" && filter.value) {
      event.preventDefault();
      $("clearFolderFilter").click();
    } else if (event.key === "Enter" || event.key === "ArrowDown") {
      event.preventDefault();
      if (visibleRows.length) {
        selectRow(visibleRows[0]);
        children.focus();
      }
    }
  };
  form.onkeydown = (event) => {
    if (event.key === "Enter" && event.target === field) {
      event.preventDefault();
      if (field.value.trim()) openPath(field.value);
    } else if (event.altKey) {
      if (event.key.toLowerCase() === "d") {
        event.preventDefault();
        field.focus();
        field.select();
        return;
      }
      const nav = { ArrowLeft: "folderBack", ArrowRight: "folderForward", ArrowUp: "folderUp" }[event.key];
      if (nav) {
        event.preventDefault();
        $(nav).click();
      }
    }
  };
  field.oninput = () => {
    ++revision; // A slow listing must not overwrite a pasted path.
    if (filter.value) {
      filter.value = "";
      filterFolders();
    }
    updateChoice();
    message.textContent = "";
  };
  form.onsubmit = (event) => {
    event.preventDefault();
    if (pickingFiles) {
      if (chosenFiles.size) dialog.close("files");
      return;
    }
    const path = selected?.dataset.path ?? field.value.trim();
    if (!select.disabled && path) openPath(path, "select");
  };
  $("folderCancel").onclick = () => dialog.close("");
  $("folderGo").onclick = () => openPath(field.value);
  $("folderBack").onclick = () => openPath(history[at - 1], "list", at - 1);
  $("folderForward").onclick = () => openPath(history[at + 1], "list", at + 1);
  $("folderUp").onclick = () => openPath(location.parent);

  function restoreBrowserTitle() {
    if (originalTitle !== undefined && document.title === browserTitle) {
      document.title = originalTitle;
    }
    originalTitle = undefined;
  }

  desktop.onclick = async () => {
    const id = ++revision;
    desktop.disabled = true;
    if (browserTitle) {
      originalTitle = document.title;
      document.title = browserTitle;
    }
    message.textContent = "Choose a folder in the workstation dialog.";
    try {
      // New output folders are listed from their nearest existing parent.
      const address = field.value.trim().replace(/^"(.*)"$/, "$1");
      const start = address === location?.directory ? location.listing : address;
      const { directory } = await request("/api/pick-folder", {
        purpose, directory: selected?.dataset.path ?? start,
      });
      if (!isCurrent(id)) return;
      if (directory) await openPath(directory);
      else if (!location) await openPath(initial, "initial");
      else {
        updateChoice(selected);
        message.textContent = "";
      }
    } catch (error) {
      if (isCurrent(id)) message.textContent = error.message;
    } finally {
      restoreBrowserTitle();
      if (dialog.open && dialog.onclose === onClose) desktop.disabled = false;
    }
  };

  let onClose;
  const closed = new Promise((resolve) => {
    onClose = dialog.onclose = () => {
      restoreBrowserTitle();
      showImportStorage();
      if (fromDrive) {
        const opener = [...$("storageDrives").children].find(button => button.dataset.path === fromDrive);
        opener?.focus({ preventScroll: true });
      }
      ++revision;
      if (session !== app.token || !dialog.returnValue) resolve(null);
      else resolve(pickingFiles ? [...chosenFiles] : dialog.returnValue);
    };
  });
  updateChoice();
  updateArrows();
  if (!$("sharedStorage").hidden) {
    placeSharedStorage("folderStorageSlot", path => openPath(path));
    refreshSharedStorage();
  }
  dialog.showModal();
  children.focus();
  openPath(initial, "initial");
  return closed;
}
