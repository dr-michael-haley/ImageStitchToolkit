"use strict";

let facilityDrives = [];
let driveCheck = 0;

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
    .filter(drive => drive.status === "mapped" || drive.status === "disconnected")
    .map(drive => drive.path.toLowerCase()));
  for (const button of $("folderPlaces").querySelectorAll("button[data-root]")) {
    button.hidden = pinned.has(button.dataset.root.toLowerCase());
  }
}

function renderDriveLinks() {
  const labels = { mapped: "Mapped", unmapped: "Not mapped", disconnected: "Disconnected", unavailable: "Unavailable" };
  const rows = facilityDrives.map(drive => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.path = drive.path;
    button.dataset.status = drive.status;
    button.disabled = drive.status !== "mapped" && drive.status !== "disconnected";
    const name = document.createElement("strong");
    name.textContent = drive.letter + " " + drive.name;
    const status = document.createElement("span");
    status.className = "drive-status";
    status.textContent = labels[drive.status];
    button.append(name, status);
    return button;
  });
  $("storageDrives").replaceChildren(...rows);
  hidePinnedDriveDuplicates();
}

async function refreshSharedStorage() {
  const check = ++driveCheck;
  const refresh = $("refreshStorage"), notice = $("storageNotice");
  refresh.disabled = true;
  if (!facilityDrives.length) notice.textContent = "Checking drive mappings…";
  try {
    const { drives } = await request("/api/storage-drives", {});
    if (check !== driveCheck) return;
    facilityDrives = drives;
    renderDriveLinks();
    notice.textContent = drives.some(drive => drive.status !== "mapped")
      ? "Use the mapping shortcuts on your Windows desktop after login, then choose Refresh."
      : "";
  } catch {
    if (check !== driveCheck) return;
    facilityDrives = facilityDrives.map(drive => ({ ...drive, status: "unavailable" }));
    renderDriveLinks();
    notice.textContent = "Could not check drive mappings. Choose Refresh to try again.";
  } finally {
    if (check === driveCheck) refresh.disabled = false;
  }
}
