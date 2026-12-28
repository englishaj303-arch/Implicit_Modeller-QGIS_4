# Implicit Modeller - User Guide

Plugin for QGIS 4 - version 0.9.4 - from importing data to working with every card

## 1. What the plugin does and what you need

Implicit Modeller builds a **3D geological model** (unit bodies, lithologies, grade shells), a **block model with grade
estimation** and **2D sections** from drillhole data and topography. It works in its own window on top of QGIS
(similar to a 3D map).

* Requires **QGIS 4** (Qt6). No other libraries are mandatory. **NumPy**, **SciPy** and **Shapely** (shipped with most QGIS
  installations) are used when present; without them the plugin runs its own pure Python code (slower). See 4.9.
* **Installation:** *Plugins > Manage and Install Plugins > Install from ZIP*, or copy the `implicit_modeller` folder
  into `python/plugins/` of your QGIS profile, then enable the plugin (it is flagged experimental). The window opens
  from the toolbar icon or from the *Plugins* menu.
* **Sample data** are in `sample_data/` (36 holes, 5 units, topography): `collar.csv`, `survey.csv`, `geology.csv`,
  `assay.csv`, `topo.csv`.

> **Coordinate systems:** the model works in the **project CRS**. With **Reproject inputs to the project CRS** (Data card,
> on by default) a layer whose CRS differs from the project CRS is transformed when it is read: the collar X / Y, the
> topography points, a DEM raster (every grid node is looked up in the raster) and a point cloud. X / Y fields of a table
> are taken to be in the CRS of the layer; tables without a CRS (for example a CSV) are not changed. With the option
> switched off only a warning is shown. Wireframe files (DXF, OBJ, STL, PLY) carry no CRS and are used as they are.

## 2. The window

**Top:** the tool row over the whole window: save / load settings, clear 3D, the standard views, Front, Fit, Section
Color, Section Depth, model background theme and colour; below it Depth, Clip planes, Saved views, Export Image and
**Layers**. On a narrow window the rows wrap.

**Left** is a narrow column of cards: *Data, Topography, Drillholes, Wireframing, Geological Models, Block Models,
Charts, Validation, Settings*. The settings of the open card are in a panel that slides out beside the column; it is as wide as
its content needs and can be resized by dragging its edge. Click the open card again (or press Esc) to close the panel
and give the room to the views.

Tick **Layers** to see the lists of the 3D layers and of the sections under the views (show / hide, right-click menus,
export of a section).

**Right** are the tabs:

| Tab | Content |
|---|---|
| **3D View** | the 3D scene: topography, holes, bodies, blocks, sections |
| **2D View** | the chosen section: topography, holes, blocks, bodies, tie-lines, interpretation |
| **Charts** | histogram, scatter, box plot, cumulative curve, grade-tonnage, variogram |
| **Tables** | result tables (statistics, composites, mesh quality report, resource summary, block table) |

Messages and warnings appear in the QGIS message bar. While a calculation runs in the background, the status line
shows the progress and **the estimated remaining time** ("about 2 min 10 s left"); the Cancel button stops it. The language (English / Czech / automatic) and the look (light /
dark theme, background colour) are set in the **Settings** card.

3D controls: **left button** rotates, **right / middle button** (or Ctrl + left) pans, the **wheel** zooms, a **double
click** fits the view. The toolbar offers Top / Bottom / Left / Right / Isometric views, clearing the scene, and saving
or opening the settings as JSON.

## 3. Importing data and supported formats

### 3.1 What data the plugin needs

| Role | Used for | Required fields |
|---|---|---|
| **Topography** | the terrain surface | a DEM raster, a point cloud, or points with X/Y/Z |
| **Collar** | hole collars | HoleID, X, Y, Z |
| **Survey** | hole deviation (optional; without it holes are vertical) | HoleID, Depth, Dip, Azimuth |
| **Geology** | lithology intervals | HoleID, From, To, Lithology |
| **Assay** | assays | HoleID, From, To, one or more element fields |
| **Wireframe** | ready-made bodies / surfaces | a DXF, OBJ, STL or PLY file |

