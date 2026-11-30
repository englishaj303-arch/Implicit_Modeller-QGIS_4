# Implicit Modeller – plugin for QGIS 4

Plugin created according to the video demonstration and functional specification. **It is not a copy of the original code** - the algorithms are our own. It has **no mandatory dependencies** (only Python and Qt/PyQt shipped with QGIS). **NumPy** (part of QGIS) is used automatically to speed up modeling if available; otherwise, or in case of any NumPy error, the calculation is run in pure Python.

## Installation

1. Copy `the implicit_modeller `folder to your QGIS profile ( *Settings → User Profiles → Open Active Profile Folder* → `python/plugins/ `) or install the ZIP via *Plugins → Manage and Install Plugins → Install from ZIP* .
2. Enable the "Implicit Modeller" plugin (it is marked as experimental). The window will open with the *Plugins icon/menu* (a separate modeless window above QGIS, similar to the 3D map window).

## Test data

`sample_data/ `contains synthetic data (36 wells, 5 units, topography). Load CSV via *Add Delimited Text Layer* → **No geometry (attribute only table)** + turn on **Detect field types** (coordinates must be numeric). Name the layers `Topo `, `Collar `, `Survey `, `Geology `, `Assay `– fields will be mapped automatically. New data: `python sample_data/make_sample_data.py `.

## Work progress

1. **Topography** : layer + X/Y/Z (possible also point geometry) → *Generate Topography* .
2. **Create Section** : click on the route points in 3D (snap to vertices, Shift = off; right click / Enter = finish, Esc = cancel). The section is displayed in 3D and 2D, it is cut off from above by the topography.
3. **Drillholes** : assign tables and fields → *Get Data* (downhole survey, minimum curvature, in background) → *Plot Drillholes* (Categorical = lithology, Numeric = assay, mutually exclusive).
4. **Wireframing** : DXF import; *Grade Shells* and *Lithologies* (see below).
5. **Geological Models** : sort *Chronology* (youngest at the top) → *Build Model* .
6. **Charts** : Basic Stats (result in the Tables tab), Histogram, Scatter Plot with trendline.

3D control: left button rotates, right/middle (or Ctrl+left) scrolls, wheel zooms, double-click = Fit.

## What is evidenced by the video and what is my decision?

| Region | State |
| --- | --- |
| Panel, 4 tabs, Theme, Background Color, groups, input from QGIS layers | documented |
| Topography from X/Y/Z, Sections, Rolls Collar/Survey/Geology/Assay, Numeric/Categoric, Get Data/Plot | documented |
| Import DXF wireframe, chronology + Build Model, Basic Stats/Histogram/Scatter | documented |
| Grade Shells, lithology selection (Deposit/Vein), well names, multiple assay fields | author just planned – **implemented as an experiment** (Grade Shells, Lithologies, Hole names); more assay fields not |
| Block Models | author not shown – only inactive bookmark |
| Model algorithm, meaning of Top Cut, Section Depth, Dip convention | **unknown → my choice** (below) |

My choices:

- **Implicit model** – cumulative indicator RBF (kernel φ(r)=r + linear trend), marching tetrahedra isosurface, unit body = {f\_k\>0} ∩ {f\_(k-1)≤0}, topographic cut (without topography, plane at the level of the highest collar). Breaks, contacts and uncertainty are not supported. Repeated occurrences of a unit in a well do not matter (unlike the original), but they degrade the quality.
- **Top Cut** = values above the limit are replaced by a limit ( *cap* ); can be switched to *exclude* .
- **Section Depth** = the bottom of the section lies this value below the lowest point of the topography along the route.
- **Dip** : default −90° = vertically down (switch in *Drillhole Tables* ); azimuth from north clockwise.
- Coordinates are taken as is - **no CRS conversion** ; all inputs must be in the same CRS.
- The message texts are in Czech, the names of the control elements are in English as in the original.

## Limitations

