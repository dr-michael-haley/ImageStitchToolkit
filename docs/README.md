# ImageStitchToolkit technical reference

[Windows quick start and first mosaic](../README.md)

Set up a 2D tile acquisition in a browser, inspect its layout, and write a stitched OME-TIFF on the workstation. Inputs can be separate tile images or a single OME-TIFF containing one image series per tile. The browser sends settings and requests small display images. The Python worker reads the original pixels directly from disk.

## Install on a Windows workstation

Install Git and either uv or 64-bit Python 3.12 with the Windows Python launcher. Choose a writable installation folder. Run the following in PowerShell.

```powershell
git clone https://github.com/dr-michael-haley/ImageStitchToolkit.git
cd ImageStitchToolkit
.\Start-ImageStitchToolkit.cmd
```

The first launch creates `.venv` in the installation folder and needs internet access to install dependencies. On later launches, double-click **Start-ImageStitchToolkit.cmd**. It opens the browser interface and runs the Python worker on the same computer. Keep the console open while stitching.

**Run multiple instances.** Double-click the launcher again for each independent job. Each launch opens a browser tab on its own local port, with a separate image library and stitching worker. The port in the tab title matches the address in its console. Opening the same address twice reconnects to the same worker. Instances can stitch at the same time and can use the same output folder because each run creates its own result directory.

Open your acquisition from **Image import**. The default output folder is `ImageStitchToolkit-results` in your Windows user folder. To use a different starting folder and output location, pass your own paths to the launcher.

```powershell
.\Start-ImageStitchToolkit.cmd --root "D:\Microscopy\Acquisitions" --output "D:\Microscopy\Results"
```

**Update an installation.** Once active stitches finish, close all workstation consoles using that installation. Run `git pull --ff-only` from the installation folder and relaunch. The launcher installs changed requirements on startup.

**Local data and results.** Keep acquisitions, saved jobs and results in your study folder. If you prefer to keep them inside the checkout, use `data/` or `Example_data/` for complete acquisitions, including scanner companion folders, and `results/` or `Example_results/` for jobs and output. Git ignores these directories.

## Configure drive shortcuts

On Windows, **Shared storage** lists the drive shortcuts in [storage-drives.json](../storage-drives.json). To choose shortcuts for your installation, run this command in the repository folder.

```powershell
Copy-Item storage-drives.json storage-drives.local.json
```

Edit the local file in a text editor and save it as UTF-8. List drives in the order you want them to appear. This example pins a mapped network drive and a local disk.

```json
[
  {"letter": "R:", "name": "Research slides"},
  {"letter": "D:", "name": "Microscope images", "type": "local"}
]
```

Choose **Refresh** in **Shared storage**. Each Windows session checks its own drive mappings. Available shortcuts also appear in the native Windows folder picker. Use `[]` for an empty list, or remove the local file to restore the defaults. Git ignores the override, so everyone using that installation can keep their settings across updates.

## Try the bundled puppy dataset

1. In **Image import**, choose [puppy-grid-50x58.ome.tiff](../examples/puppy-grid-50x58.ome.tiff) and click **Import selected**. The file contains 210 overlapping 8-bit grayscale tiles, each 50 × 58 pixels, one per OME series.
2. In **Grid setup**, keep **OME stage positions** with both stage axes inverted. Open **Preview** to see the puppy assembled. The example uses simulated stage coordinates and a scale of 1 µm per pixel for placement.
3. In **Output & run**, choose a results folder and click **Run stitch**. With all tiles included, the output reproduces the original 500 × 603-pixel image.

To try manual placement, choose **Acquisition grid** with **15 columns**, **14 rows**, **Snake by rows** and **Top left**. Set **X overlap** to **35.71%** and **Y overlap** to **27.72%**. Neighbouring tiles share 17–18 pixels horizontally and 16–17 pixels vertically.

## Stitch an acquisition