### 3.2 Supported formats

* **Tables / drillhole data / points:** CSV, TSV, TXT, DAT, XYZ, Excel (.xlsx, .xlsm, .xls), OpenDocument (.ods),
  GeoJSON, GeoPackage, Shapefile, DBF, SQLite (including layer tables without geometry). Many GDAL builds lack the
  `.xls` driver: then `.ods` is read by the plugin itself and `.xls` through the Python package `xlrd` (if it is
  installed; otherwise save the sheet as `.xlsx` or `.csv`). The chosen sheet is read through a temporary CSV copy that is
  deleted when the plugin is unloaded.
* **Topography:** DEM rasters (GeoTIFF, ASC, IMG), **LAS/LAZ** point clouds (the layer index must be finished and the
  number of points is limited), point layers or tables (X/Y/Z fields or geometry). A point cloud is exported in the
  background (the button can cancel it) with `QgsPointCloudLayerExporter` (QGIS 3.28 or newer); an index that is not
  finished yet is reported instead of failing.
* **Wireframes / surfaces:** DXF (ASCII), OBJ, STL (ASCII and binary), PLY (ASCII and binary). Binary DXF is not
  supported (save as ASCII DXF). A DXF file is limited to 100 MB.

The same list is in the **Data** card (*Supported formats*), in the tooltips of the "..." buttons and under the layer
choosers.

### 3.3 How to open data

1. **Layers from QGIS.** Load the file into QGIS (for CSV use *Add Delimited Text Layer*, choose **No geometry (attribute
   only table)** and enable **Detect field types**; coordinates must be numeric). Layers named `Topo`, `Collar`,
   `Survey`, `Geology`, `Assay` are mapped automatically; otherwise choose them in the drop-down lists.
2. **The "..." button next to a layer chooser.** Opens a file directly, adds it to the project and selects it. For
   Excel it asks for the sheet. A file that is already loaded is not added again.
3. **Open Files... (Data card).** Pick **several files at once** and assign a role to each (Collar, Survey, Geology,
   Assay, Topography, or Ignore). Roles are guessed from the file names. The required fields are checked afterwards.

### 3.4 Checking the inputs before a calculation

* **Check Inputs** (Data card) lists all missing required fields at once. **Get Data** does the same before it starts
  reading.
* While reading, the plugin recognises numeric fields that contain text (decimal comma, spaces inside numbers) and
  tells you what to change.
* A value in the Assay field may also be text with a detection limit (see 4.3).

## 4. The cards, one by one

### 4.1 Data - overview of all inputs

The card shows **every input in one place**: topography, Collar, Survey, Geology, Assay, wireframes and the block
model. Each has a state (loaded / selected / missing / not used), the source, record counts and warnings (different
CRS, unselected or text fields, empty layer, open mesh, loader messages).

Buttons: **Table** (opens the attribute table), **Reload** and **Replace...** (swap the file). At the top: **Open
Files...** and **Check Inputs**.

### 4.2 Topography

1. Choose the source: a **DEM raster**, a **LAS/LAZ point cloud**, or a **point table** (X/Y/Z fields or geometry).
2. Press **Generate Topography**. The surface appears in 3D.
3. **Create Section** switches to drawing mode: click the trace points in 3D (snapping to vertices; hold **Shift** to
   switch snapping off; **right click or Enter** finishes, **Esc** cancels). You may click several points: the result
   is a **bent (polyline) section**. The section is clipped from above by the topography.
4. **Section Depth** sets how deep below the lowest topography point on the trace the section ends. **Buffer** sets how
   far from the section holes are still shown.

### 4.3 Drillholes

The card has nested sections:

**Drillhole Tables** - choose the Collar, Survey, Geology and Assay layers (or "..." to open a file). The default dip
convention is **-90 = vertically down** (can be switched). Azimuth is measured clockwise from north.

