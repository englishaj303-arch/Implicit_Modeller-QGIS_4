"""Tiny translation layer (English source text -> language catalog), no dependencies.

* tr(text)      translates a fixed UI string by exact match (labels, buttons, tooltips, titles).
* tr_msg(text)  translates a message that has already been formatted: the catalog keys are the English
                templates with %s / %d / %g ... placeholders; the formatted text is matched against them and the
                captured values are inserted into the translated template.
Unknown strings are returned unchanged, so a missing translation shows English instead of failing."""
import re

LANGUAGES = {"en": "English", "cs": "Čeština"}      # code -> native name
_lang = "en"
_catalog = {}
_templates = []         # [(compiled regex, translated "{}" template)] longest keys first

_PLACEHOLDER = re.compile(r"%(?:%|[#0\- +]*\d*(?:\.\d+)?[sdgfir])")


def get_language():
    return _lang


def set_language(code):
    """Switches the active language; unknown codes fall back to English. Returns the active code."""
    global _lang, _catalog, _templates
    code = code if code in LANGUAGES else "en"
    _lang = code
    _catalog = {}
    if code == "cs":
        from .lang_cs import CATALOG
        _catalog = CATALOG
    _templates = _build_templates(_catalog)
    return _lang


def _to_format(template):
    """Czech template -> str.format template ('%s' -> '{}', '%%' -> '%')."""
    out, last = [], 0
    for m in _PLACEHOLDER.finditer(template):
        out.append(template[last:m.start()].replace("{", "{{").replace("}", "}}"))
        out.append("%" if m.group() == "%%" else "{}")
        last = m.end()
    out.append(template[last:].replace("{", "{{").replace("}", "}}"))
    return "".join(out)


def _build_templates(catalog):
    items = []
    for key, value in catalog.items():
        if not _PLACEHOLDER.search(key):
            continue
        pattern, last = ["^"], 0
        for m in _PLACEHOLDER.finditer(key):
            pattern.append(re.escape(key[last:m.start()]))
            pattern.append("%" if m.group() == "%%" else "(.+?)")
            last = m.end()
        pattern.append(re.escape(key[last:]) + "$")
        items.append((len(key), re.compile("".join(pattern), re.DOTALL), _to_format(value)))
    items.sort(key=lambda t: -t[0])
    return [(rx, fmt) for _, rx, fmt in items]


def tr(text):
    """Translation of a fixed string (exact match); unchanged when there is none."""
    if _lang == "en" or not text:
        return text
    return _catalog.get(text, text)


MAX_TEMPLATE_TEXT = 400        # longer messages are only translated when they match the catalog exactly


def tr_msg(text):
    """Translation of an already formatted message (see the module docstring)."""
    if _lang == "en" or not text:
        return text
    hit = _catalog.get(text)
    if hit is not None:
        return hit
    if len(text) > MAX_TEMPLATE_TEXT:
        return text                                   # templates are for short messages (and bound the regex work)
    for rx, fmt in _templates:
        m = rx.match(text)
        if m:
            try:
                return fmt.format(*m.groups())
            except (IndexError, KeyError):
                break
    return text
