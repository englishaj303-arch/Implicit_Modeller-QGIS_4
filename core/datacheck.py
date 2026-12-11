"""Checks of the input data before any computation: role guessing for files, required fields per role and a
diagnosis of text columns that should be numbers. Pure Python (no Qt, no QGIS).

Messages are returned as (English template, arguments) pairs: the GUI translates the template (`tr_msg`) and the
arguments that are words (`tr`)."""
import re

from .util import to_float

ROLES = ("Collar", "Survey", "Geology", "Assay", "Topography")

# role -> [(slot, must be numeric)]
REQUIRED = {
    "Collar": (("HoleID", False), ("X", True), ("Y", True), ("Z", True)),
    "Survey": (("HoleID", False), ("Depth", True), ("Dip", True), ("Azimuth", True)),
    "Geology": (("HoleID", False), ("From", True), ("To", True), ("Lithology", False)),
    "Assay": (("HoleID", False), ("From", True), ("To", True), ("Assay", False)),   # text such as <0.01 is allowed
    "Topography": (("X", True), ("Y", True), ("Z", True)),
}

_KEYWORDS = (
    ("Survey", ("survey", "deviation", "downhole", "dh_surv")),
    ("Assay", ("assay", "grade", "chem", "analy", "sample")),
    ("Geology", ("geol", "litho", "lith", "rock", "log")),
    ("Collar", ("collar", "header", "hole", "drillhole")),
    ("Topography", ("topo", "dem", "elev", "contour", "surface", "terrain", "xyz")),
)
RASTER_OR_CLOUD = {".tif", ".tiff", ".asc", ".img", ".vrt", ".dem", ".hgt", ".grd", ".nc", ".bil", ".las", ".laz"}

_COMMA = re.compile(r"^[-+]?\d+,\d+$")
_SPACED = re.compile(r"^[-+]?\d{1,3}([ \u00a0]\d{3})+([.,]\d+)?$")


def guess_role(filename):
    """Role of a data file from its name ('collar.csv' -> 'Collar'), or None when nothing matches."""
    low = filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
    ext = "." + low.rsplit(".", 1)[-1] if "." in low else ""
    if ext in RASTER_OR_CLOUD:
        return "Topography"
    for role, words in _KEYWORDS:
        if any(w in low for w in words):
            return role
    return None


def check_mapping(role, mapping, numeric, check_types=True):
    """Problems of one table's field mapping, as [(template, args)] (empty = fine).

    mapping: {slot: field name or None}; numeric: {field name: True when the field type is numeric};
    check_types=False reports only the fields that are not selected."""
    issues = []
    for slot, must_be_numeric in REQUIRED[role]:
        field = mapping.get(slot)
        if not field:
            issues.append(("%s: required field %s is not selected.", (role, slot)))
        elif check_types and must_be_numeric and numeric.get(field) is False:
            issues.append(("%s: field %s (%s) is text but must be numeric - decimal comma or spaces in the file?",
                           (role, slot, field)))
    for a, b in (("From", "To"),):
        if mapping.get(a) and mapping.get(a) == mapping.get(b):
            issues.append(("%s: From and To use the same field (%s).", (role, mapping[a])))
    return issues


def diagnose_numeric_text(values, sample=2000):
    """Why do some values of a column that should be numeric fail to convert?

    Returns None when everything converts (or is empty), else (reason, bad, checked, example) with reason
    'comma' (1,5), 'space' (1 200) or 'text'."""
    bad = checked = 0
    kinds = {"comma": 0, "space": 0, "text": 0}
    example = {}
    for raw in values:
        if raw is None or isinstance(raw, (int, float)):
            continue
        text = str(raw).strip()
        if text == "" or text.upper() == "NULL":
            continue
        checked += 1
        if checked > sample:
            break
        if to_float(text) is not None:
            continue
        bad += 1
        kind = "comma" if _COMMA.match(text) else "space" if _SPACED.match(text) else "text"
        kinds[kind] += 1
        example.setdefault(kind, text)
    if not bad:
        return None
    reason = max(kinds, key=kinds.get)
    return reason, bad, checked, example[reason]


TIPS = {
    "comma": "Field %s: %d of %d values use a decimal comma (e.g. %s). Reload the file with the decimal separator "
             "set to a comma, or replace the commas by points.",
    "space": "Field %s: %d of %d values contain spaces inside numbers (e.g. %s). Remove the spaces or reload the file "
             "with the right number format.",
    "text": "Field %s: %d of %d values are not numbers (e.g. %s). Check the selected field and the delimiter of "
            "the file.",
}


def numeric_tip(field, diagnosis):
    """(template, args) for diagnose_numeric_text's result."""
    reason, bad, checked, example = diagnosis
    return TIPS[reason], (field, bad, checked, example)