- The 3D viewer is software (QPainter): it handles tens of thousands of triangles, simplifies when rotating. *Fine model resolution* can take tens of seconds (runs in the background, can be canceled).
- Pure Python RBF solver: limited to \~180–380 control points (data is thinning).
- DXF: ASCII only (3DFACE, POLYFACE/POLYMESH, LINE, POLYLINE, LWPOLYLINE).
- 2D View shows the section, topographic profile and boreholes in the specified buffer; section drawing and feedback to the model are not available.

## Tests

`python tests/test_core.py `– tests the computational core outside of QGIS (desurvey, topography, sections, model with hold-out validation, grade shell, DXF, statistics).

## QGIS version

**QGIS 4 (Qt6/PyQt6) only** : `qgisMinimumVersion=4.0 `, `qgisMaximumVersion=4.99 `. QGIS 3 / Qt5 support has been intentionally removed.

## Changes in version 0.1.1

- **Sections** : deleting a section in the 2D list or 3D list now deletes the 3D object, 2D view, and record at once; *Clear 3D* also clears the 2D section list.
- **The Lithology model** no longer accumulates bodies with the same name when re-running.
- **Numeric plot** : treated with division by zero when all assay values have the same value.
- **Load configuration** : validation of structure, colors, numbers and combobox items; invalid items are skipped and listed.
- **Graphs and 2D view** : protection against empty data (histogram, slice without samples), axis labels according to text width, scatter draws max. \~20,000 points.
- **Core** : duplicate depths in Survey are merged; marching tetrahedra are NaN-resistant; DXF has safe fallback encoding and reports progress; OBJ export will not allow inserting lines over a name.
- **Performance and code cleanliness** : reading attributes via array indices, imports at the beginning of files, no `except: pass `, CSV writing in UTF-8, renamed ambiguous variables, `ruff.toml `, cleaned up tests + new regression tests.

## Changes in version 0.1.2

- **Loading configuration** : `FieldCombo.set_by_name `did not return a value, so all fields were skipped when loading JSON - fixed.
- `LayerCombo `disconnects itself from project signals after destroying the dock (disabling/enabling the plugin); `unload() `also disconnects `visibilityChanged `.
- *Grade Shells* / *Model Lithology* can also be canceled during the mesh creation phase.
- Protections: `nice_ticks `(infinite loop, NaN/inf), `fmt_num(inf) `, unknown Top Cut mode → `ValueError `, negative Section Depth → 0, zero spacing in `position_at `, degenerate topography, empty `_idw `, POLYMESH dimension mismatch in DXF is reported with a warning.
- Removed unused import in `rbf.py `.

## Ideas for optional dependencies (not yet implemented)

The base will remain dependency-free; demanding parts could have *optional* acceleration that is only turned on when the library is available:

- **NumPy** (QGIS provides it): RBF solver and gridded field evaluation (order of magnitude 100x faster, thousands of control points, fine resolution), IDW topography, desurvey, statistics.
- **SciPy** (may not be in QGIS): `RBFInterpolator `/ `cKDTree `/ `Delaunay `– more accurate topography (TIN), local RBF for big data.
- **scikit-image / PyVista(VTK)** : smoother isosurfaces (marching cubes) and true GPU 3D view with Z-buffer.
- **ezdxf** : robust DXF (binary, MESH, blocks). **LoopStructural** : modeling with breaks and real stratigraphic logic.

## Changes in version 0.1.3