**Collar / Survey / Geology / Assay Fields** - field mapping. Well named fields are guessed. Each section has a **View
Table** button.

**Assay Fields - several elements at once**

* Set the main field in *Assay*; tick more elements (Au, Ag, Cu ...) in **More elements** (or **Tick All Elements**).
* **Get Data** loads all of them in one pass. Switch between them with **Active element** - no re-mapping, no reloading.
  Plotting, the variogram, compositing and the charts use the active element.
* **Detection limits:** text such as `<0.01` becomes *factor x limit* (default 0.5 = half of the limit), `>100` becomes
  limit x factor (default 1), `ND` / `BDL` without a number use **Limit for ND / BDL** (0 = skipped). **Negative
  values** are skipped or read as `<|value|`. A decimal comma is understood. Every replacement is counted and
  reported per element.
* **Overlapping intervals:** keep and report, trim the later interval, or drop the later interval.
* **Check Intervals** lists overlaps and gaps in the Geology and Assay tables (hole, problem, from, to, previous
  interval). The detection settings apply when **Get Data** runs.

**Compositing** - converts raw intervals to fixed length: composite length, treatment of missing intervals (ignore /
count as zero), the end of a hole (merge / keep / drop), minimum coverage. **Composite Assays** shows the result in the
Tables tab. Tick *Use composites* in the estimation or the variogram to use them.

**Section from Holes** - a section (also a bent one) along a chosen line of holes. Tick the holes in the list or use
**From QGIS Selection** to take them from the Collar layer selection in the map. Join them in the order of ticking, as
a nearest chain, or along the main direction. The section bends at every hole.

**Get Data and Plot Drillholes**

1. **Get Data** reads the tables and computes the trajectories (minimum curvature) in the background. The message
   summarises holes, intervals and elements and warns about problems.
2. **Plot Drillholes** draws the holes. **Categoric** colours by lithology, **Numeric** by the active element (2nd to
   98th percentile range); the two modes are mutually exclusive. Hole names can be shown.

### 4.4 Wireframing

* **Grade Shells** - grade envelopes: grade field, Min, Max and Interval (at most 12 thresholds), **Generate Grade
  Shell**. The shells are translucent.
* **Lithologies** - select lithologies in the list and press **Model Lithology**: a body (a vein, an ore body) is built
  for each selected lithology.
* **External Wireframe** - **Import** a ready-made wireframe (DXF, OBJ, STL, PLY). It appears in the scene and can be
  used as a domain source or as a clipping body.
* **Mesh Quality** - checking closed bodies (see 5.4).

### 4.5 Geological Models

The model is built from the lithology intervals of the holes (a cumulative indicator RBF with an isosurface).

1. Order the units in **Chronology** by dragging - **youngest at the top**, oldest at the bottom.
2. Set **Resolution** (grid coarseness), **Smoothing** (RBF smoothing), **Mesh smoothing** (None / Light / Medium /
   Strong - smoothing of the body surface that keeps the volume) and the **RBF solver**: *Global* uses one dense system
   (the data are thinned to a few hundred or thousand points), *Local (partition of unity)* splits the data into
   overlapping patches of about 250 points that are solved separately and blended - tens of thousands of points can be
   used without thinning them hard. *Automatic* switches to the local solver above about 1,500 control points.
3. **Build Model** creates the unit bodies clipped by the topography.

Also in the card:

* **Clip Model Objects** - clips a chosen body by a closed mesh or by one side of a surface; a clipped copy is created.
* **Interpretation Points** - switches the use of the interpretation drawn in 2D sections on or off as control points of
  the model (see 6.4); **Clear Interpretation** deletes it.

#### Contact types: erosion surfaces, veins, intrusions

In **Geological Models** select a unit in the chronology and set its **Contact type**. The list under it shows which
units are not conformable.

