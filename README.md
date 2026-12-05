# Implicit Modeller (reconstruction) - plugin for QGIS 4

A plugin reconstructed from a video demonstration and a functional specification. **It is not a copy of the original
code** - the algorithms are my own. It has **no required dependencies** (only Python and Qt/PyQt shipped with QGIS).
**NumPy** (shipped with QGIS) is used automatically to speed up modelling when available; otherwise, or on any NumPy
error, the computation runs in pure Python.

**QGIS 4 (Qt6 / PyQt6) only**: `qgisMinimumVersion=4.0`, `qgisMaximumVersion=4.99`.

## Installation
1. Copy the `implicit_modeller` folder into your QGIS profile (*Settings > User Profiles > Open Active Profile Folder*
   > `python/plugins/`) or install the ZIP via *Plugins > Manage and Install Plugins > Install from ZIP*.
2. Enable the plugin "Implicit Modeller" (it is flagged experimental). The window opens from the toolbar icon /
   *Plugins* menu as a stand-alone non-modal window above QGIS (similar to the 3D map window).

## Sample data
`sample_data/` contains synthetic data (36 holes, 5 units, topography). Load the CSV files via
*Add Delimited Text Layer* > **No geometry (attribute only table)** + enable **Detect field types**
(coordinates must be numeric). Name the layers `Topo`, `Collar`, `Survey`, `Geology`, `Assay` - the fields are
mapped automatically. New data (development folder): `python tools/make_sample_data.py`.

## Workflow
1. **Topography**: choose a **DEM (raster)**, a **point cloud (LAS/LAZ)** or a point table (X/Y/Z fields or geometry)
   > *Generate Topography*.
2. **Create Section**: click the trace points in 3D (snapping to vertices, Shift = off; right click / Enter = finish,
   Esc = cancel). The section is shown in 3D and 2D and is clipped from above by the topography.
3. **Drillholes**: assign tables and fields > *Get Data* (downhole survey by minimum curvature, in the background)
   > *Plot Drillholes* (Categoric = lithology, Numeric = assay, mutually exclusive).
4. **Wireframing**: DXF import; *Grade Shells* and *Lithologies* (see below).
5. **Geological Models**: order the *Chronology* (youngest on top) > *Build Model*.
6. **Block Models**: Grid Definition > Assign & Estimate > Display & Filter > Summary & Export (see below).
7. **Charts**: Basic Stats (result shown in the Tables tab), Histogram, Scatter Plot with a trend line; Basic Stats and
   Histogram can also take an attribute of the block model (active blocks only).

3D controls: left button rotates, right/middle button (or Ctrl+left) pans, wheel zooms, double click = Fit.
The toolbar offers save/open of the settings (JSON), Clear 3D (brush) and the Top / Bottom / Left / Right / Isometric
views. *Model background theme* and *Background Color* style the 3D, 2D and chart canvases.

## What is documented by the video and what is my decision
| Area | Status |
|---|---|
| Panel, 4 tabs, theme, background colour, groups, input from QGIS layers | documented |
| Topography from X/Y/Z, sections, Collar/Survey/Geology/Assay roles, Numeric/Categoric, Get Data/Plot | documented |
| DXF wireframe import, chronology + Build Model, Basic Stats/Histogram/Scatter | documented |
| Grade Shells, lithology selection (Deposit/Vein), hole names, several assay fields | only planned by the author - **implemented as an experiment** (Grade Shells, Lithologies, Hole names); several assay fields are not |
| Block Models | not shown in the video - **implemented from a written design** (see the Block Models section) |
| Model algorithm, meaning of Top Cut, Section Depth, dip convention | **unknown -> my choice** (below) |

My choices:
* **Implicit model** - cumulative indicator RBF (kernel phi(r)=r + linear trend), isosurface by marching tetrahedra,
  body of unit k = {f_k>0} and {f_(k-1)<=0}, clipped from above by the topography (without a topography, by a plane
  at the level of the highest collar). Faults, explicit contacts and uncertainty are not supported. Repeated
  occurrences of a unit in a hole are tolerated (unlike the original) but reduce the quality.
