"""Make small, realistic faults in a Verilog file.

Each mutant is the original text with exactly one change, such as `<` to `<=`,
a negated `if`, or a register that stops updating. The list is deterministic:
the same source always gives the same mutants with the same ids.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

TOKEN = re.compile(
    r"\d*'[sS]?[bBoOdDhH]\s*[0-9a-fA-FxXzZ_?]+"
    r"|<<<|>>>|===|!==|<<|>>|<=|>=|==|!=|&&|\|\||~&|~\||~\^|\^~|\*\*|\+:|-:|->"
    r"|[A-Za-z_$][\w$]*|\d[\d_]*"
    r"|[-+*/%&|^~!<>?:=,;(){}\[\]@#.]"
)
SIZED = re.compile(r"(\d+)'([sS]?)([bBoOdDhH])\s*([0-9a-fA-F_]+)$")

SWAPS = {
    "==": ("compare", "!="), "!=": ("compare", "=="),
    "<": ("boundary", "<="), ">": ("boundary", ">="), ">=": ("boundary", ">"),
    "&&": ("logic", "||"), "||": ("logic", "&&"),
    "&": ("bitwise", "|"), "|": ("bitwise", "&"), "^": ("bitwise", "|"),
    "+": ("arithmetic", "-"), "-": ("arithmetic", "+"), "*": ("arithmetic", "+"),
    "<<": ("shift", ">>"), ">>": ("shift", "<<"),
    "<<<": ("shift", ">>>"), ">>>": ("shift", ">>"),
}
DESCRIBE = {
    "compare": "comparison inverted", "boundary": "boundary off by one",
    "logic": "logical operator swapped", "bitwise": "bitwise operator swapped",
    "arithmetic": "arithmetic operator swapped", "shift": "shift changed",
    "condition": "if-condition inverted", "constant": "constant changed",
    "stuck": "register never updates here", "inversion": "inversion removed",
    "select": "the two choices of ?: swapped",
}


@dataclass(frozen=True)
class Mutant:
    id: str
    kind: str
    line: int
    before: str
    after: str
    source: str

    @property
    def description(self) -> str:
        return DESCRIBE[self.kind]


@dataclass(frozen=True)
class Tok:
    text: str
    start: int

    @property
    def end(self) -> int:
        return self.start + len(self.text)


def mask(src: str) -> str:
    """Blank out comments, strings, attributes and compiler directives."""
    pattern = re.compile(
        r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\(\*(?!\s*\)).*?\*\)|^[ \t]*`[^\n]*',
        re.S | re.M,
    )
    return pattern.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), src)


def _match(toks: list[Tok], i: int) -> int:
    """Index of the bracket that closes toks[i]."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    depth = 0
    for j in range(i, len(toks)):
        if toks[j].text in pairs:
            depth += 1
        elif toks[j].text in pairs.values():
            depth -= 1
            if depth == 0:
                return j
    return len(toks) - 1


def _frozen(toks: list[Tok]) -> set[int]:
    """Tokens we leave alone: headers, widths, loop headers, replication counts."""
    skip: set[int] = set()
    i = 0
    while i < len(toks):
        t = toks[i].text
        if t in ("module", "parameter", "input", "output", "inout", "genvar", "integer", "typedef"):
            depth, j = 0, i
            while j < len(toks):
                depth += toks[j].text in "([{"
                depth -= toks[j].text in ")]}"
                if depth <= 0 and toks[j].text == ";":
                    break
                j += 1
            skip.update(range(i, j + 1))
            i = j
        elif t == "for" and i + 1 < len(toks) and toks[i + 1].text == "(":
            j = _match(toks, i + 1)
            skip.update(range(i, j + 1))
            i = j
        elif t == "#":  # delays and parameter overrides
            j = _match(toks, i + 1) if toks[i + 1].text == "(" else i + 1
            skip.update(range(i, j + 1))
            i = j
        elif t == "@":
            j = _match(toks, i + 1) if toks[i + 1].text == "(" else i + 1
            skip.update(range(i, j + 1))
            i = j
        elif t == "[":
            j = _match(toks, i)
            if any(toks[k].text in (":", "+:", "-:") for k in range(i, j)):
                skip.update(range(i, j + 1))
                i = j
        elif t == "assign" and "=" in (rest := [k.text for k in toks[i:i + 60]]):
            # which wire is driven: a change here gives one wire two drivers, not a wrong value
            j = i + rest.index("=")
            skip.update(range(i, j + 1))
            i = j
        elif t == "{":
            # {COUNT{value}}: freeze COUNT
            j = i + 1
            while j < len(toks) and toks[j].text not in "{},;":
                j += 1
            if j < len(toks) and toks[j].text == "{" and j > i + 1:
                skip.update(range(i, j + 1))
        i += 1
    return skip


def _is_operand(tok: Tok | None) -> bool:
    if tok is None:
        return False
    return tok.text in (")", "]", "}") or bool(re.match(r"[\w$']", tok.text)) and tok.text not in (
        "return", "case", "if", "begin", "else", "assign")