| Contact type | Meaning |
|---|---|
| Conformable | The unit lies on the next one without a break (default) |
| Erosional | The **base** of the unit is an erosion surface that cuts everything older. The layers below are interpolated from their own data and cut by it |
| Vein (hanging wall + footwall) | A tabular body. Its two walls are surfaces through the upper and lower contacts in the drillholes |
| Intrusion | An irregular body that cuts the layers |

Veins and intrusions cut the layers and the veins / intrusions listed **below** them. An erosion surface listed
**above** them truncates them; otherwise their position in the chronology does not matter.

**Veins** need intercepts in at least 3 holes that are not on one line. A hole that passes through the vein plane
without the vein pinches it out. **Vein extension** is how far the vein reaches beyond its outermost intercepts
(0 = three quarters of the typical hole spacing). Between the intercepts, inside their outline, the vein is continuous. If a hole cuts a vein more than once, the thickest intercept is
used. The vein mesh is made directly from the two walls, so thin veins are kept at every resolution.

Build Model, Model Lithology (for a vein or intrusion unit) and Assign Geology use the contact types. They are saved
in the QGIS project and in the configuration file.

Limits:

* A vein must be roughly planar (each wall is a height surface over one mean plane). Branching and folded veins are not
  represented; give separate veins separate unit names.
* The layer bodies are cut by a vein on the model grid: a vein much thinner than a grid cell overlaps them slightly, so
  their volumes are a little too large. Block lithology is not affected by the grid.
* A block takes one unit from its centre; use smaller blocks (or sub-blocks) for thin veins.
* Interpretation points apply to the layers only, not to veins or intrusions.

#### Faults and tectonic blocks

In **Geological Models > Faults and Tectonic Blocks** define the faults, **youngest first** (use **Up** / **Down**).

| Add from | What is needed |
|---|---|
| Trace layer | a line layer; every line (or selected line) is one fault. Set its **Dip** and approximate **Dip direction**. 2D lines take the elevation from the topography (without it: the highest collar) |
| Surface file | DXF 3DFACE / mesh, OBJ, STL or PLY with triangles (at most 4,000 per fault) |
| 3D wireframe | a wireframe already imported in the 3D scene |

A new fault starts with an **unknown offset**. Select it in the list and either keep it so, or clear *Offset unknown*
and enter:

* **Throw** - vertical offset of the hanging wall in the mean dip direction: positive = down (normal fault), negative =
  reverse.
* **Strike slip** - horizontal offset along the strike: positive = right lateral.

With a **known offset** the hanging-wall data are moved back and one field is interpolated from all data, so units
continue across the fault with the given offset. With an **unknown offset** each side is interpolated only from its own
data; a side without data is filled from the other blocks (with a warning).

Tick **Use faults in the model** and run **Build Model**, **Model Lithology** or **Assign Geology** (RBF). Assign
Geology also writes the block attribute *fault_block* (HW = hanging wall, FW = footwall of each fault), which can be
shown with *Color By* and used to group the Resource Summary. Faults appear in the 3D view and as lines in the 2D
sections. They are saved in the QGIS project (save the project afterwards).

Limits:

* A fault cuts the whole model: beyond its edges it is extended. Faults that end inside the model are not represented.
* Offsets are rigid translations; rotation, drag and a throw that varies along the fault are not modelled.
* An older fault surface is taken as it was before the younger faults moved (as observed in their footwalls).
* A surface must not fold back over its mean plane, and a fault flatter than 10 degrees cannot have a throw.
* Faults do not affect grade shells or the grade estimation: the estimation still searches across faults. At most 8.

#### Structural data (bedding orientation)

In **Geological Models > Structural Data** measured bedding planes make the surfaces follow the dip.

| Source | Layer | Fields |
|---|---|---|
| Oriented core | table | HoleID, depth (along the hole), azimuth, dip; run **Get Data** first |
| Outcrops | point layer or table | X, Y, Z (or the geometry), azimuth, dip |