1. **Image import**. Choose individual files, scan a folder and its subfolders, or paste workstation paths. Review the files and choose **Import selected**. Each supported 2D series appears as a separate tile in the image library. Use **Grid setup** or **Preview** to select the tiles for a job. The library checkboxes let you remove entries from the library. Use **Filters → Outside library** to restore them.
2. **Grid setup**. With numbered tile files, enter the columns, rows and estimated X/Y overlap. The starting order is snake by rows, with numeric sorting so that tile 2 precedes tile 10. Row scans, column scans, snake columns and all four starting corners are available. The live diagram shows numbered, rainbow-coloured placeholders. Arrows connect successive included tiles. Drag sequence grips or use the up/down buttons to reorder. Start and End select an inclusive range of list positions, and individual checkboxes skip tiles within it. Preview, saved jobs and stitching use that selection. Click a placeholder to find its list entry, or zoom and drag to inspect a large grid. With calibrated OME positions, the app starts in **OME stage positions**. This supports partially filled grids and preserves small variations in recorded XY positions. You can invert either stage axis without flipping the tile pixels.
3. **Preview**. The viewer places each tile overview at its nominal position. Change the display channel, hide the numbered outlines, zoom and pan to inspect overlaps. The viewer uses a shared display range sampled from the tile collection. Choose **Select tiles**, click tiles or drag a box around their centres, then choose **Use selection in Grid setup**. Only those tiles are used in the job. Their original positions and any gaps are preserved. **Cancel** discards the pending selection. Moving between grid setup and preview never starts a registration or writes a mosaic.
4. **Output & run**. Choose a results folder and select **Run stitch**. The workstation reports neighbour matching, block writing and the final dimensions. **Open result folder** opens the published files. Each successful submission gets its own directory. A failed submission leaves no partial result there.

**Save job** downloads a JSON file with the source paths, series indices, order and settings. **Open job** restores the grid from those sources. The worker also saves a copy of the submitted job in its output directory. To run it from a terminal:

```powershell
.venv/Scripts/python.exe stitch.py run "D:\study\grid-job.json" --output "D:\study\stitched"
```

## Using scanner slides as grid tiles

**Find scanner slides** searches the selected folder for MRXS and VSI files. It also accepts a slide’s companion folder. Keep each scanner file beside its companion folder when one is supplied. To find scans nested in several folders, use **Scan folder and subfolders**.

An MRXS file contributes its main scan as one grid tile. A VSI file contributes one tile per supported 2D scene (one Z plane and one time point). To stitch the scanner’s original fields of view individually, supply separate field images or an OME-TIFF with one 2D series per field. For MRXS or VSI tiles, choose **Acquisition grid** and enter their arrangement and overlap. Tiles in one job need matching dimensions, pixel type, channels and pixel calibration.

The MRXS reader supports brightfield RGB and 8-bit fluorescence with up to three identifiable channels packed in a single image group. For other fluorescence layouts or higher bit depths, export a channel-preserving OME-TIFF from the scanner.

## Registration and fusion

| Registration | Behaviour |
| --- | --- |
| Phase correlation | Measures integer XY displacements from windowed Fourier phase correlation in the predicted neighbour overlap. |
| Normalised cross-correlation | Searches for a central overlap patch in its neighbour using normalised template matching. |
| Use grid positions | Writes the mosaic directly at the manual or recorded coordinates. Useful for trusted stages and non-overlapping tiles. |

Both matching algorithms use horizontal and vertical grid neighbours. They compare a central full-resolution overlap region of up to 1,536 pixels per side and require at least 12 pixels along each axis. Corrections are bounded to one third of the sampled region, up to 128 pixels per axis. A match must pass a Pearson correlation of 0.35. A sparse, weighted least-squares fit reconciles accepted translations across the grid, reducing the influence of inconsistent links.

