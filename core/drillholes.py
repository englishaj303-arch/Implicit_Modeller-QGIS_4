"""Drillhole data model, validation and downhole survey (minimum curvature method)."""
import bisect
import math

from . import assays as assaylib
from .util import Cancelled, to_float


MAX_SAMPLES_PER_INTERVAL = 500


class Trajectory:
    """Spatial trajectory of one drillhole.

    stations: [(depth, dip, azimuth)] sorted by depth.
    dip: in degrees; dip_negative_down=True -> -90 = vertically down (Leapfrog/Surpac
         convention), False -> +90 = vertically down.
    azimuth: degrees from north, clockwise.
    """

    def __init__(self, x, y, z, stations, total_depth=0.0, dip_negative_down=True):
        self.collar = (x, y, z)
        st = []
        for s in sorted(stations):          # duplicate measurement depths are merged (the first one wins)
            if st and abs(s[0] - st[-1][0]) < 1e-9:
                continue
            st.append(s)
        if not st:
            st = [(0.0, -90.0 if dip_negative_down else 90.0, 0.0)]      # no survey: vertical hole
        if st[0][0] > 0:
            st.insert(0, (0.0, st[0][1], st[0][2]))
        last = st[-1][0]
        total_depth = max(total_depth, last)
        if total_depth > last:
            st.append((total_depth, st[-1][1], st[-1][2]))
        elif len(st) == 1:
            st.append((last + 1.0, st[0][1], st[0][2]))
        self._dirs = [self._direction(d, a, dip_negative_down) for _, d, a in st]
        self.depths = [s[0] for s in st]
        self.points = [(x, y, z)]
        for i in range(1, len(st)):
            self.points.append(self._advance(self.points[-1], self._dirs[i - 1],
                                             self._dirs[i], self.depths[i] - self.depths[i - 1]))

    @staticmethod
    def _direction(dip, az, neg_down):
        d = math.radians(dip if neg_down else -dip)  # sign: negative = down
        a = math.radians(az)
        return (math.sin(a) * math.cos(d), math.cos(a) * math.cos(d), math.sin(d))

    @staticmethod
    def _advance(p, t1, t2, dmd):
        dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(t1, t2, strict=False))))
        beta = math.acos(dot)
        # a turn of ~180 degrees between two stations is physically impossible (damaged data): tan(beta / 2) would
        # explode, so such a segment is treated as straight instead of throwing the hole out of the model
        rf = 1.0 if beta < 1e-9 or beta > 0.99 * math.pi else math.tan(beta / 2.0) / (beta / 2.0)
        h = dmd / 2.0 * rf
        return tuple(p[k] + h * (t1[k] + t2[k]) for k in range(3))

    def position_at(self, md):
        md = max(0.0, md)
        d = self.depths
        i = bisect.bisect_right(d, md) - 1
        if i >= len(d) - 1:  # beyond the end: continue in the last direction
            t = self._dirs[-1]
            p = self.points[-1]
            e = md - d[-1]
            return (p[0] + t[0] * e, p[1] + t[1] * e, p[2] + t[2] * e)
        span = d[i + 1] - d[i]
        f = (md - d[i]) / span if span > 0 else 0.0
        p0, p1 = self.points[i], self.points[i + 1]
        return tuple(p0[k] + (p1[k] - p0[k]) * f for k in range(3))

    def path_between(self, d0, d1):
        """Trajectory points between depths d0 and d1 (including breaks at survey stations)."""
        if d1 < d0:
            d0, d1 = d1, d0
        pts = [self.position_at(d0)]
        for dd in self.depths:
            if d0 < dd < d1:
                pts.append(self.position_at(dd))
        pts.append(self.position_at(d1))
        return pts