*Angles* says what the azimuth is: the **dip direction**, or the **strike** by the right-hand rule (dip direction =
strike + 90). The dip is 0 to 90 degrees. *Declination* is added to every azimuth (magnetic declination and grid
convergence; azimuths are not corrected when outcrop coordinates are reprojected). Tick *Elevation from the
topography* when the outcrops have no elevation. Alpha / beta core angles are not read - convert them first.

Press **Show Measurements in 3D** and check that the discs dip the way you expect. Then tick *Use structural data in
the model* and build the model. It applies to **Build Model**, **Model Lithology** and **Assign Geology** (RBF), not to
grade shells. *Dip influence* (Soft / Normal / Strict) sets how closely the measurements are honoured compared with
the drillhole data.

Limits:

* All measurements are treated as bedding of one conformable sequence. Do not mix in faults, joints or cleavage
  (filter the layer in QGIS).
* With structural data the RBF uses a cubic kernel instead of the linear one, so the shape changes also away from the
  measurements and extrapolation far from the data is less reliable.
* A measurement guides the surfaces around it; it does not replace drillhole data. At most 600 are used per model and
  those far from the drillholes are ignored.

### 4.6 Block Models

The card has five sections - go through them top to bottom:

**Grid Definition.** Choose the *Extent Source* (holes, topography, model) and press **Fit Extent**, or enter the
**Origin** (centre of block 0,0,0), **Block Size** and **Block Count** manually. **Create Empty Grid** builds the model
(at most 2,000,000 blocks). With a topography, blocks above the terrain are removed.

**Assign & Clip**

* **Assign Geology** gives the blocks a domain / lithology from the RBF model or from a closed mesh (wireframe, shell).
  *Sub-sampling* makes the boundaries more exact.
* **Clip Blocks** keeps or removes blocks by a closed mesh (vein, pit) or by the side of a surface.
* **Repair meshes before the calculation** (on by default): an open or damaged mesh is repaired on a copy for the
  calculation - the mesh in the scene is not changed.

**Grade Estimation**

* **Assay Field** and **More fields** - the elements estimated at once. *Use composites*, **Top Cut** (cap / exclude).
* **Method:** IDW, Nearest Neighbour, Ordinary Kriging. The result is stored in an attribute with the method suffix
  (`_nn`, `_ok`); kriging also adds the variance `_kv`.
* **Search Radius**, **Min / Max Samples**, an optional **anisotropic ellipsoid** (azimuth, dip, pitch, axis ratios).
* For kriging enter the variogram (model, nugget, sill, range) or use **Suggest from Data**.
* **Restrict estimation by domain** limits the estimate to the domain of the block. **Default Density** is used for
  tonnage.
* **Estimate Grade** runs in the background and can be cancelled.

**Display & Filter.** **Color By** (active, lithology, domain or attribute), **Cut-off Min / Max**, slicing by index
(**Slice Mode / Index**), **Render Mode** (solid faces, wireframe boxes, centroid points). **Update Display** redraws.

**Summary & Export.** **Resource Summary** (tonnage, volume, mean grade, metal by group and cut-offs), **Compare
Grades** (several attributes or methods side by side), **View Block Table**, **Export CSV**.

#### Rotated grid

*Rotation (strike)* and *Dip of the grid* turn the grid along a body. The strike follows the right-hand rule and is the
direction of the block Y axis; the X axis points down the dip (towards strike + 90); Z is normal to both. With 0 and 0
the grid is east - north - up as before. **Rotation from 3D Object** takes both angles from the best-fit plane of a
body or surface. Press **Fit Extent** again afterwards: the grid is then fitted to the data along its own axes. The
origin is the centre of the first block in world coordinates. The block CSV of a rotated grid has the columns AZIMUTH
and DIP.

#### Sub-blocking (octree)

