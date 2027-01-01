"""How a question's words are written (docs/contracts/question-papers.md, "Writing a question").

The app reads the same text with lib/features/papers/domain/paper_markup.dart, which must split it exactly as this
does:

- `\\( ... \\)` is maths, in TeX, using only the commands in MATHS_COMMANDS;
- `**bold**`, `*italic*` and `__underlined__`;
- three or more underscores are a blank to fill in, numbered in order;
- a backslash before `*`, `_` or another backslash keeps that character as it is;
- a new line is a new line.

A marker opens only before a character that is not a space and closes only after one, so "2 * 3" stays as it is. A
marker with no partner on the same line is printed as it is.
"""

import re

#: The TeX commands a question may use: the buttons in the app insert them, and both the app's renderer and the
#: server's (ziamath) draw every one of them (tests/test_maths.py, test/papers_maths_test.dart).
MATHS_COMMANDS = frozenset(
    """
    frac dfrac tfrac sqrt binom
    text mathrm mathbf mathit
    vec overline underline hat bar dot ddot overrightarrow tilde
    left right langle rangle lfloor rfloor lceil rceil vert Vert
    times div pm mp cdot ast circ bullet
    le leq ge geq ne neq approx equiv cong sim simeq propto parallel perp mid in notin ni
    subset subseteq supset supseteq
    to rightarrow leftarrow leftrightarrow Rightarrow Leftarrow Leftrightarrow longrightarrow rightleftharpoons
    uparrow downarrow mapsto
    cup cap emptyset varnothing setminus forall exists neg
    sum prod int lim infty partial nabla
    sin cos tan sec csc cot log ln exp min max
    angle triangle
    ldots cdots vdots ddots dots
    therefore because prime
    alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi rho sigma tau
    upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega
    quad qquad
    begin end
    """.split()
)

#: A backslash followed by one of these is a symbol, not a command: braces, per cent, spacing, a new matrix row.
MATHS_SYMBOLS = frozenset("{}%,;:!|\\& $#_")

MATHS_ENVIRONMENTS = frozenset({"pmatrix", "bmatrix", "vmatrix", "matrix", "cases"})

MAX_MATHS_LENGTH = 600

_COMMAND = re.compile(r"\\([A-Za-z]+)|\\(.)", re.DOTALL)
_ENVIRONMENT = re.compile(r"\\(begin|end)\s*\{([^{}]*)\}")


def check_maths(tex: str) -> str:
    """Why this TeX cannot be used, or "" if it can."""
    if not tex.strip():
        return "The maths is empty."
    if len(tex) > MAX_MATHS_LENGTH:
        return f"A piece of maths may be at most {MAX_MATHS_LENGTH} characters."
    for match in _COMMAND.finditer(tex):
        name, symbol = match.group(1), match.group(2)
        if name is not None and name not in MATHS_COMMANDS:
            return f"\\{name} is not one of the maths SkulGen can print."
        if symbol is not None and symbol not in MATHS_SYMBOLS:
            return f"\\{symbol} is not one of the maths SkulGen can print."
    depth = 0
    plain = re.sub(r"\\[{}]", "", tex)
    for character in plain:
        depth += {"{": 1, "}": -1}.get(character, 0)
        if depth < 0:
            return "A } in the maths has no { before it."
    if depth:
        return "A { in the maths is not closed."
    open_environments = []
    for kind, name in _ENVIRONMENT.findall(tex):
        if name not in MATHS_ENVIRONMENTS:
            return f"The {name or 'unnamed'} layout is not one SkulGen can print."
        if kind == "begin":
            open_environments.append(name)
        elif not open_environments or open_environments.pop() != name:
            return f"\\end{{{name}}} does not match its \\begin."
    if open_environments:
        return f"\\begin{{{open_environments[-1]}}} has no \\end."
    if re.search(r"\\(begin|end)(?!\s*\{)", tex):
        return "\\begin and \\end need a layout name in braces."
    return ""


# -- splitting text into pieces ---------------------------------------------------------------------------------

_TEXT, _MATHS, _BLANK, _MARK, _BREAK = "text", "maths", "blank", "mark", "br"
_MARK_TEXT = {"b": "**", "i": "*", "u": "__"}


