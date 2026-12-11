"use strict";

let facilityDrives = [];
let driveCheck = 0;
const browsableDriveStatuses = new Set(["mapped", "available", "disconnected"]);

function placeSharedStorage(slot, openFolder) {
  $(slot).append($("sharedStorage"));
  $("storageDrives").onclick = (event) => {
    const button = event.target.closest("button[data-path]");
    if (button && !button.disabled) openFolder(button.dataset.path);
  };
}

function showImportStorage() {
  placeSharedStorage("importStorageSlot", path => importImages("tree", path));
}

function initSharedStorage(enabled) {
  ++driveCheck;
  facilityDrives = [];
  $("storageDrives").replaceChildren();
  $("sharedStorage").hidden = !enabled;
  showImportStorage();
  if (enabled) {
    $("refreshStorage").onclick = refreshSharedStorage;
    refreshSharedStorage();
  }
}

function hidePinnedDriveDuplicates() {
  const pinned = new Set(facilityDrives
    .filter(drive => browsableDriveStatuses.has(drive.status))
    .map(drive => drive.path.toLowerCase()));
  for (const button of $("folderPlaces").querySelectorAll("button[data-root]")) {
    button.hidden = pinned.has(button.dataset.root.toLowerCase());
  }
}

function renderDriveLinks() {
  const labels = { mapped: "Mapped", available: "Available", unmapped: "Not mapped", disconnected: "Disconnected", unavailable: "Unavailable" };
  const rows = facilityDrives.map(drive => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.path = drive.path;
    button.dataset.status = drive.status;
    button.disabled = !browsableDriveStatuses.has(drive.status);
    const name = document.createElement("strong");
    name.textContent = drive.letter + " " + drive.name;
    const status = document.createElement("span");
    status.className = "drive-status";
    status.textContent = labels[drive.status];
    button.append(name, status);
    return button;
  });
  $("storageDrives").replaceChildren(...rows);
  $("folderPlacesHeading").textContent = rows.length ? "Other locations" : "Locations";
  hidePinnedDriveDuplicates();
}

async function refreshSharedStorage() {
  const check = ++driveCheck;
  const refresh = $("refreshStorage"), notice = $("storageNotice");
  refresh.disabled = true;
  if (!facilityDrives.length) notice.textContent = "Checking drive shortcuts…";
  try {
    const { drives } = await request("/api/storage-drives", {});
    if (check !== driveCheck) return;
    facilityDrives = drives;
    renderDriveLinks();
    if (!drives.length) notice.textContent = "No drive shortcuts configured.";
    else if (drives.some(drive => !["mapped", "available"].includes(drive.status))) {
      notice.textContent = "Check unavailable drives in File Explorer, then choose Refresh. If your workstation provides desktop shortcuts to map network drives, you can use those after login.";
    } else notice.textContent = "";
  } catch (error) {
    if (check !== driveCheck) return;
    facilityDrives = [];
    renderDriveLinks();
    notice.textContent = `${error.message} Choose Refresh to retry.`;
  } finally {
    if (check === driveCheck) refresh.disabled = false;
  }
}
