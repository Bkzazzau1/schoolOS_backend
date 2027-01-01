"""A paper's questions: what the app sends, what is kept, and how the marks add up (docs/contracts/question-papers.md).

`clean()` turns what the app sent into the stored document, or refuses it (Rejected) when it is not a paper at all: a
wrong shape, too long, too many. A paper being written may be unfinished, so missing answers, empty words and maths
that cannot be printed are not refusals: `problems()` lists them, and a paper with any problem cannot be sent for
review.

Marks are in halves (2.5 is allowed, 2.25 is not) and the server adds them up: a question with parts is worth the sum
of its parts, a section that says "answer any 3" is worth its 3 best-paid questions.
"""

import re
import uuid
from decimal import Decimal, InvalidOperation

from apps.core.errors import Rejected

from . import markup
from .constants import (
    LOCAL_ID, MAX_GRAPH_CM, MAX_INSTRUCTIONS, MAX_LINES, MAX_MARKS, MAX_MATCHING_LEFT, MAX_MATCHING_RIGHT,
    MAX_OPTIONS, MAX_PARTS, MAX_QUESTIONS, MAX_SECTIONS, MAX_SHORT_TEXT, MAX_TABLE_COLUMNS, MAX_TABLE_ROWS, MAX_TEXT,
    MAX_TITLE, MIN_OPTIONS, PICTURE_WIDTHS_MM, QuestionType,
)

_ID = re.compile(LOCAL_ID)
_OBJECTIVE = {QuestionType.CHOICE, QuestionType.TRUE_FALSE, QuestionType.FILL, QuestionType.MATCHING}
#: Questions that may leave space to answer on the paper itself.
_SPACED = {QuestionType.SHORT, QuestionType.THEORY}


def _text(value, where: str, *, limit: int = MAX_TEXT) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise Rejected(f"{where} must be text.")
    value = value.replace("\r\n", "\n").strip()
    if len(value) > limit:
        raise Rejected(f"{where} may be at most {limit} characters.")
    return value


def _local_id(value, where: str, seen: set) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise Rejected(f"{where} needs an id of letters, numbers, - or _ (at most 40).")
    if value in seen:
        raise Rejected(f"{where} has the same id as another part of the paper.")
    seen.add(value)
    return value


def _list(value, where: str, limit: int) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise Rejected(f"{where} must be a list.")
    if len(value) > limit:
        raise Rejected(f"{where} may have at most {limit}.")
    return value