Choose **Sub-blocking** (2, 4 or 8 sub-blocks per axis) before **Assign Geology**. Blocks crossed by a unit, domain or
fault-block boundary, by the topography (if the grid was clipped by it) or later by a clip surface are split; equal
sub-blocks are joined again. The sub-blocks are shown in 3D and in sections, written one per row to the CSV, and the
Resource Summary and grade-tonnage curve sum volumes and tonnes over them.

* Grades are estimated at the parent block centres and inherited by its sub-blocks. With *Restrict estimation by
  domain* every unit present in a block gets its own grade from its own samples. Estimate again after the geometry
  changes.
* A feature thinner than about half a parent block can be missed. The limit is 1.5 million sub-blocks.
* Classification, the block table, histograms and statistics work on the parent blocks.
* To remove the sub-blocks create the grid again.

#### Resource classification (Measured / Indicated / Inferred)

In **Summary & Export** tick **Classify resources**, choose the *Grade Attribute* (estimated in this model) and press
**Resource Summary**. A block gets the highest class whose criteria it meets:

| Criterion | Meaning |
|---|---|
| Distance | radius around the block centre in which holes and samples are counted (with an anisotropic search: major-axis units) |
| Holes | least number of different drillholes within the distance |
| Samples | least number of samples (intervals or composites) within the distance |
| KV / sill | largest kriging variance divided by nugget + sill (only for Ordinary Kriging) |

Use distance / holes / samples, the kriging variance, or both (then both must be met). The samples, the search
ellipsoid and *Restrict estimation by domain* are those of the last estimate of that attribute. Blocks without a grade
or outside the Inferred limits are *Unclassified*.

The report has the rows Measured, Indicated, Measured + Indicated, Inferred and Unclassified for every group and
cut-off; Inferred is never added to the other classes. The classes are stored as `<grade>_class` (choose it in *Color
By*; it is part of the block CSV). A new estimate or a new geology assignment removes them - run the summary again.
**Export Report (CSV)** saves the last summary with the limits used.

The default limits are only starting values: set them from your drill spacing and variogram. The classification is a
geometric aid and not a statement of compliance with JORC, NI 43-101 or another code; a competent person has to judge
geological and grade continuity, data quality and density.

### 4.7 Charts

* **Basic Stats - Show Stats** (the result is in the Tables tab), **Histogram**, **Scatter Plot** with a trend line. The
  source can be a QGIS table or a block model attribute (active blocks only). *Top Cut* can be used.
* **Distribution** - **box plot** (also by lithology / domain), **cumulative curve**, **grade-tonnage curve** with
  cut-offs.
* **Variogram** - the experimental variogram of the loaded assays with the model from the estimation; you set the lag
  and the number of lags.

### 4.8 Validation (cross-validation and model check)

**Geological Model** rebuilds the implicit model without the held-out drillholes and compares their logged intervals
with the units predicted along them. It uses the settings of *Geological Models* (chronology, contact types, faults,
structural data, resolution, smoothing).

**Grade Estimate** estimates the held-out samples with the settings of *Block Models* (assay fields, method, search,
composites, top cut, domain restriction by the logged unit of the sample). Run Get Data first.

| Scheme | Left out |
|---|---|
| Leave one drillhole out | each hole in turn (the honest test, one model per hole) |
| K-fold (drillholes) | the holes in k groups; the grouping is the same every time |
| Leave one sample out | each assay sample (grades only; optimistic where samples of a hole resemble each other) |
| Fit to all data | nothing: how well the model reproduces its own data |

The geology report has a **Summary** (per unit the logged and predicted length, the share of the logged length found,
the precision, the contacts found and their mean depth error), the **Intervals**, the **Contacts** and the
**Confusion** lengths. **Show Mismatches in 3D** draws red segments where the prediction differs from the log.

The grade report gives for every element the bias, mean absolute error, root mean square error, correlation and the
slope of measured on predicted values (1 is ideal); for kriging also the mean and variance of the errors divided by
the kriging standard deviation (ideally 0 and 1). **Plot Measured vs Predicted** shows the first element.

