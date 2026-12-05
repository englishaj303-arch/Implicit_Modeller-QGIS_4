"""Helpers for opening delimited text tables (CSV, TSV, TXT, DAT): delimiter / decimal / encoding sniffing and the
URI for QGIS's delimited text provider. Pure Python (no QGIS), so it is unit-testable."""
import re
from pathlib import Path
from urllib.parse import urlencode

SNIFF_BYTES = 64 * 1024
DELIMITERS = (",", ";", "\t", "|")
_DECIMAL_COMMA = re.compile(r"(?<![\w.,])-?\d+,\d+(?![\w,])")


def sniff_delimited(path):
    """Returns dict(delimiter, decimal, encoding, header) guessed from the first 64 kB of the file.

    delimiter is one of , ; TAB | or None for whitespace-separated columns; decimal is '.' or ',' (a comma
    decimal is assumed when numbers like 1,5 appear in a file that is not comma-separated)."""
    with open(path, "rb") as fh:
        raw = fh.read(SNIFF_BYTES)
    try:
        text = raw.decode("utf-8-sig")
        encoding = "UTF-8"
    except UnicodeDecodeError:
        try:
            text = raw[:-3].decode("utf-8-sig")     # the cut may split a multi-byte character
            encoding = "UTF-8"
        except UnicodeDecodeError:
            text = raw.decode("cp1250", errors="replace")
            encoding = "windows-1250"
    lines = [ln for ln in text.splitlines() if ln.strip()][:30]
    if len(lines) < 2:
        return {"delimiter": ",", "decimal": ".", "encoding": encoding, "header": True}
    best, best_score = None, (0, 0)
    for d in DELIMITERS:
        counts = [ln.count(d) for ln in lines]
        if min(counts) == 0:
            continue
        score = (1 if len(set(counts)) == 1 else 0, min(counts))      # consistent column count first
        if score > best_score:
            best, best_score = d, score
    if best is None:
        best = None if all(len(ln.split()) > 1 for ln in lines) else ","
    decimal = "."
    if best != ",":
        if any(_DECIMAL_COMMA.search(ln) for ln in lines[1:]):
            decimal = ","
    return {"delimiter": best, "decimal": decimal, "encoding": encoding, "header": _has_header(lines[0], best, decimal)}


def _has_header(first_line, delimiter, decimal):
    """False when every field of the first line is a number (e.g. a bare X Y Z point list)."""
    fields = first_line.split() if delimiter is None else first_line.split(delimiter)
    fields = [f.strip().strip('"') for f in fields if f.strip()]
    if not fields:
        return True
    for f in fields:
        try:
            float(f.replace(",", ".") if decimal == "," else f)
        except ValueError:
            return True
    return False


def delimited_uri(path):
    """URI for QgsVectorLayer(uri, name, 'delimitedtext'): header row, no geometry, field types detected."""
    info = sniff_delimited(path)
    query = {"detectTypes": "yes", "geomType": "none", "useHeader": "yes" if info["header"] else "no",
             "trimFields": "yes", "encoding": info["encoding"]}
    if info["delimiter"] is None:
        query.update({"type": "regexp", "delimiter": r"\s+"})
    else:
        query.update({"type": "csv", "delimiter": info["delimiter"]})
    if info["decimal"] == ",":
        query["decimalPoint"] = ","
    return Path(path).resolve().as_uri() + "?" + urlencode(query)