def _bump(text: str) -> str | None:
    """A nearby wrong constant: 1'b0 -> 1'b1, 4'd9 -> 4'd10, 12 -> 13."""
    if text.isdigit():
        return str(int(text) + 1)
    m = SIZED.match(text)
    if not m:
        return None
    width, sign, base, digits = int(m[1]), m[2], m[3], m[4].replace("_", "")
    radix = {"b": 2, "o": 8, "d": 10, "h": 16}[base.lower()]
    value = (int(digits, radix) + 1) % (1 << width)
    shown = {2: "b", 8: "o", 10: "d", 16: "x"}[radix]
    return f"{width}'{sign}{base}{format(value, shown)}"


def generate(src: str) -> list[Mutant]:
    code = mask(src)
    toks = [Tok(m.group(), m.start()) for m in TOKEN.finditer(code)]
    skip = _frozen(toks)
    edits: list[tuple[str, int, int, str]] = []  # kind, start, end, new text

    assigned = False  # have we passed this statement's assignment operator yet?
    depth = 0
    stmt_start = 0
    for i, tok in enumerate(toks):
        t = tok.text
        if t in "([{":
            depth += 1
        elif t in ")]}":
            depth -= 1
        if depth == 0 and t in (";", "begin", "end", "else", "endcase", "generate", "endmodule"):
            assigned, stmt_start = False, i + 1
        elif depth == 0 and not assigned and t == ":":
            stmt_start = i + 1
        elif depth == 0 and not assigned and t == ")" and _header_paren(toks, i):
            stmt_start = i + 1
        if i in skip:
            continue
        prev = toks[i - 1] if i else None

        if t == "if" and i + 1 < len(toks) and toks[i + 1].text == "(":
            j = _match(toks, i + 1)
            inner = src[toks[i + 1].end:toks[j].start]
            edits.append(("condition", toks[i + 1].start, toks[j].end, f"(!({inner}))"))
        elif t == "<=":
            if depth == 0 and not assigned:
                assigned = True
                lhs = src[toks[stmt_start].start:tok.start].strip()
                end = _statement_end(toks, i)
                if end and re.fullmatch(r"[A-Za-z_]\w*(\s*\[[^\]]*\])?", lhs):
                    edits.append(("stuck", tok.end, toks[end].start, f" {lhs}"))
            else:
                edits.append(("boundary", tok.start, tok.end, "<"))
        elif t == "=" and depth == 0:
            assigned = True
        elif t in ("!", "~"):
            edits.append(("inversion", tok.start, tok.end, ""))
        elif t in SWAPS and _is_operand(prev):
            kind, new = SWAPS[t]
            edits.append((kind, tok.start, tok.end, new))
        elif t == "?":
            arms = _ternary(toks, i)
            if arms:
                a0, colon, b1 = arms
                first = src[toks[a0].start:toks[colon - 1].end]
                second = src[toks[colon + 1].start:toks[b1].end]
                edits.append(("select", toks[a0].start, toks[b1].end, f"{second} : {first}"))
        elif t[0].isdigit() or t[0] == "'":
            new = _bump(t)
            if new and new != t:
                edits.append(("constant", tok.start, tok.end, new))

    out: list[Mutant] = []
    seen = {src}
    for kind, a, b, new in sorted(edits, key=lambda e: (e[1], e[2], e[0])):
        text = src[:a] + new + src[b:]
        if text in seen:
            continue
        seen.add(text)
        line = src.count("\n", 0, a) + 1
        out.append(Mutant(
            id=f"M{len(out) + 1:03d}", kind=kind, line=line,
            before=_line(src, a), after=_line(text, a), source=text))
    return out


def _header_paren(toks: list[Tok], close: int) -> bool:
    depth = 0
    for j in range(close, -1, -1):
        depth += toks[j].text == ")"
        depth -= toks[j].text == "("
        if depth == 0:
            return j > 0 and toks[j - 1].text in ("if", "for", "while", "case", "casez", "casex", "@", "repeat")
    return False


def _statement_end(toks: list[Tok], i: int) -> int | None:
    for j in range(i, len(toks)):
        if toks[j].text == ";":
            return j
    return None


def _ternary(toks: list[Tok], q: int) -> tuple[int, int, int] | None:
    depth = nested = 0
    colon = None
    for j in range(q + 1, len(toks)):
        t = toks[j].text
        if depth == 0 and (t in ")]}" or t in ";,"):
            return (q + 1, colon, j - 1) if colon and colon + 1 <= j - 1 else None
        depth += t in "([{"
        depth -= t in ")]}"
        if depth:
            continue
        if t == "?" and colon is None:
            nested += 1
        elif t == ":" and colon is None:
            if nested:
                nested -= 1
            else:
                colon = j
    return None


def _line(text: str, pos: int) -> str:
    a = text.rfind("\n", 0, pos) + 1
    b = text.find("\n", pos)
    line = text[a:b if b >= 0 else len(text)].split("//")[0]
    return " ".join(line.split())