Both reports are shown in the Tables tab and saved with **Export**. Keep in mind: interpretation points are not held
out (they may repeat what a held-out hole shows), grade estimates ignore faults like the block estimate does, and a
good score does not prove the model right away from the drillholes.

### 4.9 Settings

Interface language, theme and background colour, and other preferences. The whole configuration can be **saved to and
loaded from JSON** with the buttons in the top toolbar. The **Open Help** button opens this guide.

**Optional acceleration libraries** lists each library with its version and state. Untick a library to switch off only
that one, or tick *Switch off all libraries*; **Refresh** looks for them again.

* **NumPy** - faster geometry, the Z-buffer image.
* SciPy is unticked and greyed while NumPy is off.
* **SciPy** (needs NumPy) - faster topography surface; the result is the same.
* **Shapely** - body polygons in the section layers that cross or touch themselves are repaired (one may become two
  features). Without it they are exported unchanged.
* **pandas, Matplotlib** - only listed; the plugin does not use them yet.

## 5. Working in 3D

### 5.1 Depth and rendering

Above the scene is the **Depth** choice: *Painter (fast)*, *Z-buffer*, *Z-buffer, smooth (2x)*. The Z-buffer gives exact
contacts of intersecting bodies, holes and sections and exact blending of translucent surfaces. While rotating, the
fast mode is drawn and the Z-buffer image appears when you release the mouse. Without NumPy, or for a very large
scene, the fast mode is used (the plugin tells you).

### 5.2 Clipping planes

The **Clip planes** button shows the X / Y / Z controls: a check box, a position slider and a `>=` / `<=` button for the
kept side. Triangles are really cut, so you can look inside closed bodies. **Cut outline** draws a line where the plane
cuts a surface. The cut bodies are not capped (the inside is a hollow shell).

### 5.3 Saved views and image export

* **Save View** stores the camera and the clipping planes under a name (in the QGIS project); **Saved views** restores
  it, **Delete View** deletes it.
* **Export Image...** saves the 3D view with axes and legend as PNG / JPEG at 1x, 2x or 4x (optionally with a
  transparent background).

### 5.4 Mesh quality (Wireframing > Mesh Quality)

A body that decides what is "inside" must be **closed**. **Check Mesh** lists open edges, non-manifold edges, degenerate
and duplicate triangles and inverted normals and **marks the problem places in 3D** (red open edges, magenta
non-manifold edges, blue conflicting orientation, orange degenerate triangles). **Repair Mesh** creates a repaired copy
(welding vertices, consistent normals, closing holes). **Clear Highlights** removes the marks.

## 6. 2D sections

### 6.1 Creating and showing

Create a section with **Create Section** (4.2) or **Section from Holes**. It appears in the section list and in the **2D
View** tab: topography, holes (within the buffer), blocks and bodies. The wheel zooms, dragging pans, a double click
fits the whole section. The vertical exaggeration is set next to the view.

### 6.2 Bent sections and bodies in a section

A bent section is shown **unfolded** along its trace; bends are marked with a dotted vertical line "bend". Bodies and
grade shells that are ticked in the 3D list are cut by the section plane and drawn as **closed coloured polygons** with
an outline (**Bodies / shells**). Bodies must be closed meshes.

### 6.3 Tie-lines

Where the trace of another section crosses this section, a dashed vertical line shows the name of the other section and
the distance along it (**Tie-lines**). The **Plan inset** in the corner shows the plan view of the trace, its start and
the crossings.

### 6.4 Interpretation - feedback into the model

1. In the **Interpret** row choose the mode: **Unit point** (a click says "this place is unit X") or **Contact point /
   line** (the clicks build the boundary between the upper and the lower unit).
2. Choose the unit (for a contact the upper and the lower unit).
3. Click in the section. Finish a line with a **double click, right click or Enter**; **Backspace** removes the last
   vertex, **Esc** cancels. Dragging still pans. **Delete Last** removes the last interpretation.
