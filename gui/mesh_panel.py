"""Mesh quality (mixed into the main window): topology check of closed bodies / wireframes (open edges, non-manifold
edges, degenerate triangles, conflicting or inverted normals), highlighting of the problem places in the 3D scene and
automatic repair (welding, orientation, hole filling). Also the messages of the automatic check that runs before
a domain assignment or a clipping by volume."""
from qgis.PyQt.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QSpinBox, QWidget

from ..core import meshquery, modelling
from ..core.i18n import tr, tr_msg
from .combo_i18n import Raw, ctext, fill_combo, find_value
from .common import UserError, guard
from .viewer3d import SceneObject

DIAGNOSTIC_GROUP = "diagnostics"
HIGHLIGHTS = (("boundary_segments", (230, 40, 40), "Open edges: %s"),
              ("nonmanifold_segments", (200, 40, 200), "Non-manifold edges: %s"),
              ("inconsistent_segments", (40, 110, 235), "Conflicting orientation: %s"))
DEGENERATE_COLOR = (255, 150, 0)
CHECK_LIMIT_TRIANGLES = 150000          # the automatic checks (Data card) skip bigger meshes; Check Mesh does not


class MeshQualityMixin:
    """Expects `viewer`, `_reg`, `_btn`, `_run`, `msg`, `_bm_show_table`, `_add_object`, `_refresh_lists`."""

    # ------------------------------------------------------------ build
    def _page_mesh_quality(self):
        w = QWidget()
        f = QFormLayout(w)
        self.mesh_combo = QComboBox()
        self.mesh_fill = self._reg("mesh.fill", QCheckBox("Close holes"))
        self.mesh_fill.setChecked(True)
        self.mesh_orient = self._reg("mesh.orient", QCheckBox("Make normals consistent and outward"))
        self.mesh_orient.setChecked(True)
        self.mesh_degenerate = self._reg("mesh.degenerate", QCheckBox("Remove degenerate and duplicate triangles"))
        self.mesh_degenerate.setChecked(True)
        self.mesh_max_hole = self._reg("mesh.maxhole", QSpinBox())
        self.mesh_max_hole.setRange(3, modelling.MAX_HOLE_EDGES)
        self.mesh_max_hole.setValue(modelling.MAX_HOLE_EDGES)
        self.mesh_max_hole.setToolTip("Holes with more edges than this are left open")
        self.mesh_highlight = self._reg("mesh.highlight", QCheckBox("Highlight the problems in the 3D scene"))
        self.mesh_highlight.setChecked(True)
        f.addRow(QLabel("Checks a closed body or wireframe: open edges, non-manifold edges, degenerate triangles, "
                        "conflicting or inverted normals."))
        f.addRow("Mesh", self.mesh_combo)
        f.addRow(self.mesh_highlight)
        f.addRow(self._btn("Check Mesh", self.on_mesh_check, "Shows the report in the Tables tab and marks the "
                           "problem places in the 3D scene"))
        f.addRow(self.mesh_fill)
        f.addRow(self.mesh_orient)
        f.addRow(self.mesh_degenerate)
        f.addRow("Largest hole (edges)", self.mesh_max_hole)
        f.addRow(self._btn("Repair Mesh", self.on_mesh_repair,
                           "Creates a repaired copy of the mesh (the original stays in the scene)"))
        f.addRow(self._btn("Clear Highlights", self.on_mesh_clear))
        self._mesh_reports = {}
        return w

    def _mesh_objects(self):
        return [o for o in self.viewer.objects if o.tris and o.group != DIAGNOSTIC_GROUP]

    def _mesh_refresh_combo(self):
        keep = ctext(self.mesh_combo)
        fill_combo(self.mesh_combo, [Raw(o.name) for o in self._mesh_objects()])
        i = find_value(self.mesh_combo, keep)
        self.mesh_combo.setCurrentIndex(i if i >= 0 else 0)

    def _chosen_mesh(self):
        obj = next((o for o in self._mesh_objects() if o.name == ctext(self.mesh_combo)), None)
        if obj is None:
            raise UserError("Choose a mesh from the 3D scene (import a wireframe or build a body first).")
        return obj

    # ------------------------------------------------------------ cached quick report (Data card)
    def _quick_mesh_report(self, obj):
        """MeshReport of an object, cached; None for meshes too large for an automatic check."""
        if len(obj.tris) > CHECK_LIMIT_TRIANGLES:
            return None
        key = (len(obj.verts), len(obj.tris))
        hit = self._mesh_reports.get(id(obj))
        if hit is None or hit[0] != key:
            hit = (key, meshquery.analyze_mesh(obj.verts, obj.tris))
            self._mesh_reports[id(obj)] = hit
        return hit[1]

    def _problem_texts(self, name, report):
        return [tr_msg(template % tuple(tr(str(a)) if isinstance(a, str) else a for a in args))
                for template, args in report.problems(name)]

    # ------------------------------------------------------------ check
    @guard
    def on_mesh_check(self):
        obj = self._chosen_mesh()
        verts, tris, name = obj.verts, obj.tris, obj.name

        def work(progress, cancelled):
            return meshquery.analyze_mesh(verts, tris)

        def done(rep):
            self._mesh_reports[id(obj)] = ((len(verts), len(tris)), rep)
            self._bm_show_table([tr("Check"), tr("Value"), tr("Status")], self._report_rows(rep),
                                tr_msg("Mesh quality - %s" % name))
            if self.mesh_highlight.isChecked():
                self._highlight(name, rep)
            problems = self._problem_texts(name, rep)
            if problems:
                self.msg("Mesh '%s': %d problems found (see the Tables tab)." % (name, len(problems)), "Warning")
            else:
                self.msg("Mesh '%s' is closed and clean (%d triangles, volume %.6g)." % (name, rep.triangles, abs(rep.volume)),
                         "Success")
            self._data_schedule()

        self._run("Checking the mesh", work, done)

    @staticmethod
    def _report_rows(rep):
        def status(ok):
            return tr("OK") if ok else tr("Problem")

        if rep.closed and rep.consistent:
            normals = tr("inverted (inside out)") if rep.inverted else tr("outward")
        elif not rep.closed:
            normals = tr("not applicable (open mesh)")
        else:
            normals = tr("conflicting")
        return [
            [tr("Triangles"), "%d" % rep.triangles, ""],
            [tr("Vertices (after welding)"), "%d" % (rep.vertices - rep.merged), ""],
            [tr("Connected pieces"), "%d" % rep.components, ""],
            [tr("Open (boundary) edges"), "%d (%d %s)" % (rep.boundary_edges, rep.boundary_loops, tr("loops")),
             status(rep.boundary_edges == 0)],
            [tr("Non-manifold edges"), "%d" % rep.nonmanifold_edges, status(rep.nonmanifold_edges == 0)],
            [tr("Edges with conflicting orientation"), "%d" % rep.inconsistent_edges, status(rep.inconsistent_edges == 0)],
            [tr("Degenerate triangles"), "%d" % rep.degenerate, status(rep.degenerate == 0)],
            [tr("Duplicate triangles"), "%d" % rep.duplicates, status(rep.duplicates == 0)],
            [tr("Normals"), normals, status(not rep.inverted and rep.consistent)],
            [tr("Volume"), "%.6g" % abs(rep.volume) if rep.closed else "-", ""],
            [tr("Suitable for domain assignment / clipping by volume"), tr("yes") if rep.suitable_for_inside else tr("no"),
             status(rep.suitable_for_inside)],
        ]

    def _highlight(self, name, rep):
        """Marks the problem places as thick coloured lines (group 'diagnostics')."""
        self.viewer.remove_group(DIAGNOSTIC_GROUP)
        made = 0
        for attr, color, label in HIGHLIGHTS:
            segs = getattr(rep, attr)
            if segs:
                self.viewer.add_object(SceneObject(label % name, DIAGNOSTIC_GROUP, segs=[(a, b, color) for a, b in segs],
                                                   color=color, seg_width=4.0))
                made += 1
        if rep.degenerate_triangles:
            segs = [(t[i], t[(i + 1) % 3], DEGENERATE_COLOR) for t in rep.degenerate_triangles for i in range(3)]
            self.viewer.add_object(SceneObject("Degenerate triangles: %s" % name, DIAGNOSTIC_GROUP, segs=segs,
                                               color=DEGENERATE_COLOR, seg_width=4.0))
            made += 1
        self._refresh_lists()
        return made

    @guard
    def on_mesh_clear(self):
        if not any(o.group == DIAGNOSTIC_GROUP for o in self.viewer.objects):
            self.msg("There are no highlights to clear.", "Info")
            return
        self.viewer.remove_group(DIAGNOSTIC_GROUP)
        self._refresh_lists()

    # ------------------------------------------------------------ repair
    @guard
    def on_mesh_repair(self):
        obj = self._chosen_mesh()
        verts, tris, name, color = obj.verts, obj.tris, obj.name, obj.color
        fill, orient = self.mesh_fill.isChecked(), self.mesh_orient.isChecked()
        degenerate, max_hole = self.mesh_degenerate.isChecked(), self.mesh_max_hole.value()

        def work(progress, cancelled):
            return modelling.repair_mesh(verts, tris, fill, orient, degenerate, max_hole)

        def done(res):
            v, t, info = res
            if not t:
                raise UserError("Nothing is left of the mesh after the repair - check the options.")
            new_name = "%s (repaired)" % name
            for old in [o for o in self.viewer.objects if o.name == new_name and o.group == "wireframe"]:
                self.viewer.remove_object(old)
            self._add_object(SceneObject(new_name, "wireframe", v, t, color=color, pickable=True), fit=False)
            self._repair_messages(name, info)
            if self.mesh_highlight.isChecked() and not info["after"].clean:
                self._highlight(new_name, info["after"])

        self._run("Repairing the mesh", work, done)

    def _repair_messages(self, name, info):
        a = info["after"]
        self.msg("Mesh '%s' repaired: %d holes closed (%d triangles added), %d degenerate and %d duplicate triangles "
                 "removed, %d triangles flipped, %d pieces turned outward." % (
                     name, info["holes_filled"], info["triangles_added"], info["degenerate_removed"],
                     info["duplicates_removed"], info["flipped"], info["pieces_turned"]),
                 "Success" if a.suitable_for_inside else "Warning")
        if info["holes_skipped"]:
            self.msg("%d holes could not be closed (too large, touching each other or degenerate)."
                     % info["holes_skipped"], "Warning")
        for text in self._problem_texts(name, a):
            self.msg(text, "Warning")

    def _mesh_check_messages(self, name, report, info):
        """Messages of the check that runs before a domain assignment or a clipping by volume."""
        if info is not None:
            self.msg("Mesh '%s' was repaired for this calculation (%d holes closed, %d degenerate and %d duplicate "
                     "triangles removed, %d triangles flipped); the mesh in the scene is unchanged." % (
                         name, info["holes_filled"], info["degenerate_removed"], info["duplicates_removed"],
                         info["flipped"]), "Warning" if not info["after"].suitable_for_inside else "Info")
            if not info["after"].suitable_for_inside:
                for text in self._problem_texts(name, info["after"]):
                    self.msg(text, "Warning")
            return
        if not report.suitable_for_inside:
            for text in self._problem_texts(name, report):
                self.msg(text, "Warning")