- **QGIS 4 only** : removed Qt5 fallback for `QAction `, `supportsQt6 `as well as 3.x support.
- **Optional NumPy** ( `core/accel.py `): RBF solver ( `np.linalg.solve `) and grid array evaluation are vectorized; the result is identical to pure Python (difference \~1e-13). With NumPy, 3x more control points are allowed (more accurate model). *Use NumPy switch* in *Geological Models → Model Type* ; if NumPy fails, the calculation is repeated in pure Python (written to Log Messages). Marching tetrahedra, desurvey and IDW remain in pure Python.
- **Lifecycle** : `plugin.unload() `calls `dock.shutdown() `– cancels the running task, disconnects `LayerCombo signals `, callbacks of the completed task no longer touch the destroyed widgets.
- **DXF** : triangular `3DFACE `without codes 13/23/33 no longer creates a false vertex at the origin.
- **Histogram** : constant large values (e.g. 1e16) no longer cause division by zero.
- `sample_geology `rejects a negative step; `load_survey `ignores empty HoleID; duplicate names in the chronology are merged.
- **Topography** : `_idw `does not return NaN for sparse data, but searches all points; the topography height in the grid is calculated only once.
- **GUI** : Interval grade shells must be positive; `View Table `limits the number of cells (\~100,000); 2D view zoom has limits; picking in 3D skips objects that the ray passes (AABB test); added `.flake8 `.
- `The Lithology model `intentionally samples all lithologies – the other units are needed as negative examples of the indicator.

## Changes in version 0.1.4 (code revisions, security)

Checking with Flake8/Ruff/Bandit rules (custom AST check - the tools themselves were not available in the environment) and manual security reviews.

- **Overflow resistance** : DXFs over 500 MB are rejected before being loaded into memory; the number of samples per well interval is limited (a giant interval like 0–1e9 no longer exhausts memory).
- **Text display** : status bar and table title are plain text; text in message bar is escaped (layer names/errors from data cannot be interpreted as HTML).
- **Loading configuration** : rejecting infinite/NaN values and booleans as numbers; file read error is chained ( `raise … from `).
- **Code** : removed `try/except/pass `and `try/continue `(replaced with `contextlib.suppress `or explicit logic), lambda in pivot loop, unused imports and variables, ambiguous name `l `, all `open() `have `encoding="utf-8" `, lines over 120 characters wrapped, tests without `try/except/pass `( `expect_error `).
- New regression tests: giant well interval and DXF size limit.

## Changes in version 0.2.0

- **Separate window** instead of a docking panel ( `gui/window.py `, class `ImplicitModellerWindow `): modeless window above the main QGIS window, closing it only hides it (data and models remain), actions in the menu/bar are synchronized.
- **Rollover menus** rewritten from `QToolBox `to custom collapsible sections ( `gui/accordion.py `) in the sliding panel; they have icons and work nested.
- **Empty drop-down lists** : layer lists previously only offered vector tables, so with DEM and LAS in the project they were empty (an empty list does not expand). They now show an explanatory line and:
    - **Topography** can handle **DEM (raster)** , **point cloud (LAS/LAZ)** and X/Y/Z point table; controls are enabled depending on the layer type.
    - The DEM is resampled to a grid *of Grid cells* (height from zone 1, holes are filled with the diameter of the neighbors).
    - Point cloud is read via `QgsPointCloudLayerExporter `(maximum *Max points* , layer must have a ready index). **This method is not yet tested** - in case of an error, the plugin will display the reason and recommend converting to DEM.
    - If the CRS of the layer and the project are different, a warning is displayed (the coordinates are not converted further).
- **The icons** ( `icons/*.svg `) mimic the original: circular badges Topography, Drillholes, Wireframing, Geological Models, Block Models, Charts and in the toolbar a floppy disk, a folder, a brush (Clear 3D) and four cubes (top, bottom, left, right view) + isometric view. They are generated by `icons/_make_icons.py `.

## Changes in version 0.2.1

- **Grade Shells** : assay data is loaded and checked immediately (empty data, invalid intervals, no threshold in data range → understandable error instead of empty result); warnings from loading go to Log Messages.
- **DXF** : the reader will realign itself after a blank/corrupted line (shift by 1 line), so that one bad line does not break all subsequent code-value pairs.
- **Topography from DEM** : infinite values are considered missing. **Section** : route is validated (points `(x, y, z) `, finite numbers).
- `to_float `rejects boolean values; `nice_ticks `handles extremely small spans; `ChartCanvas `does not fail on empty scatter; "Zoom to" uses the actual field of view ( `FOV `).
- `LayerCombo `does not emit a signal when constructed; `ruff.toml `: `target-version = "py311" `.
