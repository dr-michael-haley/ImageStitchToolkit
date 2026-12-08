"use strict";
function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function action(label, fn, description) {
  const b = node("button", label);
  b.type = "button";
  b.onclick = fn;
  if (description) b.setAttribute("aria-label", description);
  return b;
}

function planIcon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg"),
    use = document.createElementNS(ns, "use");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("tool-icon");
  use.setAttribute("href", "#icon-" + name);
  svg.append(use);
  return svg;
}


function selectedImages() {
  const ids = [];
  libraryGrid.forEachNodeAfterFilterAndSort((n) => {
    if (n.isSelected()) ids.push(n.data.id);
  });
  return ids;
}


function slideCell(params) {
  const row = params.data,
    cell = node("div", undefined, "image-cell");
  const text = node("div", undefined, "image-description");
  const name = node("strong", row.name);
  name.title = row.name;
  const detail = node("small", row.detail);
  detail.title = row.detail;
  text.append(name, detail);
  cell.append(thumbnail(row.slide), text);
  return cell;
}

function initSetup() {
  initImageBrowser();
  const theme = agGrid.themeQuartz.withParams({
    browserColorScheme: "dark",
    backgroundColor: "#182225",
    foregroundColor: "#e5eeec",
    headerBackgroundColor: "#202e31",
    headerTextColor: "#b2c5c1",
    borderColor: "#354448",
    accentColor: "var(--accent)",
    selectedRowBackgroundColor: "var(--selection)",
    rowHoverColor: "#203234",
    fontFamily: 'Inter, "Segoe UI", sans-serif',
    fontSize: 13,
    spacing: 5,
    wrapperBorder: false,
    wrapperBorderRadius: 0,
  });
  const common = {
    theme,
    getRowId: (p) => p.data.id,
    rowHeight: 58,
    headerHeight: 32,
    animateRows: false,
    rowData: [],
    defaultColDef: { sortable: false, suppressMovable: true },
    onSelectionChanged: setupButtons,
  };
  initSequenceGrid(theme);
  libraryGrid = agGrid.createGrid($("libraryGrid"), {
    ...common,
    rowSelection: {
      mode: "multiRow",
      enableClickSelection: true,
      selectAll: "filtered",
    },
    selectionColumnDef: { width: 36, minWidth: 36 },
    suppressColumnMoveAnimation: true,
    onGridSizeChanged: (e) => {
      if (e.clientWidth) {
        e.api.setColumnsVisible(["directory"], e.clientWidth >= 520);
        e.api.setColumnsVisible(["channelCount"], e.clientWidth >= 420);
        e.api.setColumnsVisible(["type"], e.clientWidth >= 345);
      }
    },
    isExternalFilterPresent: () => true,
    doesExternalFilterPass: (n) => libraryMatches(n.data),
    columnDefs: [
      {
        field: "name",
        headerName: "Image",
        flex: 1,
        minWidth: 130,
        sortable: true,
        cellRenderer: slideCell,
        getQuickFilterText: (p) => p.data.search,
      },
      {
        field: "directory",
        headerName: "Folder",
        width: 110,
        sortable: true,
        tooltipField: "directory",
        valueFormatter: (p) => p.value?.split("/").at(-1) || "Workspace root",
      },
      { field: "type", headerName: "Type", width: 88, sortable: true },
      {
        field: "channelCount",
        headerName: "Ch.",
        headerTooltip: "Number of channels",
        width: 54,
        sortable: true,
      },
    ],
    localeText: {
      noRowsToShow: "Import tile images to set up a grid.",
      noMatchingRows: "No images match this search.",
    },
    onFilterChanged: () => {
      showLibraryCount();
      setupButtons();
    },
  });
}
const option = (value, text) => new Option(text, value);
function selectOptions(select, options, current) {
  if (
    select.options.length !== options.length ||
    options.some(
      (o, i) =>
        o.value !== select.options[i].value ||
        o.text !== select.options[i].text,
    )
  )
    select.replaceChildren(...options);
  if (select.value !== (current ?? "")) select.value = current ?? "";
  select.disabled = !options.some((o) => o.value);
}
async function request(path, body) {
  const init =
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Stitch-Session": app.token,
          },
          body: JSON.stringify(body),
        };
  const response = await fetch(path, init);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw Error(
      error.error ||
        "The workstation could not complete the request (" +
          response.status +
          ").",
    );
  }
  return response.json();
}