class DrillholeData:
    """Unified internal data model: collar, survey, geology/assay intervals.

    Several analytes (Au, Ag, Cu ...) can be loaded at once: `analytes` maps the element name to its intervals
    [(hid, from, to, value)], `assays` is always the active one (switch with use_analyte, no reloading). Text results
    ('<0.01', 'ND') are converted by the DetectionPolicy in `policy`; the from / to intervals are checked for overlaps
    and gaps (`interval_reports`)."""

    def __init__(self, policy=None):
        self.collars = {}      # hid -> (x, y, z)
        self.surveys = {}      # hid -> [(depth, dip, az)]
        self.geology = []      # [(hid, from, to, label)]
        self.assays = []       # [(hid, from, to, value)] of the active analyte
        self.analytes = {}     # name -> [(hid, from, to, value)]
        self.analyte_counts = {}   # name -> counts of what was read (see assays.KIND_ORDER)
        self.assay_name = ""   # the active analyte
        self.policy = policy or assaylib.DetectionPolicy()
        self.interval_reports = {}   # "Geology" / "Assay" -> assays.check_intervals result (before any resolving)
        self.trajectories = {}
        self.warnings = []
        self.lithologies = []  # order of first occurrence

    # ---------- loading from "rows" -------------------------------
    def load_collars(self, rows):
        bad = dup = 0
        for hid, x, y, z in rows:
            x, y, z = to_float(x), to_float(y), to_float(z)
            if hid is None or str(hid).strip() == "" or None in (x, y, z):
                bad += 1
                continue
            hid = str(hid).strip()
            if hid in self.collars:
                dup += 1
                continue
            self.collars[hid] = (x, y, z)
        if bad:
            self.warnings.append("Collar: %d rows with empty HoleID or invalid coordinates skipped" % bad)
        if dup:
            self.warnings.append("Collar: %d duplicate HoleIDs (first occurrence used)" % dup)

    def load_survey(self, rows):
        bad = 0
        for hid, depth, dip, az in rows:
            depth, dip, az = to_float(depth), to_float(dip), to_float(az)
            if hid is None or str(hid).strip() == "" or None in (depth, dip, az) or depth < 0:
                bad += 1
                continue
            self.surveys.setdefault(str(hid).strip(), []).append((depth, dip, az))
        for v in self.surveys.values():
            v.sort()
        if bad:
            self.warnings.append("Survey: %d invalid rows skipped" % bad)

    def _interval(self, hid, f, t):
        """(hid, from, to) of a valid interval, 'bad' for an unusable one; a reversed interval is swapped (counted)."""
        f, t = to_float(f), to_float(t)
        if hid is None or str(hid).strip() == "" or f is None or t is None:
            return "bad"
        swapped = f > t
        if swapped:
            f, t = t, f
        if t - f <= 0:
            return "bad"
        return str(hid).strip(), f, t, swapped

    def _load_intervals(self, rows, numeric, name):
        """Geology (text) or single assay (numeric) intervals; the checks and the resolving are done by the caller."""
        out, bad, reversed_ = [], 0, 0
        for hid, f, t, val in rows:
            iv = self._interval(hid, f, t)
            if iv == "bad":
                bad += 1
                continue
            hid, f, t, swapped = iv
            if numeric:
                val, _kind = assaylib.parse_value(val, self.policy)
                if val is None:
                    bad += 1
                    continue
            else:
                if val is None or str(val).strip() in ("", "NULL"):
                    bad += 1
                    continue
                val = str(val).strip()
            reversed_ += swapped
            out.append((hid, f, t, val))
        if bad:
            self.warnings.append("%s: %d invalid intervals (empty values, From = To) skipped" % (name, bad))
        if reversed_:
            self.warnings.append("%s: %d intervals had From > To (swapped)" % (name, reversed_))
        return out

    def _finish_table(self, name, intervals):
        """Reports the overlaps and gaps of a table and resolves the overlaps as the policy says."""
        rep = assaylib.check_intervals(intervals)
        self.interval_reports[name] = rep
        if rep["overlaps"]:
            self.warnings.append("%s: %d overlapping intervals in %d holes (%.4g m in total)"
                                 % (name, rep["overlaps"], len({r[0] for r in rep["rows"] if r[1] == "overlap"}),
                                    rep["overlap_length"]))
        if rep["gaps"]:
            self.warnings.append("%s: %d gaps (missing intervals) between samples, %.4g m in total"
                                 % (name, rep["gaps"], rep["gap_length"]))
        intervals, changed = assaylib.resolve_overlaps(intervals, self.policy.overlaps)
        if changed:
            self.warnings.append("%s: %d overlapping intervals %s" % (
                name, changed, "trimmed" if self.policy.overlaps == "trim" else "removed (the later one)"))
        return intervals

    def load_geology(self, rows):
        self.geology = self._finish_table("Geology", self._load_intervals(rows, False, "Geology"))
        seen = []
        for _, _, _, lith in self.geology:
            if lith not in seen:
                seen.append(lith)
        self.lithologies = seen

    def add_analyte(self, name, rows, check=True):
        """Reads one analyte from rows (hid, from, to, value) - values may be text ('<0.01', 'ND') - and makes it
        the active one when it is the first. check=False skips the interval check (the intervals were checked with
        another analyte of the same table). Returns the number of intervals kept."""
        out, counts, bad, reversed_ = [], assaylib.new_counts(), 0, 0
        for hid, f, t, raw in rows:
            iv = self._interval(hid, f, t)
            if iv == "bad":
                bad += 1
                continue
            hid, f, t, swapped = iv
            val, kind = assaylib.parse_value(raw, self.policy)
            counts[kind] += 1
            if val is None:
                continue
            reversed_ += swapped
            out.append((hid, f, t, val))
        if check:
            if bad:
                self.warnings.append("Assay: %d invalid intervals (empty values, From = To) skipped" % bad)
            if reversed_:
                self.warnings.append("Assay: %d intervals had From > To (swapped)" % reversed_)
            out = self._finish_table("Assay", out)
        else:
            out, _changed = assaylib.resolve_overlaps(out, self.policy.overlaps)
        for template, args in assaylib.count_messages(name, counts, self.policy):
            self.warnings.append(template % args)
        self.analytes[name] = out
        self.analyte_counts[name] = counts
        if not self.assay_name or self.assay_name not in self.analytes:
            self.use_analyte(name)
        return len(out)

    def use_analyte(self, name):
        """Makes a loaded analyte the active one (the one `assays` refers to)."""
        if name not in self.analytes:
            raise ValueError("Element %s is not loaded." % name)
        self.assay_name = name
        self.assays = self.analytes[name]

    def analyte_names(self):
        return list(self.analytes)

    def load_assays(self, rows, name="Assay"):  # noqa: DEAD002
        """One analyte from rows (hid, from, to, value) - the single-element form of add_analyte."""
        self.analytes, self.analyte_counts, self.assay_name = {}, {}, ""
        self.add_analyte(name, rows)

    # ---------- validace a desurvey ---------------------------------------
    def validate(self):
        known = set(self.collars)
        for name, items in (("Survey", [(h,) for h in self.surveys]),
                            ("Geology", [(i[0],) for i in self.geology]),
                            ("Assay", [(i[0],) for i in self.assays])):
            missing = {i[0] for i in items} - known
            if missing:
                self.warnings.append("%s: %d holes have no Collar record (e.g. %s)"
                                     % (name, len(missing), sorted(missing)[0]))
        for hid, stations in self.surveys.items():
            ds = [s[0] for s in stations]
            if len(set(ds)) != len(ds):
                self.warnings.append("Survey: hole %s has duplicate measurement depths" % hid)
        no_survey = [h for h in self.collars if h not in self.surveys]
        if no_survey:
            self.warnings.append("%d holes without survey will be vertical (e.g. %s)" % (len(no_survey), no_survey[0]))

    def max_depths(self):
        md = {h: 0.0 for h in self.collars}
        for h, st in self.surveys.items():
            if h in md and st:
                md[h] = max(md[h], st[-1][0])
        for h, _, t, _ in self.geology:
            if h in md:
                md[h] = max(md[h], t)
        for items in (self.analytes.values() if self.analytes else [self.assays]):
            for h, _, t, _ in items:
                if h in md:
                    md[h] = max(md[h], t)
        return md

    def desurvey(self, dip_negative_down=True, progress=None, cancelled=None):
        self.validate()
        md = self.max_depths()
        self.trajectories = {}
        n = len(self.collars)
        for i, (hid, (x, y, z)) in enumerate(self.collars.items()):
            if cancelled and cancelled():
                raise Cancelled()
            tr = Trajectory(x, y, z, self.surveys.get(hid, []), md.get(hid, 0.0) or 1.0, dip_negative_down)
            self.trajectories[hid] = tr
            if progress:
                progress((i + 1) / max(1, n))
        return self.trajectories

    # ---------- derived queries -------------------------------------------
    def interval_segments(self, intervals):
        """[(hid,f,t,val)] -> [(p0, p1, val)] trajectory segments."""
        segs = []
        for hid, f, t, val in intervals:
            tr = self.trajectories.get(hid)
            if tr is None:
                continue
            pts = tr.path_between(f, t)
            for a, b in zip(pts, pts[1:], strict=False):
                segs.append((a, b, val))
        return segs

    def lithology_lookup(self):
        """hid -> (starts[], [(from,to,lith)]) for fast lookup by depth."""
        by = {}
        for hid, f, t, lith in self.geology:
            by.setdefault(hid, []).append((f, t, lith))
        out = {}
        for hid, lst in by.items():
            lst.sort()
            out[hid] = ([x[0] for x in lst], lst)
        return out

    @staticmethod
    def lookup_at(lookup_entry, depth):
        starts, lst = lookup_entry
        i = bisect.bisect_right(starts, depth) - 1
        if i >= 0 and lst[i][0] <= depth < lst[i][1]:
            return lst[i][2]
        return None

    def sample_geology(self, step, allowed=None):
        """Points along holes with lithology: [((x,y,z), lith)]."""
        if not (step > 0):          # also catches NaN
            raise ValueError("Sampling step must be positive (got %r)." % (step,))
        lk = self.lithology_lookup()
        out = []
        for hid, ent in lk.items():
            tr = self.trajectories.get(hid)
            if tr is None:
                continue
            for f, t, lith in ent[1]:
                if allowed is not None and lith not in allowed:
                    continue
                # the number of samples is capped so a huge interval cannot exhaust memory
                n = min(MAX_SAMPLES_PER_INTERVAL, max(1, int(math.ceil((t - f) / step))))
                for k in range(n):
                    d = f + (k + 0.5) * (t - f) / n
                    out.append((tr.position_at(d), lith))
        return out

    def sample_assays(self, field_values=None):
        """Midpoints of assay intervals: [((x,y,z), value)]."""
        out = []
        for hid, f, t, v in (field_values if field_values is not None else self.assays):
            tr = self.trajectories.get(hid)
            if tr is not None:
                out.append((tr.position_at((f + t) / 2.0), v))
        return out

    def bounds(self):
        pts = [p for tr in self.trajectories.values() for p in tr.points]
        if not pts:
            return None
        return (min(p[0] for p in pts), max(p[0] for p in pts),
                min(p[1] for p in pts), max(p[1] for p in pts),
                min(p[2] for p in pts), max(p[2] for p in pts))