def _tokens(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    i, n = 0, len(text)
    while i < n:
        character = text[i]
        if character == "\\" and i + 1 < n:
            following = text[i + 1]
            if following == "(":
                end = text.find("\\)", i + 2)
                if end != -1:
                    tokens.append((_MATHS, text[i + 2:end]))
                    i = end + 2
                    continue
                tokens.append((_TEXT, "\\("))
                i += 2
                continue
            if following in "*_\\":
                tokens.append((_TEXT, following))
                i += 2
                continue
            tokens.append((_TEXT, "\\"))
            i += 1
            continue
        if character == "_":
            run = 1
            while i + run < n and text[i + run] == "_":
                run += 1
            if run >= 3:
                tokens.append((_BLANK, ""))
            elif run == 2:
                tokens.append((_MARK, "u"))
            else:
                tokens.append((_TEXT, "_"))
            i += run
            continue
        if character == "*":
            if i + 1 < n and text[i + 1] == "*":
                tokens.append((_MARK, "b"))
                i += 2
            else:
                tokens.append((_MARK, "i"))
                i += 1
            continue
        if character == "\n":
            tokens.append((_BREAK, ""))
            i += 1
            continue
        if character == "\r":
            i += 1
            continue
        tokens.append((_TEXT, character))
        i += 1
    return tokens


def _touches(token, side: int) -> bool:
    """Whether the token next to a marker is not a space (side -1: its last character, 0: its first). A line's start
    or end is a space."""
    if token is None or token[0] == _BREAK:
        return False
    return token[0] != _TEXT or not token[1][side].isspace()


def _paired(tokens) -> set[int]:
    """The indexes of the markers that really open or close a style; every other marker is printed as it is."""
    used: set[int] = set()
    opened: dict[str, int] = {}
    for index, (kind, value) in enumerate(tokens):
        if kind == _BREAK:
            opened = {}
            continue
        if kind != _MARK:
            continue
        before = tokens[index - 1] if index > 0 else None
        after = tokens[index + 1] if index + 1 < len(tokens) else None
        can_close = _touches(before, -1)
        can_open = _touches(after, 0)
        if value in opened and can_close:
            used.update((opened.pop(value), index))
        elif can_open:
            opened[value] = index
    return used


def pieces(text: str) -> list[dict]:
    """The text as pieces to draw, in order:

    {"t": "text", "v": "...", "b": bool, "i": bool, "u": bool}, {"t": "maths", "v": tex, "b": ..., "i": ..., "u": ...},
    {"t": "blank", "n": 1}, {"t": "br"}.
    """
    tokens = _tokens(text or "")
    used = _paired(tokens)
    style = {"b": False, "i": False, "u": False}
    out: list[dict] = []
    blanks = 0
    for index, (kind, value) in enumerate(tokens):
        if kind == _MARK and index in used:
            style[value] = not style[value]
            continue
        if kind == _MARK:
            kind, value = _TEXT, _MARK_TEXT[value]
        if kind == _TEXT:
            last = out[-1] if out else None
            if last and last["t"] == "text" and all(last[k] == style[k] for k in "biu"):
                last["v"] += value
            else:
                out.append({"t": "text", "v": value, **style})
        elif kind == _MATHS:
            out.append({"t": "maths", "v": value, **style})
        elif kind == _BLANK:
            blanks += 1
            out.append({"t": "blank", "n": blanks})
        else:
            out.append({"t": "br"})
    return out


def maths_in(text: str) -> list[str]:
    return [piece["v"] for piece in pieces(text) if piece["t"] == "maths"]


def blank_count(text: str) -> int:
    return sum(1 for piece in pieces(text) if piece["t"] == "blank")


def check(text: str) -> str:
    """Why this text cannot be printed, or "" if it can: every piece of maths must be closed, and be maths SkulGen
    can print."""
    for piece in pieces(text):
        if piece["t"] == "maths":
            problem = check_maths(piece["v"])
            if problem:
                return problem
        elif piece["t"] == "text" and "\\(" in piece["v"]:
            return "A piece of maths has no \\) at its end."
    return ""


def plain(text: str) -> str:
    """The words without markers, maths as its TeX: for searching the question bank and for notices to nobody."""
    out = []
    for piece in pieces(text):
        if piece["t"] in ("text", "maths"):
            out.append(piece["v"])
        elif piece["t"] == "blank":
            out.append("____")
        else:
            out.append(" ")
    return " ".join("".join(out).split())
