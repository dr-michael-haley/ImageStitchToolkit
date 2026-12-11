<p align="center">
  <img src="web/imagestitch-logo.png" width="88" height="88" alt="ImageStitchToolkit logo">
</p>
<h1 align="center">ImageStitchToolkit</h1>
<p align="center"><strong>Turn overlapping 2D microscopy tiles into a stitched OME-TIFF on your Windows workstation.</strong></p>
<p align="center">
  <a href="#quick-start-on-windows">Quick start</a> ·
  <a href="#stitch-your-first-mosaic">Your first mosaic</a> ·
  <a href="https://guidejar.com/guides/7c67d6e7-28e3-4e65-beb3-fcfb8d7f2969">Guided walkthrough</a> ·
  <a href="docs/README.md">Technical reference</a>
</p>

Open separate tile images or a multi-series OME-TIFF, arrange the fields of view, and preview the mosaic in your browser. Select a smaller region if you only need part of the acquisition. The Python worker reads the original pixels and writes the output on your workstation.

| | Options |
| --- | --- |
| **Input** | TIFF, OME-TIFF, PNG and JPEG. One MRXS scan or each supported 2D VSI scene can also serve as a grid tile. |
| **Placement** | Use recorded OME stage positions or enter the grid dimensions, scan order and overlap. Refine placement with phase correlation or normalised cross-correlation. |
| **Output** | A stitched OME-TIFF with channel names and available pixel calibration, plus the tile positions and job settings. Large mosaics get a resolution pyramid automatically. |

## Quick start on Windows

1. Install Git for Windows and uv. If you already have 64-bit Python 3.12 with the Windows `py` launcher, you can use that with Git. [Git for Windows](https://git-scm.com/install/windows) · [Install uv](https://docs.astral.sh/uv/getting-started/installation/)
2. Open PowerShell in a folder you can write to and run these commands.

   ```powershell
   git clone https://github.com/dr-michael-haley/ImageStitchToolkit.git
   cd ImageStitchToolkit
   .\Start-ImageStitchToolkit.cmd
   ```

3. The first launch downloads dependencies and opens **Image import** in your browser. Keep the console open while stitching. For later sessions, double-click `Start-ImageStitchToolkit.cmd`.

## Stitch your first mosaic

1. In **Image import**, choose the bundled puppy OME-TIFF and click **Import selected**. One file supplies all 210 tiles. [Example dataset](examples/puppy-grid-50x58.ome.tiff)
2. In **Grid setup**, keep **OME stage positions** and both **Invert stage** options selected for this example.
3. Open **Preview** to inspect the arrangement. To stitch a smaller region, choose **Select tiles**, click tiles or drag a box around their centres, then choose **Use selection in Grid setup**.
4. In **Output & run**, choose a results folder and click **Run stitch**. With all tiles selected, the mosaic measures 500 × 603 pixels. Choose **Open result folder** to find `mosaic.ome.tif`.

The same walkthrough is available from **Help → Stitch an image grid into a mosaic**. For manual grid settings, scanner inputs, fusion methods, command-line jobs and verification, see the [technical reference](docs/README.md). To pin workstation folders by drive letter, see [Configure drive shortcuts](docs/README.md#configure-drive-shortcuts).

## Licence

The software and documentation use the [MIT License](LICENSE).
