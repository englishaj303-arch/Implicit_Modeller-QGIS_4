"""Spreadsheets without GDAL drivers: OpenDocument (.ods) read in pure Python and old Excel (.xls) through xlrd when it is
installed. The result is a dict {sheet name: rows}, which `write_csv` turns into a file QGIS reads as a delimited text
layer. Used when the GDAL build of QGIS has no ODS / XLS driver (the XLS driver is often missing).

The ODS reader is defensive: it refuses files with a DOCTYPE / entity declarations (billion-laughs attacks), limits the
size of the archive and of the XML, the number of rows and the repetition of empty rows / cells (a sheet saved by
LibreOffice often ends with a million empty rows)."""
import csv
import math
import re
import zipfile
from xml.etree import ElementTree as ET  # nosec B405 - DOCTYPE / entities are refused before parsing, see read_ods

MAX_ARCHIVE_BYTES = 120 * 1024 * 1024        # uncompressed size of content.xml
MAX_ROWS = 1_000_000
MAX_COLUMNS = 2048
MAX_CELLS = 20_000_000                       # all stored cells of one sheet (bounds the memory of repeated rows)
MAX_SPACES = 10_000                          # one run of spaces (text:s)
_DECLARATION = re.compile(rb"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)
MAX_REPEAT_FILLED = 1000                     # a repeated row / cell with data is not expanded further than this
NS = {"office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
      "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
      "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0"}


class SpreadsheetError(Exception):
    """The file cannot be read (damaged, too large, unsafe); the message says why."""


def _q(prefix, name):
    return "{%s}%s" % (NS[prefix], name)


def _count(element, prefix, name, limit):
    """A repetition attribute as an int in 0..limit (1 when missing or damaged)."""
    try:
        value = int(element.get(_q(prefix, name)) or 1)
    except ValueError:
        return 1
    return max(0, min(value, limit))


def _cell_text(cell):
    """Text of a cell: the paragraphs joined by newlines, `text:s` spaces expanded."""
    paragraphs = []
    for p in cell.findall(_q("text", "p")):
        parts = []
        for node in p.iter():
            if node.tag == _q("text", "s"):
                parts.append(" " * _count(node, "text", "c", MAX_SPACES))
            elif node.tag == _q("text", "tab"):
                parts.append("\t")
            if node.text and node.tag != _q("text", "s"):
                parts.append(node.text)
            if node is not p and node.tail:
                parts.append(node.tail)
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def _cell_value(cell):
    vtype = cell.get(_q("office", "value-type"))
    if vtype in ("float", "percentage", "currency"):
        raw = cell.get(_q("office", "value"))
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return _cell_text(cell)
        return int(value) if value.is_integer() and abs(value) < 1e15 else value
    if vtype == "date":
        return cell.get(_q("office", "date-value")) or _cell_text(cell)
    if vtype == "time":
        return cell.get(_q("office", "time-value")) or _cell_text(cell)
    if vtype == "boolean":
        return cell.get(_q("office", "boolean-value"))
    text = _cell_text(cell)
    return text if text != "" else None


def read_ods(path):
    """{sheet name: rows} of an .ods file; rows are lists of str / int / float / None without trailing empty cells."""
    try:
        with zipfile.ZipFile(path) as zf:
            try:
                info = zf.getinfo("content.xml")
            except KeyError as exc:
                raise SpreadsheetError("The file is not an OpenDocument spreadsheet (content.xml is missing).") from exc
            if info.file_size > MAX_ARCHIVE_BYTES:
                raise SpreadsheetError("The spreadsheet is too large (over %d MB of XML)." % (MAX_ARCHIVE_BYTES // 1048576))
            with zf.open(info) as fh:
                data = fh.read(MAX_ARCHIVE_BYTES + 1)
    except zipfile.BadZipFile as exc:
        raise SpreadsheetError("The file is not a valid OpenDocument (.ods) archive.") from exc
    except OSError as exc:
        raise SpreadsheetError("The file cannot be read: %s" % exc) from exc
    if len(data) > MAX_ARCHIVE_BYTES:
        raise SpreadsheetError("The spreadsheet is too large (over %d MB of XML)." % (MAX_ARCHIVE_BYTES // 1048576))
    # the whole document is searched (a long comment could push a DOCTYPE past a fixed prefix); UTF-16 / 32 would
    # hide it from a byte search, and LibreOffice and Excel write UTF-8
    if b"\0" in data[:4096] or _DECLARATION.search(data):
        raise SpreadsheetError("The spreadsheet contains a DOCTYPE / entity declaration and is refused for safety.")
    try:
        root = ET.fromstring(data)  # nosec B314 - no DOCTYPE or entities (checked above)
    except ET.ParseError as exc:
        raise SpreadsheetError("The spreadsheet XML is damaged: %s" % exc) from exc
    sheets = {}
    for table in root.iter(_q("table", "table")):
        name = table.get(_q("table", "name")) or "Sheet%d" % (len(sheets) + 1)
        while name in sheets:
            name += "_"
        sheets[name] = _read_table(table)
    if not sheets:
        raise SpreadsheetError("The spreadsheet has no sheets.")
    return sheets


def _read_table(table):
    rows, empty_run, stored = [], 0, 0
    for row in table.iter(_q("table", "table-row")):
        repeat = _count(row, "table", "number-rows-repeated", MAX_ROWS)
        cells = []
        for cell in row:
            if cell.tag not in (_q("table", "table-cell"), _q("table", "covered-table-cell")):
                continue
            times = _count(cell, "table", "number-columns-repeated", MAX_COLUMNS)
            value = _cell_value(cell) if cell.tag == _q("table", "table-cell") else None
            if value is None:
                times = min(times, MAX_COLUMNS - len(cells)) if len(cells) < MAX_COLUMNS else 0
            else:
                times = min(times, MAX_REPEAT_FILLED, MAX_COLUMNS - len(cells)) if len(cells) < MAX_COLUMNS else 0
            cells.extend([value] * max(0, times))
        while cells and cells[-1] is None:
            cells.pop()
        if not cells:
            empty_run += repeat                      # empty rows are only kept between data (counted, not stored yet)
            continue
        rows.extend([[] for _ in range(min(empty_run, MAX_ROWS - len(rows)))])
        empty_run = 0
        for _ in range(min(repeat, MAX_REPEAT_FILLED)):
            if len(rows) >= MAX_ROWS:
                raise SpreadsheetError("The sheet has more than %d rows." % MAX_ROWS)
            stored += len(cells)
            if stored > MAX_CELLS:
                raise SpreadsheetError("The sheet has more than %d cells." % MAX_CELLS)
            rows.append(list(cells))
    return rows


def read_xls(path):
    """{sheet name: rows} of an old .xls file using xlrd (a separate package); SpreadsheetError when it is missing."""
    try:
        import xlrd
    except ImportError as exc:
        raise SpreadsheetError("Reading .xls needs a GDAL build with the XLS driver or the Python package xlrd - "
                               "save the sheet as .xlsx or .csv.") from exc
    try:
        book = xlrd.open_workbook(path, on_demand=True)
    except Exception as exc:  # noqa: BLE001 - xlrd raises its own error types for damaged files
        raise SpreadsheetError("The .xls file cannot be read: %s" % exc) from exc
    sheets = {}
    try:
        for sh in book.sheets():
            rows = []
            for r in range(min(sh.nrows, MAX_ROWS)):
                row = []
                for c in range(min(sh.ncols, MAX_COLUMNS)):
                    cell = sh.cell(r, c)
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                        row.append(None)
                    elif cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            row.append(xlrd.xldate_as_datetime(cell.value, book.datemode).isoformat())
                        except (ValueError, OverflowError):
                            row.append(cell.value)
                    elif cell.ctype == xlrd.XL_CELL_NUMBER:
                        row.append(int(cell.value) if float(cell.value).is_integer() else cell.value)
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        row.append(bool(cell.value))
                    else:
                        row.append(cell.value)
                while row and row[-1] is None:
                    row.pop()
                rows.append(row)
            sheets[sh.name] = rows
    finally:
        book.release_resources()
    return sheets


def write_csv(rows, path):
    """Writes rows (the first one is the header) as UTF-8 CSV with a comma; empty rows are kept as empty lines."""
    width = max((len(r) for r in rows), default=0)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, delimiter=",", quoting=csv.QUOTE_MINIMAL)
        for r in rows:
            writer.writerow(["" if v is None else _csv_value(v) for v in r] + [""] * (width - len(r)))
    return path


def _csv_value(v):
    if isinstance(v, float):
        return repr(v) if math.isfinite(v) else ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    return v