4. The points are converted to 3D, stored in the QGIS project and shown in the 3D scene and in nearby sections.
5. **Build Model**, **Model Lithology** and **Assign Geology** (RBF) use them as **control points that are never
   thinned out**. The surface passes through them within the model smoothing; a very dense or contradictory set makes it
   wavy.

### 6.5 Exporting a section

* **SVG...** and **PDF...** save the whole section as a vector drawing.
* **To QGIS Map...** adds the section to the QGIS map as layers: the unfolded section placed at the X/Y you choose with a
  vertical exaggeration (bodies, topography, holes, bends, tie-lines, optionally blocks) and plan layers (trace,
  crossings) in real coordinates. These are temporary layers - save them with *Make Permanent*; the colours are in the
  `color` field.

## 7. Recommended workflow

1. **Data > Open Files...**: open all files at once and assign the roles. **Check Inputs**.
2. **Topography**: choose the source, **Generate Topography**.
3. **Drillholes**: check the fields, tick the elements, set the detection limits and overlaps, **Get Data**. Read the
   messages; use **Check Intervals** if needed.
4. **Plot Drillholes** (Categoric and Numeric) and **Create Section** through interesting holes.
5. **Geological Models**: order the chronology, **Build Model**. Check the bodies in the 2D sections; draw missing
   boundaries in **Interpret** mode and rebuild the model.
6. **Wireframing**: **Grade Shells**, or import ready-made bodies; **Check Mesh** before using them to assign domains.
7. **Block Models**: **Fit Extent** > **Create Empty Grid** > **Assign Geology** > (**Clip Blocks**) > **Estimate
   Grade**.
8. **Display & Filter** and **Summary & Export**: check, resource summary, **Compare Grades**, **Export CSV**.
9. **Charts**: histograms, box plots, variogram and grade-tonnage curves to check the results.
10. Save the views (**Save View**), export images and sections, save the settings to JSON.

## 8. Troubleshooting

| Problem | Solution |
|---|---|
| Fields were not mapped | Choose them manually; check the naming or use **Open Files...** with roles |
| Values are "text" | Decimal comma or spaces in numbers - fix the file / delimiter (coordinates and From/To must be numeric) |
| Holes are vertical | No Survey is selected; check the dip convention (-90 = down) |
| Holes are not shown in a section | Increase the **Buffer** |
| Domain assignment gives nonsense | The mesh is not closed - **Check Mesh**, **Repair Mesh**, or keep *Repair meshes before the calculation* on |
| The Z-buffer is not used | NumPy is missing or the scene is too large - a message is shown, the fast mode is used |
| A change of the detection limits had no effect | Press **Get Data** again |
| A calculation is slow | Coarser *Resolution*, larger blocks, fewer samples; calculations run in the background and can be cancelled |

### Messages and long calculations

An action that fails (missing data, wrong input, unreadable file) opens a message window in addition to the message
bar. Switch it off with **Settings > Messages > Show errors in a window**. Warnings that do not stop an action stay in
the message bar and the log.

A calculation that runs longer than about 1.5 seconds opens a window with the progress, the elapsed time, the
estimated time to finish and **Cancel**. Closing the window only hides it; the calculation continues and can still be
cancelled with the button at the bottom of the plugin. Work done outside background tasks (reading layers, drawing,
2D sections) has no progress window.

## 9. Limitations

* Inputs are reprojected to the project CRS only when *Reproject inputs to the project CRS* is on (Data card).
* The model follows the unit order of the chronology and the contact types set there. For the limits of faults
  see *Faults and tectonic blocks*.
* The block model is axis aligned, without rotation, at most 2,000,000 blocks; kriging is point kriging at block
  centres.
* Self-intersections of a mesh are not detected; holes are closed with a flat patch.
* A hole is projected to the nearest part of a section trace (a deviated hole across a bend may be drawn wrongly).
* Layers added to the QGIS map are temporary.