* **Top Cut** = values above the limit are replaced by the limit (*cap*); can be switched to *exclude*.
* **Section Depth** = the section bottom lies this far below the lowest topography point along the trace.
* **Dip**: default -90 = vertically down (switch in *Drillhole Tables*); azimuth is measured from north, clockwise.
* Coordinates are used as they are - **no CRS transformation** (a warning is shown when the layer CRS differs from the
  project CRS); all inputs must share one CRS.

## Block Models
Grid and storage: an axis-aligned grid defined by the **centre of block (0, 0, 0)**, block size and block counts. Blocks
are stored as flat columns (`attributes[name]` of length nX x nY x nZ, index `iz*nX*nY + iy*nX + ix`), not as objects.
Limit: 2,000,000 blocks. Grid rotation is reserved in the data structure but not supported yet.
* **Grid Definition**: *Fit Extent* from the drillholes, topography or geological model (+ half a block of padding);
  nX/nY/nZ and dX/dY/dZ follow each other once an extent is fitted. *Create Empty Grid* can clip the blocks above the
  topography: blocks whose centre is above it become inactive ("air") and every other block stores the exact share
  of its volume below the topography (`volume_fraction`), which is used for the tonnage.
* **Assign & Estimate**: *Assign Geology* sets `lithology` from the RBF model (same cumulative-indicator field as the
  model, classified at the block centres) or `domain` from a closed mesh in the 3D scene (wireframe, grade shell,
  lithology or model body; ray casting, **open meshes give unreliable results**). Sub-sampling 2x2x2 / 3x3x3 uses the
  majority vote / the share of points inside. *Estimate Grade* runs IDW from the assay interval midpoints (top cut
  as in Charts, power, search radius, min/max samples, optional restriction to the block's lithology) in the background.
* **Display & Filter**: colour by Active / Lithology / Domain / any numeric attribute; grade cut-off; slice mode
  (X slice, Y slice, Z bench); render modes solid outer shell (faces between visible neighbours are never drawn),
  wireframe boxes, centroids. Above 15,000 visible blocks without a slice the viewer switches to centroids automatically.
  Visible blocks are also drawn behind the sections in the 2D View (blocks within the buffer, option *Show in 2D View*).
* **Summary & Export**: *Resource Summary* (blocks, volume, density, tonnage, tonnage-weighted mean grade, contained
  metal = sum of tonnage x grade; optionally grouped by lithology/domain and for several cut-offs), *View Block Table*
  (limited to ~100,000 cells) and *Export CSV* (UTF-8).

Measured on the sample data (core only, 61,560 blocks, 3,420 assay samples): clipping 0.03 s, lithology
assignment 1.7 s with NumPy / 2.5 s in pure Python, IDW 0.4 s with NumPy / 1.4 s in pure Python, outer shell 0.03 s.
Large grids and many samples take longer in pure Python; the heavy steps run in the background and can be cancelled.

## Topography sources
* **DEM**: elevation from band 1, resampled to *Grid cells*; holes in the data are filled with the neighbour average.
* **Point cloud**: read through `QgsPointCloudLayerExporter` (at most *Max points* points; the layer needs a finished
  index). **This path is untested** - on error the plugin shows the reason and suggests converting to a DEM.
* **Point table**: X/Y/Z fields or the geometry of a point layer.

## Optional NumPy acceleration
`core/accel.py`: the RBF solver (`np.linalg.solve`) and the field evaluation on the grid are vectorised; the result is
identical to pure Python (difference ~1e-13). With NumPy, 3x more control points are allowed (more accurate model).
Switch: *Use NumPy when available* in the *Settings* tab. Marching tetrahedra, desurvey and IDW stay in pure Python.
On any NumPy error the computation is repeated in pure Python (a note goes to the Log Messages).

## Limitations
* The 3D viewer is software-rendered (QPainter): tens of thousands of triangles are fine; while rotating it draws a
  simplified version (coarse topography mesh, skipped triangles are covered by thick outlines).
  The *Fine* resolution can take tens of seconds (it runs in the background and can be cancelled).
* Pure-Python RBF solver: ~180-380 control points (3x more with NumPy); the data are thinned.
* DXF: ASCII only (3DFACE, POLYFACE/POLYMESH, LINE, POLYLINE, LWPOLYLINE); files over 500 MB are refused.
* The 2D View shows the section, the topography profile and holes within the given buffer; drawing in a section and
  feedback into the model are not available.

## Security and robustness
* The plugin opens no network connections and runs no external programs; files are read/written only through paths
  chosen in file dialogs.
* Settings JSON is validated (types, finite numbers, colours); invalid items are skipped and reported.
* User data shown in the message bar is HTML-escaped; status labels are plain text.
* Guards against resource exhaustion: DXF size limit, capped number of samples per interval and per block sub-sampling,
  capped table preview and block drawing.
* CSV export prefixes text cells that start with `=`, `+`, `-` or `@` with an apostrophe (spreadsheet formula injection).

## Development: tests, checks and the project map
Developer files are kept **outside** the plugin folder, beside it (the plugin folder contains only what belongs to the QGIS
repository): `tests/`, `tools/`, `ARCHITECTURE.md`, `CHECKS.md`, `PROJECT_MAP.md`, `ruff.toml`, `.flake8`.
Everything runs without QGIS and without any package, from the development folder: `python tools/run_all.py`.
* `tests/test_core.py` (computational core), `tests/test_translations.py` (Czech catalog), `tests/test_gui_smoke.py` (GUI built
  with stand-ins from `tests/qgis_stub.py` - construction and pure logic only), `tests/test_tools.py` (the checkers themselves).
* `tools/check_code.py` - Flake8 / Ruff-like style rules, a Bandit-like security subset, dead code detection and the layer rules;
  the project is kept at 0 findings. Rule table and how to extend it: `CHECKS.md`. Real Ruff / Flake8 / Bandit are run too when installed.
* `ARCHITECTURE.md` (concepts, conventions, recipes) and `PROJECT_MAP.md` (generated: every file, who imports whom, where each
  class / function / button handler is, which test covers which module). Regenerate the map with `python tools/project_map.py`;
  `run_all.py` and `tests/test_tools.py` fail when it is out of date.
The GUI itself has not been exercised inside QGIS by these tests.

## Changelog
* **0.6.2** - developer files moved out of the plugin folder (beside it); QGIS 4 fix (`QgsTask.Flag.CanCancel`), tests no longer use `assert`, sample data generator without the `random` module.
* **0.6.1** - developer tooling: `tools/check_code.py`, `tools/project_map.py`, `tools/run_all.py`, `ARCHITECTURE.md`, `PROJECT_MAP.md`,
  `CHECKS.md`; the GUI stub tests moved into the project (`tests/test_gui_smoke.py`).
* **0.6.0** - Settings tab with a gear icon: interface language (English / Czech / automatic) remembered across sessions,
  remembered theme / window / folders, NumPy and rotation-quality settings, message options, reset to defaults; run-time
  translation of the whole interface; `tests/test_translations.py`.
* **0.5.0** - open CSV / TSV / Excel / ODS / GeoJSON / GeoPackage / Shapefile / DBF / DEM / LAS files directly from the layer
  selectors; OBJ / STL / PLY wireframes; `changelog` added to `metadata.txt`.
* **0.4.1** - code audit: dead code removed (unused `categorical_attributes`, `Accordion.setCurrentIndex/currentIndex`,
  `SectionData.depth`, `Trajectory.total_depth/warnings`, `DxfResult.counts`, the DXF writer moved into the tests, alias
  helpers); CSV export neutralises spreadsheet formula injection (`=`, `+`, `-`, `@`); sub-sampling is capped at
  5,000,000 points; drawing is capped (solid faces up to 100,000 blocks, nothing above 300,000); DXF size limit lowered
  to 150 MB; cut-offs are validated (finite, at most 50); a stale Color By choice falls back to Active.
* **0.4.0** - Block Models (grid, topography clipping, geology assignment, IDW estimation, display, resource
  summary, CSV export), block attributes in Basic Stats / Histogram, per-triangle colours in the 3D viewer.
* **0.3.0** - the whole plugin translated to English; Block Models text; "Model background theme" label; native QGIS
  colour button and "Select Color" dialog; icons and section headers redrawn after the original; fixed semi-transparent
  triangles while rotating the topography (coarse LOD mesh + thick outlines for skipped triangles).
* **0.2.x** - stand-alone window, custom collapsible menus, DEM / point cloud topography, icons, many robustness and
  security fixes, optional NumPy, QGIS 4 only.
* **0.1.x** - first reconstruction, code-review fixes.
