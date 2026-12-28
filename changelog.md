# Changelog

Every entry is in exactly one category: **added** (new features), **bug fix** (correction of a serious error),
**minor fix** (correction of a small error or a small improvement), **removed** (taken out of the program).
The changelog of `metadata.txt` is generated from this file: `python tools/changelog.py`.

## 0.9.4
### added
- Validation card: cross-validation of the geological model (leave one drillhole out, k-fold, fit to all data) with the current chronology, contact types, faults and structural data.
- Cross-validation of grade estimates (IDW, nearest neighbour, kriging) by drillhole, k-fold or sample, with error statistics, a measured-predicted plot and kriging standardised errors.
- Validation reports comparing logged intervals and contacts with the predictions, mismatches in 3D and CSV export.
### bug fix
- A vein had holes between drillholes spaced more widely than its reach; it is now continuous inside the outline of its intercepts.
### minor fix
- SciPy stayed ticked when NumPy was switched off; it is now unticked and marked as needing NumPy.
- Check Inputs reported success when no table was selected; importing a wireframe without a file and a help file that cannot be opened now say so in a window.
### removed
- The check box Use the optional libraries (replaced by Switch off all libraries).

## 0.9.3
### added
- Rotated block grids: strike and dip of the grid; rotation taken from a body or surface in the 3D scene.
- Octree sub-blocking along unit boundaries, the topography and clip surfaces, with volumes and resources summed over the sub-blocks.
- Separate grades for the non-dominant units of a sub-blocked parent block when the estimation is restricted by domain.
- New layout: a column of cards with a slide-out settings panel as wide as its content; the tool row spans the whole window and wraps.
- Check box Layers that shows the lists of 3D layers and sections.
- This changelog.
### bug fix
- Settings that did not fit into the narrow left column were cut off.
### minor fix
- The window can be made narrower; the block grid page and the table of libraries fit into the panel.
### removed
- The settings unfolding under the card headers (replaced by the side panel).
- The permanently visible layer lists under the views (now shown by the Layers check box).

## 0.9.2
### added
- Contact types of the chronology: erosion surfaces, veins (hanging wall and footwall) and intrusions.
- A message window when an action fails (can be switched off).
- A progress window with elapsed and remaining time and Cancel.
### bug fix
- An error at start when the saved language was applied before the library table was ready.
### minor fix
- The Geological Models page no longer widens the left column.

## 0.9.1
### added
- Faults and tectonic blocks: fault surfaces from files, wireframes or map traces, known or unknown offsets, block attribute fault_block.

## 0.9.0
### added
- Structural data (bedding) from oriented core and outcrops as Hermite gradient conditions of the RBF; measurements shown in 3D.
### minor fix
- Narrower Geological Models page.

## 0.8.9
### added
- Resource classification (Measured, Indicated, Inferred), classified resource report and its CSV export.

## 0.8.8
### added
- Table of optional libraries with a switch for each; SciPy for the topography, Shapely for section layers.
### bug fix
- The window could not be built.
- The topography did not always use the nearest points.
- The DOCTYPE check of .ods files could be bypassed; repetition counts were unlimited.
- Temporary CSV files of equally named inputs overwrote each other.
### minor fix
- Stale texts after a language switch; caches keyed by object id; other findings of the review.

## 0.8.7
### added
- Reprojection of the inputs to the project CRS.
- Partition-of-unity RBF for large data; remaining time in the status line.
- .ods and .xls reading when GDAL has no driver.
### bug fix
- Point cloud export and QGIS task callbacks adapted to the current QGIS API.
- The model ignored the RBF solver option and an explicit resolution.

## 0.8.6
### bug fix
- IDW with a high power divided by zero or gave invalid numbers.
### minor fix
- Thinning kept the tail of the data out; slow translation of long messages.

## 0.8.5
### added
- User guide HELP.md and the Open Help button.
### bug fix
- The interpretation was loaded and its signal connected again at every language change.
- Topography interpolation was very slow over empty areas.
### minor fix
- Bounded reading of STL and PLY, degenerate DXF triangles, header detection and other findings of the review.

## 0.8.4
### added
- Several elements at once; detection limits; reports of overlapping intervals and gaps.
- Clipping controls folded behind a button.
### minor fix
- Code style findings.

## 0.8.3
### added
- Interpretation points and contact lines drawn in 2D sections as control points of the model.

## 0.8.2
### added
- Polyline sections, sections from holes, bodies and tie-lines in 2D, SVG / PDF export and QGIS map layers.

## 0.8.1
### added
- Mesh check and repair; cleaned and smoothed isosurfaces.

## 0.8.0
### added
- Z-buffer, clipping planes, saved views and image export of the 3D view.

## 0.7.1
### bug fix
- Unsafe or damaged input files (DXF, PLY) and NaN samples; a desurvey could throw a hole out of the model.
### minor fix
- Header detection, file write errors, translated data names and other findings of the review.

## 0.7.0
### added
- Data card, compositing, kriging and nearest neighbour, anisotropy, clipping of blocks and bodies, more charts, grade comparison.

## 0.6.2
### minor fix
- QGIS 4 task flag; developer files moved out of the plugin folder.

## 0.6.1
### added
- Developer tools, architecture notes and GUI stub tests.

## 0.6.0
### added
- Settings card and the Czech interface.

## 0.5.0
### added
- Opening data files from the layer selectors; OBJ, STL and PLY wireframes.

## 0.4.1
### bug fix
- Spreadsheet formula injection in the CSV export; unlimited sub-sampling and drawing.
### removed
- Unused code.

## 0.4.0
### added
- Block models with estimation, resource summary and CSV export.

## 0.3.0
### added
- English interface, native colour dialog, new icons.
### minor fix
- Semi-transparent triangles while rotating the topography.

## 0.2.0
### added
- Stand-alone window, topography from a DEM or point cloud, optional NumPy, QGIS 4.
### bug fix
- Robustness and security findings.

## 0.1.0
### added
- First reconstruction of the plugin.
### bug fix
- Findings of the first code review.
