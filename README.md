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
Switch: *Use NumPy when available* in the *Settings* tab. Marching tetrahedra and desurvey stay in pure Python; IDW, the experimental variogram and the small kriging systems use NumPy when it is available.
On any NumPy error the computation is repeated in pure Python (a note goes to the Log Messages).

## Limitations
* The 3D viewer is software-rendered (QPainter): tens of thousands of triangles are fine; while rotating it draws a
  simplified version (coarse topography mesh, skipped triangles are covered by thick outlines).
  The *Fine* resolution can take tens of seconds (it runs in the background and can be cancelled).
* Pure-Python RBF solver: ~180-380 control points (3x more with NumPy); the data are thinned.
* DXF: ASCII only (3DFACE, POLYFACE/POLYMESH, LINE, POLYLINE, LWPOLYLINE); files over 100 MB are refused.
* The 2D View shows the section, the topography profile and holes within the given buffer. Interpretation points and
  contact lines drawn there feed the model as control points, but faults, unconformity rules and the "which side of
  the contact" direction (only the unit order of the chronology) are not modelled; control points are interpolated
  within the smoothing of the RBF, so very dense or contradictory points make the surface wavy.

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
* **0.8.7** - **QGIS API paths**: the point cloud is exported by `QgsPointCloudLayerExporter` in a background task that can be cancelled (`QgsFeedback`), after checking that the layer is valid and indexed, with the Qt6 scoped and the older flat enums and the signatures of older versions handled (`gui/qgis_compat.py`, tested with fake classes); the callbacks of every `QgsTask` run guarded, so an exception becomes a message and never reaches QGIS; progress is reported at most ten times a second and the worker gives the GIL to the interface; `.ods` is read in pure Python (DOCTYPE / entities refused, size and repetition limits) and `.xls` through `xlrd` when GDAL lacks the ODS / XLS drivers (`core/spreadsheet.py`, temporary CSV copy). **Reprojection** (Data card, *Reproject inputs to the project CRS*, on by default): collar X / Y, topography points, DEM (grid laid in the project CRS and sampled) and point clouds are transformed to the project CRS when their CRS differs; off = warning only. **Large data for the RBF**: `core/rbf.py` `PartitionRBF` (partition of unity: median split into patches of ~250 points, a local RBF per patch, Wendland C2 weights, 60 % overlap) is used by *RBF solver* Automatic / Local, and the data are no longer thinned hard (up to 6x the old limit, finer cells); 12,000 samples of a layered model are solved in half a second; *Global* keeps the old behaviour; an explicit resolution pair is now respected by the block classifier too. **Remaining time** (`core/progress.py`): the status line shows "about 2 min 10 s left" for background tasks (blend of the average and the recent speed, smoothed). Also fixed: `build_stratigraphic_model` ignored the new RBF option and a resolution pair, and the dense solve falls back to least squares for singular systems.
* **0.8.6** - third code review (`chyby_implicit_1.txt`); most of its suspicions repeated the previous list, the new ones were checked in the code. Fixed: **IDW** - weights are now computed relative to the nearest sample, because with a high power (up to 50) and a sample almost on the block centre `1 / d^p` underflowed to 0 (a `ZeroDivisionError`) in pure Python and overflowed to `inf` / `nan` with NumPy; **thin_points** - when the thinning cannot reach the limit (more labels than allowed) it now keeps an even stride over the whole list instead of cutting off its tail; **tr_msg** - templates are only tried for messages up to 400 characters (a near-miss on a long text with four placeholders took 0.1-0.6 s). Checked and not changed: the window flags and the `visibilityChanged` signal (defined and emitted by the window), nested rings in `group_rings`, the block origin after a size change, `QgsSettings.remove`, the colour cache of body cuts in 2D, the `%` formatting and line length (not selected in `ruff.toml`).
* **0.8.5** - **HELP.md**: an English user guide in the plugin folder (import and the supported formats, every card, the 3D and 2D views, a workflow, troubleshooting), opened from **Settings > Help > Open Help**. Review fixes (`chyby_implicit.txt`): the interpretation of the project is loaded once at start (it was reloaded and the `readProject` signal connected again at every language change); STL and PLY files are read with a bounded read (like DXF); DXF polygon meshes no longer create degenerate triangles; header detection copes with empty cells; opening several files no longer uses up a role for a file that failed and removes a layer it added but could not use; `find_loaded_layer` survives unreachable paths; the topography interpolation no longer rebuilds the whole neighbourhood at every ring (and stops at the data extent), which was very slow over empty areas; `surface_heights` uses a relative tolerance for vertical triangles (coordinates in the millions); IDW power is limited to 50; the variogram tolerance is validated; chart axes cope with second-axis-only series; the status line is plain text; translated window titles and placeholder texts; failed background tasks always name a reason.
* **0.8.4** - **several elements at once**: in *Assay Fields* tick *More elements* (or *Tick All Elements*); Get Data loads them all from the table in one pass (`DrillholeData.analytes`) and *Active element* switches between them (plot, variogram, compositing, charts) without reloading or re-mapping; the estimation, compositing and grade shells read from the loaded elements (an element that was not ticked is read on demand). **Detection limits** (`core/assays.py`): `<0.01` / `< 0,02` become *factor* x the limit (default 0.5 = half), `>100` become the limit x a factor (default 1), `ND` / `BDL` without a number use *Limit for ND / BDL* (0 = skipped), negative values are skipped or read as `<|value|`, decimal commas are understood; every replacement is counted and reported per element at Get Data. **Intervals**: overlapping intervals and gaps of the geology and assay tables are reported at Get Data and listed by *Check Intervals* (hole, problem, from, to, previous interval); *Overlapping intervals* = keep / trim the later interval / drop the later interval. The detection settings apply when the data are read (a warning appears when they changed afterwards). Review: Ruff B905 (`zip` without `strict=`) and Flake8 style findings (E127 / E301 / E303 / E305 / E306) fixed; `tools/pystyle.py` adds a pycodestyle subset to `tools/check_code.py`; the clipping controls of the 3D view are folded behind a *Clip planes* button and the interpretation toolbar shows its unit boxes only while interpreting. Real Ruff / Flake8 / Bandit were not available in the build environment - run them on your machine too (`ruff check .`, `flake8`, `bandit -r implicit_modeller`).
* **0.8.3** - interpretation in 2D sections (feedback into the model). In the 2D View choose *Interpret*: *Unit point* (a click says "this place is unit X") or *Contact point / line* (clicks build a polyline = the boundary between the upper and the lower unit; a double click, a right click or Enter finishes it, Backspace removes the last vertex, Esc cancels; dragging still pans). The clicks are converted to 3D (the section knows where its trace is), saved in the QGIS project (and in the settings JSON), shown in the 3D scene (crosses and lines, group *Interpretation*) and in every 2D section within the drillhole buffer, so crossing sections show each other's interpretation. They enter the RBF of the *Geological Model*, the *Lithology Body* and the block lithology (*Assign Geology* > RBF) as **extra control points that are never thinned out** (`core/interpretation.py`, `core/modelling.py`): a unit point is inside the indicators of its unit and older, a contact lies on the surface of the indicators between its two units (value 0, also when the units between them are absent), a contact line is resampled every 1/80 of the model size, data points at exactly the same place are overridden. *Use the interpretation in the model* (Geological Models > Interpretation Points) switches it off; items with a unit that is not in the chronology are reported and ignored. The surface follows the points within the RBF smoothing (a very dense or contradictory set makes it wavy); `tests/test_interpretation.py` checks that a contact line moves the surface to the line and that NumPy and Python agree.
* **0.8.2** - advanced 2D sections. **Polyline sections**: a section trace may bend; the 2D view shows it unfolded (distance along the trace) with dotted *bend* marks. *Section from Holes* (Drillholes) builds a section through the ticked collars - tick them in the list or take them from the selection in the Collar layer in the QGIS map - joined in the order of ticking, as a nearest chain or along the main direction of the group; the section bends at every hole. **Bodies and shells in 2D**: the geological bodies and grade shells that are ticked in the 3D list are cut by the section (every straight part separately, so a body is cut exactly at a bend) and drawn as closed coloured polygons with an outline (holes of hollow bodies stay empty); *Bodies / shells* switches them. **Tie-lines**: where the trace of another section crosses this one a dashed vertical line is drawn with the name of the other section and the distance along it; a *Plan inset* in the corner shows the trace, its start and the crossings (*Tie-lines*, *Bends*, *Plan inset* switches). **Export**: *SVG...* and *PDF...* (and the 2D list menu) save the section as a vector drawing with light colours; *To QGIS Map...* adds layers to the QGIS project (group named after the section): the unfolded section placed at a chosen X / Y with a vertical exaggeration (bodies as polygons, topography, drillholes, bends, tie-lines; optionally blocks) and the plan layers (trace, crossings) in the real coordinates. The layers are memory layers (right-click > Make Permanent); colours come from the `color` field. New: `core/section.py` (mesh_section, section_crossings, trace_through_holes), `core/sectionlayers.py`, `gui/section_panel.py`, `tests/test_sections.py`. Limits: a drillhole is projected to the nearest part of the trace (a deviated hole across a bend may be drawn wrongly), a body is cut only if its mesh is closed (open meshes give lines), the SVG / PDF always fits the whole section.
* **0.8.1** - quality of closed 3D bodies. **Mesh Quality** (Wireframing): *Check Mesh* reports open (boundary) edges and loops, non-manifold edges, degenerate and duplicate triangles, edges with conflicting orientation and inverted normals (signed volume), and marks the problem places as thick coloured lines in the 3D scene (red = open, magenta = non-manifold, blue = conflicting orientation, orange = degenerate triangles; *Clear Highlights* removes them). *Repair Mesh* makes a repaired copy: welds coincident vertices, removes degenerate / duplicate triangles, makes the orientation consistent and outward, and closes holes (ear clipping for holes up to 300 edges, a fan around the centre up to 5,000; larger and pinched holes are left open and counted). **Before Assign Geology and Clip Blocks / Clip Model Objects by a mesh** the mesh is checked; with *Repair meshes before the calculation* (default on) a repaired copy is used for the calculation - the mesh in the scene is not changed - otherwise the problems are reported as warnings. The Data card shows the same problems. **Isosurfaces** (`core/isosurface.py`): the marching tetrahedra output is welded, cleaned of sliver triangles and consistently oriented (before, the triangles of the different tetrahedron cases were not oriented the same way), and *Mesh smoothing* (None / Light / Medium / Strong) applies Taubin smoothing: the volume is kept (a correction along the normals, relative change below 0.001 %), no vertex moves more than half a grid cell and open boundaries stay fixed. Bodies from isosurfaces are drawn with smooth (Gouraud) shading in the Z-buffer image. New: `core/meshquery.py` (analyze_mesh, weld_vertices, orient_consistently, vertex_normals ...), `core/modelling.py` (repair_mesh, fill_holes, prepare_for_inside), `gui/mesh_panel.py`, `tests/test_mesh.py`. Limit: self-intersections of a mesh are not detected, and holes are filled flat (a non-planar hole gets a planar patch).
* **0.8.0** - 3D viewer. **Z-buffer** (new `core/zbuffer.py`, NumPy): the full image has exact depth in every pixel, so intersecting bodies, boreholes inside surfaces and sections show correct contacts; translucent surfaces are blended in exact depth order (an A-buffer, the exact result that depth peeling approximates); lines are ribbons in the same depth test. The *Depth* box above the 3D view chooses Painter (fast), Z-buffer or Z-buffer smooth (2x); while rotating, without NumPy and for scenes over 1.5 million triangles / lines the painter's algorithm is used (with a message). **Clipping planes**: *Clip X / Y / Z* with a slider and the kept side (>= / <=) really cut the triangles and lines, so the inside of closed bodies can be inspected; *Cut outline* draws a line where a plane cuts a surface. **Saved views**: *Save View* stores the camera and the clipping planes under a name (kept in the QGIS project and in the settings JSON), choose it in *Saved views* to restore it. **Export Image...** saves the 3D view (with axes and legend) as PNG / JPEG at 1x, 2x or 4x, optionally with a transparent background. Limits: clipped closed bodies are not capped (hollow shell + outline), picking ignores the planes.
* **0.7.1** - code review fixes. DXF: bounded read (limit 100 MB, no size check that the file could outgrow), `nan` / `inf` coordinates become 0, UTF-16 / binary content is refused. PLY: damaged vertices are counted and their faces dropped (no silent zero vertex). OBJ export: valid object name. Block grid counts must be integers. Drillholes: a ~180 degree turn between stations no longer throws the hole out of the model. Estimation: samples with NaN / inf are dropped identically with and without NumPy. Tables: header detection of a headerless table with a text column, decimal comma checked in the first line of a bare list, `;` preferred over `,` when the commas are only decimal commas. Opening files: an already loaded file is matched by its whole path (not a substring), sheet names with `|` or quotes are refused. Interface: names from the user's data (columns, attributes, objects) in combo boxes are no longer translated; file write errors (locked file, no permission) give a readable message and the 3D / 2D list menus are guarded; settings files over 5 MB are refused; triangles with invalid indices are dropped before drawing. Docs / tools: README and metadata corrected, unclosed files in the tools and tests, new regression tests.
* **0.7.0** - the Settings card now sits in the left panel under Charts. **Data card** (first section): every input (topography, Collar, Survey, Geology, Assay, wireframes, block model) with state, source, record counts, warnings (other CRS, unselected / text fields, open meshes, loader warnings) and Table / Reload / Replace buttons; supported formats are listed in the card, the file buttons and the hints; *Open Files...* assigns roles to several files at once; *Check Inputs* and Get Data list every missing required field; tips for decimal commas and spaces in numbers. **Compositing** (Drillholes) with gap, short-end and coverage rules. **Grade Estimation**: IDW, nearest neighbour and ordinary kriging (variogram model, *Suggest from Data*), anisotropic search ellipsoid (azimuth, dip, pitch, ratios), several assay fields per run, optional composites. **Clip Blocks** and **Clip Model Objects** by a closed mesh or the side of a surface. **Charts**: variogram, box plot (per lithology / domain), cumulative curve, grade-tonnage curve with cut-offs. **Compare Grades** (several attributes / methods x group x cut-off). Details of the geostatistics: kriging is point kriging at block centres; the ellipsoid is applied by transforming coordinates; new tests in `tests/test_geostats.py`.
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