def halves(value, where: str) -> int | None:
    """Marks as a whole number of halves, or None when none were given."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise Rejected(f"{where}: marks must be a number.")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise Rejected(f"{where}: marks must be a number.")
    doubled = number * 2
    if doubled != doubled.to_integral_value() or number <= 0 or number > MAX_MARKS:
        raise Rejected(f"{where}: marks must be between ½ and {MAX_MARKS}, in halves.")
    return int(doubled)


def as_marks(half_count: int | None):
    """Halves back to a number for JSON: 2 stays 2, 5 halves is 2.5."""
    if half_count is None:
        return None
    return half_count // 2 if half_count % 2 == 0 else half_count / 2


def _table(value, where: str):
    if value in (None, []):
        return None
    rows = _list(value, f"{where}: the table", MAX_TABLE_ROWS)
    width = None
    out = []
    for row in rows:
        cells = _list(row, f"{where}: a table row", MAX_TABLE_COLUMNS)
        if not cells:
            raise Rejected(f"{where}: a table row is empty.")
        if width is not None and len(cells) != width:
            raise Rejected(f"{where}: every row of the table needs the same number of cells.")
        width = len(cells)
        out.append([_text(cell, f"{where}: a table cell", limit=MAX_SHORT_TEXT) for cell in cells])
    return out


def _picture(value, where: str):
    if value in (None, {}):
        return None
    if not isinstance(value, dict):
        raise Rejected(f"{where}: the picture must be an object.")
    try:
        asset = str(uuid.UUID(str(value.get("asset"))))
    except ValueError:
        raise Rejected(f"{where}: the picture needs the id of an uploaded file.")
    size = value.get("size") or "medium"
    if size not in PICTURE_WIDTHS_MM:
        raise Rejected(f"{where}: a picture is small, medium or large.")
    return {"asset": asset, "size": size}


def _space(value, where: str):
    if value in (None, {}):
        return {"kind": "none"}
    if not isinstance(value, dict):
        raise Rejected(f"{where}: the answer space must be an object.")
    kind = value.get("kind") or "none"
    if kind == "none":
        return {"kind": "none"}
    if kind == "lines":
        count = value.get("lines")
        if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_LINES:
            raise Rejected(f"{where}: leave between 1 and {MAX_LINES} lines.")
        return {"kind": "lines", "lines": count}
    if kind == "graph":
        height = value.get("cm")
        if not isinstance(height, int) or isinstance(height, bool) or not 3 <= height <= MAX_GRAPH_CM:
            raise Rejected(f"{where}: a graph box is between 3 and {MAX_GRAPH_CM} cm tall.")
        return {"kind": "graph", "cm": height}
    raise Rejected(f"{where}: the answer space is none, lines or a graph box.")


def _topic(value, where: str, topic_ids: set[str] | None):
    if value in (None, ""):
        return None
    value = str(value)
    if topic_ids is not None and value not in topic_ids:
        raise Rejected(f"{where}: the topic is not one of this subject's topics.")
    return value


def _part(value, where: str, seen: set, *, depth: int, topic_ids) -> dict:
    if not isinstance(value, dict):
        raise Rejected(f"{where} must be an object.")
    part = {
        "id": _local_id(value.get("id"), where, seen),
        "text": _text(value.get("text"), where),
        "table": _table(value.get("table"), where),
        "picture": _picture(value.get("picture"), where),
        "answer": _text(value.get("answer"), f"{where}: the model answer"),
        "guide": _text(value.get("guide"), f"{where}: the marking guide", limit=MAX_INSTRUCTIONS),
        "space": _space(value.get("space"), where),
        "parts": [],
    }
    subparts = _list(value.get("parts"), f"{where}: the parts", MAX_PARTS)
    if subparts and depth >= 2:
        raise Rejected(f"{where}: a part's parts cannot have parts of their own.")
    part["parts"] = [
        _part(item, f"{where} ({_label(index, depth + 1)})", seen, depth=depth + 1, topic_ids=topic_ids)
        for index, item in enumerate(subparts)
    ]
    if part["parts"]:
        part["marks"] = None
        part["space"] = {"kind": "none"}
        part["answer"] = ""
    else:
        part["marks"] = as_marks(halves(value.get("marks"), where))
    return part


def _question(value, where: str, seen: set, topic_ids) -> dict:
    if not isinstance(value, dict):
        raise Rejected(f"{where} must be an object.")
    kind = value.get("type")
    if kind not in QuestionType.values:
        raise Rejected(f"{where}: the question type is not one SkulGen knows.")
    question = {
        "id": _local_id(value.get("id"), where, seen),
        "type": kind,
        "text": _text(value.get("text"), where),
        "table": _table(value.get("table"), where),
        "picture": _picture(value.get("picture"), where),
        "topicId": _topic(value.get("topicId"), where, topic_ids),
        "guide": _text(value.get("guide"), f"{where}: the marking guide", limit=MAX_INSTRUCTIONS),
    }
    marks = halves(value.get("marks"), where)
    answer = value.get("answer")
    if kind == QuestionType.CHOICE:
        options = _list(value.get("options"), f"{where}: the options", MAX_OPTIONS)
        question["options"] = [_text(o, f"{where}: an option", limit=MAX_SHORT_TEXT) for o in options]
        if answer is not None and (not isinstance(answer, int) or isinstance(answer, bool)):
            raise Rejected(f"{where}: the right option is given by its number.")
        question["answer"] = answer if answer is not None and 0 <= answer < len(options) else None
        question["marks"] = as_marks(marks if marks is not None else 2)
    elif kind == QuestionType.TRUE_FALSE:
        if answer is not None and not isinstance(answer, bool):
            raise Rejected(f"{where}: the answer is true or false.")
        question["answer"] = answer
        question["marks"] = as_marks(marks if marks is not None else 2)
    elif kind == QuestionType.FILL:
        answers = _list(answer, f"{where}: the answers", 20)
        question["answer"] = [_text(a, f"{where}: an answer", limit=MAX_SHORT_TEXT) for a in answers]
        question["marks"] = as_marks(marks if marks is not None else 2)
    elif kind == QuestionType.MATCHING:
        left = _list(value.get("left"), f"{where}: column A", MAX_MATCHING_LEFT)
        right = _list(value.get("right"), f"{where}: column B", MAX_MATCHING_RIGHT)
        question["left"] = [_text(item, f"{where}: column A", limit=MAX_SHORT_TEXT) for item in left]
        question["right"] = [_text(item, f"{where}: column B", limit=MAX_SHORT_TEXT) for item in right]
        pairs = _list(answer, f"{where}: the answers", MAX_MATCHING_LEFT)
        chosen = []
        for index in range(len(left)):
            pick = pairs[index] if index < len(pairs) else None
            if pick is not None and (not isinstance(pick, int) or isinstance(pick, bool)):
                raise Rejected(f"{where}: each answer in column A names an item of column B by its number.")
            chosen.append(pick if pick is not None and 0 <= pick < len(right) else None)
        question["answer"] = chosen
        question["marks"] = as_marks(marks if marks is not None else 2 * max(len(left), 1))
    elif kind == QuestionType.SHORT:
        question["answer"] = _text(answer, f"{where}: the model answer")
        question["space"] = _space(value.get("space"), where)
        question["marks"] = as_marks(marks)
    else:
        parts = _list(value.get("parts"), f"{where}: the parts", MAX_PARTS)
        question["parts"] = [
            _part(item, f"{where} ({_label(index, 1)})", seen, depth=1, topic_ids=topic_ids)
            for index, item in enumerate(parts)
        ]
        if question["parts"]:
            question["answer"] = ""
            question["space"] = {"kind": "none"}
            question["marks"] = None
        else:
            question["answer"] = _text(answer, f"{where}: the model answer")
            question["space"] = _space(value.get("space"), where)
            question["marks"] = as_marks(marks)
    return question


def _section(value, index: int, seen: set, topic_ids) -> dict:
    where = f"Section {chr(65 + index)}"
    if not isinstance(value, dict):
        raise Rejected(f"{where} must be an object.")
    answer = value.get("answer") or {"mode": "all"}
    if not isinstance(answer, dict) or answer.get("mode") not in ("all", "any"):
        raise Rejected(f"{where}: pupils answer all of it, or any number of its questions.")
    if answer["mode"] == "any":
        count = answer.get("count")
        if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_QUESTIONS:
            raise Rejected(f"{where}: say how many questions pupils answer.")
        answer = {"mode": "any", "count": count}
    else:
        answer = {"mode": "all"}
    section = {
        "id": _local_id(value.get("id"), where, seen),
        "title": _text(value.get("title"), f"{where}: the title", limit=MAX_TITLE),
        "instructions": _text(value.get("instructions"), f"{where}: the instructions", limit=MAX_INSTRUCTIONS),
        "answer": answer,
    }
    questions = _list(value.get("questions"), f"{where}: the questions", MAX_QUESTIONS)
    section["questions"] = [
        _question(item, f"{where}, question {number + 1}", seen, topic_ids) for number, item in enumerate(questions)
    ]
    return section


def clean(document, *, topic_ids: set[str] | None = None) -> dict:
    """The document to keep, from what the app sent. Refuses anything that is not a paper at all."""
    if document is None:
        document = {}
    if not isinstance(document, dict):
        raise Rejected("The paper's questions must be an object.")
    sections = _list(document.get("sections"), "The paper's sections", MAX_SECTIONS)
    seen: set = set()
    cleaned = {"sections": [_section(item, index, seen, topic_ids) for index, item in enumerate(sections)]}
    if question_count(cleaned) > MAX_QUESTIONS:
        raise Rejected(f"A paper may have at most {MAX_QUESTIONS} questions.")
    return cleaned


# -- numbering and marks -----------------------------------------------------------------------------------------

_ROMAN = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"]


def _label(index: int, depth: int) -> str:
    return chr(ord("a") + index) if depth == 1 else _ROMAN[index]


def part_label(index: int, depth: int) -> str:
    """(a), (b) for a question's parts; (i), (ii) for a part's parts."""
    return _label(index, depth)


def section_name(section: dict, index: int) -> str:
    return section.get("title") or f"Section {chr(65 + index)}"


def question_count(document: dict) -> int:
    return sum(len(section["questions"]) for section in document.get("sections", []))


def _part_halves(part: dict) -> int | None:
    if part["parts"]:
        values = [_part_halves(p) for p in part["parts"]]
        return None if any(v is None for v in values) else sum(values)
    return halves(part.get("marks"), "A part")


def question_halves(question: dict) -> int | None:
    if question["type"] == QuestionType.THEORY and question.get("parts"):
        values = [_part_halves(p) for p in question["parts"]]
        return None if any(v is None for v in values) else sum(values)
    return halves(question.get("marks"), "A question")


def section_halves(section: dict) -> int | None:
    values = [question_halves(q) for q in section["questions"]]
    if any(v is None for v in values):
        return None
    if section["answer"]["mode"] == "any":
        return sum(sorted(values, reverse=True)[: section["answer"]["count"]])
    return sum(values)


def marks(document: dict) -> dict:
    """{"total": number or None, "sections": [number or None, ...], "questions": {id: number or None}}: None where
    some marks are still missing."""
    sections = [section_halves(s) for s in document["sections"]]
    questions = {q["id"]: as_marks(question_halves(q)) for s in document["sections"] for q in s["questions"]}
    total = None if any(v is None for v in sections) else sum(sections)
    return {"total": as_marks(total), "sections": [as_marks(v) for v in sections], "questions": questions}


# -- what still stops a paper going for review ------------------------------------------------------------------


def _words(problems: list, where: str, text: str, *, required: bool, what: str = "words") -> None:
    if required and not text.strip():
        problems.append(f"{where}: write its {what}.")
        return
    problem = markup.check(text)
    if problem:
        problems.append(f"{where}: {problem}")


def _part_problems(problems: list, part: dict, where: str) -> None:
    _words(problems, where, part["text"], required=not part["parts"] and not part["picture"] and not part["table"])
    _words(problems, where, part["answer"], required=False)
    _words(problems, where, part["guide"], required=False)
    for cell in [c for row in part["table"] or [] for c in row]:
        _words(problems, where, cell, required=False)
    if not part["parts"] and part["marks"] is None:
        problems.append(f"{where}: give it marks.")
    for index, sub in enumerate(part["parts"]):
        _part_problems(problems, sub, f"{where}({part_label(index, 2)})")


def _question_problems(problems: list, question: dict, where: str) -> None:
    kind = question["type"]
    needs_words = kind not in (QuestionType.MATCHING,) and not question["picture"] and not question["table"]
    if kind == QuestionType.THEORY and question.get("parts"):
        needs_words = False
    _words(problems, where, question["text"], required=needs_words)
    _words(problems, where, question["guide"], required=False)
    for cell in [c for row in question["table"] or [] for c in row]:
        _words(problems, where, cell, required=False)
    if kind == QuestionType.CHOICE:
        if len(question["options"]) < MIN_OPTIONS:
            problems.append(f"{where}: give it at least {MIN_OPTIONS} options.")
        for letter, option in zip("ABCDE", question["options"]):
            _words(problems, f"{where}, option {letter}", option, required=True)
        if question["answer"] is None:
            problems.append(f"{where}: choose the right option.")
    elif kind == QuestionType.TRUE_FALSE:
        if question["answer"] is None:
            problems.append(f"{where}: say whether it is true or false.")
    elif kind == QuestionType.FILL:
        blanks = markup.blank_count(question["text"])
        if blanks == 0:
            problems.append(f"{where}: put a blank (three underscores) where the answer goes.")
        answers = question["answer"]
        if blanks and (len(answers) < blanks or not all(a.strip() for a in answers[:blanks])):
            problems.append(f"{where}: give the answer for every blank.")
        for answer in answers:
            _words(problems, where, answer, required=False)
    elif kind == QuestionType.MATCHING:
        if len(question["left"]) < 2 or len(question["right"]) < len(question["left"]):
            problems.append(f"{where}: column A needs at least 2 items and column B at least as many.")
        for item in question["left"] + question["right"]:
            _words(problems, where, item, required=True, what="items")
        if any(pick is None for pick in question["answer"]):
            problems.append(f"{where}: match every item in column A.")
    elif kind == QuestionType.SHORT or not question.get("parts"):
        _words(problems, where, question["answer"], required=False)
    if kind == QuestionType.THEORY and question.get("parts"):
        for index, part in enumerate(question["parts"]):
            _part_problems(problems, part, f"{where}({part_label(index, 1)})")
    elif question.get("marks") is None:
        problems.append(f"{where}: give it marks.")


def problems(document: dict) -> list[str]:
    """What still has to be done before the paper can go for review, in the order it appears."""
    found: list[str] = []
    if not document["sections"]:
        return ["Add a section and its questions."]
    for index, section in enumerate(document["sections"]):
        name = section_name(section, index)
        _words(found, name, section["instructions"], required=False)
        if not section["questions"]:
            found.append(f"{name}: add its questions.")
            continue
        if section["answer"]["mode"] == "any" and section["answer"]["count"] > len(section["questions"]):
            found.append(f"{name}: it asks for more answers than it has questions.")
        for number, question in enumerate(section["questions"]):
            _question_problems(found, question, f"{name}, question {number + 1}")
    return found


def picture_assets(document: dict) -> set[str]:
    """Every uploaded picture the paper uses."""
    found = set()

    def walk(item):
        if item.get("picture"):
            found.add(item["picture"]["asset"])
        for part in item.get("parts") or []:
            walk(part)

    for section in document["sections"]:
        for question in section["questions"]:
            walk(question)
    return found


def is_objective(question: dict) -> bool:
    return question["type"] in _OBJECTIVE


def may_leave_space(question: dict) -> bool:
    return question["type"] in _SPACED
