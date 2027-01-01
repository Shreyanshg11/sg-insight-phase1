"""Strict allow-list CSS sanitizer for the bundled example reports.

The reports only need plain layout/typography rules. Everything else is dropped rather than "cleaned":
at-rules (@import, @font-face, @media, ...), url()/image-set()/expression()/var(), attribute selectors, escapes,
anything containing '<', and every property or value outside the allow-lists below. The returned text is rebuilt from
validated pieces, never passed through, and can never contain '<' (so it cannot close its own <style> element).
"""
import re

ALLOWED_PROPERTIES = frozenset({
    "align-items", "background", "background-color", "border", "border-bottom", "border-collapse", "border-color",
    "border-left", "border-radius", "border-right", "border-spacing", "border-style", "border-top", "border-width",
    "box-sizing", "color", "display", "flex", "flex-direction", "flex-shrink", "flex-wrap", "font-family", "font-size",
    "font-style", "font-weight", "gap", "height", "justify-content", "letter-spacing", "line-height", "list-style-type",
    "margin", "margin-bottom", "margin-left", "margin-right", "margin-top", "max-width", "min-width", "overflow",
    "overflow-wrap", "padding", "padding-bottom", "padding-left", "padding-right", "padding-top", "table-layout",
    "text-align", "text-decoration", "text-transform", "vertical-align", "white-space", "width", "word-break",
})
_DISPLAY_VALUES = frozenset({"block", "inline", "inline-block", "flex", "inline-flex", "grid", "table", "table-row",
                             "table-cell", "table-header-group", "table-row-group", "none"})
_ALLOWED_FUNCTIONS = frozenset({"", "rgb", "rgba", "hsl", "hsla", "calc", "min", "max", "clamp"})   # "" = plain grouping
_PSEUDO_CLASSES = frozenset({"first-child", "last-child", "nth-child", "nth-of-type", "first-of-type",
                             "last-of-type", "hover", "empty"})
_COMMENT = re.compile(r"/\*.*?(?:\*/|\Z)", re.S)
_VALUE = re.compile(r"^[A-Za-z0-9#%.,\s()+\-*/]+$")
_FONT_FAMILY = re.compile(r"^[A-Za-z0-9 ,'\"_\-]+$")
_FORBIDDEN_WORDS = ("url", "expression", "javascript", "behavior", "binding", "image", "src", "var(", "attr(", "env(")
_MAX_VALUE_LENGTH = 200


def _selector_ok(selector: str) -> bool:
    """Validate CSS selectors using bounded character-by-character parsing."""
    if not selector or "::" in selector:
        return False

    allowed = set(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "0123456789_-.#* :>+~()"
    )
    if any(char not in allowed for char in selector):
        return False

    i = 0
    length = len(selector)

    while i < length:
        if selector[i] != ":":
            if selector[i] in "()":
                return False
            i += 1
            continue

        i += 1
        name_start = i
        while i < length and (selector[i].isalpha() or selector[i] == "-"):
            i += 1

        name = selector[name_start:i].lower()
        if name not in _PSEUDO_CLASSES:
            return False

        if i < length and selector[i] == "(":
            if not name.startswith("nth-"):
                return False

            i += 1
            arg_start = i
            while i < length and selector[i] != ")":
                if selector[i] not in "0123456789nN+- ":
                    return False
                i += 1

            if i >= length:
                return False

            argument = selector[arg_start:i].strip().lower()
            if argument not in ("even", "odd"):
                if not argument or not any(c.isdigit() for c in argument):
                    return False

            i += 1

    return True


def _value_ok(prop: str, value: str) -> bool:
    if not value or len(value) > _MAX_VALUE_LENGTH:
        return False
    lowered = value.lower()
    if prop == "font-family":
        return bool(_FONT_FAMILY.match(value)) and not any(word in lowered for word in _FORBIDDEN_WORDS)
    if prop == "display":
        return lowered in _DISPLAY_VALUES
    if not _VALUE.match(value) or any(word in lowered for word in _FORBIDDEN_WORDS):
        return False
    return all(name.lower() in _ALLOWED_FUNCTIONS for name in re.findall(r"([A-Za-z-]*)\(", value))


def _declarations(body: str) -> list:
    kept = []
    for declaration in body.split(";"):
        if ":" not in declaration:
            continue
        prop, value = declaration.split(":", 1)
        prop, value = prop.strip().lower(), re.sub(r"\s*!\s*important\s*$", "", value.strip(), flags=re.I)
        value = re.sub(r"\s+", " ", value)
        if prop in ALLOWED_PROPERTIES and _value_ok(prop, value):
            kept.append(f"{prop}: {value}")
    return kept


def sanitize_css(css: str) -> str:
    """Returns only the rules/declarations that pass the allow-lists (possibly an empty string)."""
    text = _COMMENT.sub(" ", css or "")
    rules, i, n = [], 0, len(text)
    while i < n:
        brace = text.find("{", i)
        if brace == -1:
            break                                           # trailing text without a block is discarded
        semicolon = text.find(";", i)
        if text[i:brace].lstrip().startswith("@") and 0 <= semicolon < brace:
            i = semicolon + 1                               # statement at-rule such as @import / @charset
            continue
        prelude, depth, pos = text[i:brace].strip(), 1, brace + 1
        while pos < n and depth:
            depth += (text[pos] == "{") - (text[pos] == "}")
            pos += 1
        i = pos
        body = text[brace + 1:pos - 1]
        if depth or prelude.startswith("@") or "{" in body or "}" in body:
            continue                                        # unterminated, at-rule block or nested block: dropped
        selectors = [re.sub(r"\s+", " ", s.strip()) for s in prelude.split(",")]
        if not all(_selector_ok(s) for s in selectors):
            continue
        declarations = _declarations(body)
        if declarations:
            rules.append(f"{', '.join(selectors)} {{ {'; '.join(declarations)}; }}")
    result = "\n".join(rules)
    return result if "<" not in result else ""