A manual grid requires a connected set of matches. With measured stage positions, disconnected groups retain a stage anchor. An isolated tile keeps its recorded position. A run with multiple tiles and zero accepted links reports a matching error. Choose **Use grid positions** to export that layout directly.

| Fusion | Overlap pixels |
| --- | --- |
| Linear blending | Weighted mean, with weight increasing with distance from each tile's nearest edge. |
| Average | Equal-weight mean of the covering tiles. |
| Maximum intensity | Largest measured value for each channel. |
| Last tile wins | Pixel from the last covering tile in acquisition order. |

The exporter streams 256 × 256 output blocks to a tiled, losslessly compressed OME-BigTIFF. It preserves pixel type, channel order, names and recorded XY calibration. The selected registration channel drives placement for every channel. Uncovered pixels are zero. The initial implementation handles translation at integer-pixel precision. Inputs must have matching tile dimensions, channel definitions, pixel types and calibration.

**Resolution pyramid.** In **Output & run**, **Automatic** adds overview levels when either dimension of the final mosaic reaches 4,096 pixels. Choose **Always build a pyramid** to include an overview for smaller images, or **Full resolution only** to omit overviews. Each level halves the XY dimensions using a 2 × 2 mean of the preceding level, replicating the final row or column at odd edges. Reduction ends when the longest edge fits in 256 pixels. The worker writes the levels as tiled SubIFDs in the same file and uses temporary disk space in the results folder. Older job files use Automatic. [OME-TIFF sub-resolutions](https://ome-model.readthedocs.io/en/stable/ome-tiff/specification.html#sub-resolutions)

**Channel colours.** The preview and exported OME channel metadata use the same pure microscopy colours. The reader takes channel labels from OME `Channel.Name`, with `Fluor` as a fallback when a name is absent. Dye aliases in either field inform the display colour. DAPI and Hoechst use blue, FITC and GFP use green, Cy3 uses red, and Cy5 uses magenta. For an unknown dye, the reader maps a recorded colour to the pure palette or assigns an available colour. An unnamed single-channel image defaults to grayscale. RGB acquisitions retain their original colour samples. **Output & run** shows the assigned fluorescence colours alongside the original channel names.

- **mosaic.ome.tif** contains the full-resolution mosaic and any overview levels.
- **positions.json** records final XY origins in output pixels, tile order, neighbour correlations and fit residuals. Neighbour indices and the list of unmatched stage tiles are zero-based indices into the tile list.
- **job.json** records the job and its source series for reproduction.

## Shared workstation components

Image import and review, AG Grid styling, the shared-storage browser, native folder picker, workflow tabs, status bar, OpenSeadragon viewer library and Python source readers reuse code from ImageAlignToolkit. The project includes the components and their vendor notices so both workstations can run independently. The tile placement, registration and fusion worker is implemented in Python. The ImageJ documentation describes the grid, overlap and fusion workflows that informed these controls. [Grid/Collection Stitching](https://imagej.net/plugins/grid-collection-stitching) · [Image Stitching](https://imagej.net/plugins/image-stitching)

## Licences and attribution

The toolkit code and documentation use the [MIT License](../LICENSE), which also preserves the notice for code reused from [ImageAlignToolkit](https://github.com/dr-michael-haley/ImageAlignToolkit). The browser bundles include the [AG Grid Community MIT licence](../web/vendor/LICENSE-ag-grid-community.txt) and the [OpenSeadragon BSD licence](../web/vendor/LICENSE-openseadragon.txt). The Python packages installed from [requirements.txt](../requirements.txt) carry their respective licences.

## Verification

After the first launch, run the following from the installation folder to check the worker. The tests create their own small acquisitions in a temporary directory.

```powershell
.venv/Scripts/python.exe -m unittest discover -v
```

The tests exercise known tile translations, snake scans, separate files, OME series and stage coordinates, placement-only preview, RGB and multichannel output, calibration, signed overlap intensities, rejected matches and cleanup after a failed write.
