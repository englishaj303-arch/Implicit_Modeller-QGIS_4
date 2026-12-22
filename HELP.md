# Implicit Modeller - User Guide

Plugin for QGIS 4 - version 0.8.7 - from importing data to working with every card

## 1. What the plugin does and what you need

Implicit Modeller builds a **3D geological model** (unit bodies, lithologies, grade shells), a **block model with grade
estimation** and **2D sections** from drillhole data and topography. It works in its own window on top of QGIS
(similar to a 3D map).

* Requires **QGIS 4** (Qt6). No other libraries are mandatory. **NumPy** (shipped with QGIS) is used automatically to
  speed things up; without it everything runs in pure Python (slower).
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

**Left** is the panel with cards (an accordion, one card is open at a time): *Data, Topography, Drillholes,
Wireframing, Geological Models, Block Models, Charts, Settings*.

**Right** are the tabs:

| Tab | Content |
|---|---|
| **3D View** | the 3D scene: topography, holes, bodies, blocks, sections. Above it: Depth, Clip planes, Saved views, Export Image |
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

Limitation: faults are not modelled.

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

### 4.7 Charts

* **Basic Stats - Show Stats** (the result is in the Tables tab), **Histogram**, **Scatter Plot** with a trend line. The
  source can be a QGIS table or a block model attribute (active blocks only). *Top Cut* can be used.
* **Distribution** - **box plot** (also by lithology / domain), **cumulative curve**, **grade-tonnage curve** with
  cut-offs.
* **Variogram** - the experimental variogram of the loaded assays with the model from the estimation; you set the lag
  and the number of lags.

### 4.8 Settings

Interface language, theme and background colour, and other preferences. The whole configuration can be **saved to and
loaded from JSON** with the buttons in the top toolbar. The **Open Help** button opens this guide.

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

## 9. Limitations

* Coordinates are not transformed - use one common CRS.
* Faults and unconformity rules are not modelled; the model follows the unit order of the chronology.
* The block model is axis aligned, without rotation, at most 2,000,000 blocks; kriging is point kriging at block
  centres.
* Self-intersections of a mesh are not detected; holes are closed with a flat patch.
* A hole is projected to the nearest part of a section trace (a deviated hole across a bend may be drawn wrongly).
* Layers added to the QGIS map are temporary.
