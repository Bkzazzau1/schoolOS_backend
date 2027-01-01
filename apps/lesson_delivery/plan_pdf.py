"""Lesson plans as a PDF, to print or keep (docs/contracts/lesson-plan-signing.md, "Printing").

A teacher prints their plans for one week (Monday to Sunday) or for every week of a term. Whoever signs plans prints
one plan, or every plan they sign for one week, from every teacher, class by class (one class, if they choose).
Every plan chosen goes in, one to a page, under the school's header. A signed plan carries
the signature it was signed with, the signer's name and title and the date; any other plan is stamped
"Not signed yet" and says why. When there is more than one plan, the first page lists them.
Made while the person waits and never kept.
"""

import uuid
from datetime import date, timedelta
from html import escape

from django.db.models import Q
from django.utils import timezone

from apps.academics.models import AcademicLifecycleStatus, AcademicTerm, TeachingAssignment
from apps.designs import shared

from . import access, signatures
from .constants import MAX_PLANS_PER_PDF
from .models import LessonPlanReview, LessonPlanReviewDecision, LessonPlanState

RendererUnavailable = shared.RendererUnavailable

_SECTIONS = (
    ("objectives", "Learning objectives"),
    ("starter", "Starter"),
    ("activities", "Teaching activities"),
    ("assessment", "Assessment"),
    ("resources", "Resources"),
)


class NothingToPrint(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def long_date(value: date) -> str:
    return f"{value:%A} {value.day} {value:%B %Y}"


def week_of(value: date) -> date:
    return value - timedelta(days=value.weekday())


# -- which plans ---------------------------------------------------------------------------------------------------


def teacher_plans(membership, *, week: date | None = None, term_id: str | None = None) -> tuple[list, str]:
    """This teacher's plans for one week, or for every week of a term (the active one unless another is named),
    oldest lesson first, and what the PDF is called. Their plans are the ones they wrote and the ones for lessons
    they teach now."""
    from .services import effective_teacher_id
    from .signing import _rows

    rows = _rows(membership.school)
    if week is not None:
        start = week_of(week)
        rows = rows.filter(lesson_date__gte=start, lesson_date__lte=start + timedelta(days=6))
        title = f"Lesson plans for the week of {start.day} {start:%B %Y}"
    else:
        terms = AcademicTerm.objects.filter(session__school=membership.school).select_related("session")
        if term_id:
            try:
                term = terms.filter(id=uuid.UUID(str(term_id))).first()
            except ValueError:
                term = None
        else:
            term = terms.filter(status=AcademicLifecycleStatus.ACTIVE).order_by("-starts_on").first()
        if term is None:
            raise NothingToPrint("There is no such term here." if term_id else "There is no current term.")
        rows = rows.filter(timetable_entry__term=term)
        title = f"Lesson plans: {term.name}, {term.session.name}"
    taught = TeachingAssignment.objects.filter(teacher_membership=membership, ended_at__isnull=True).values(
        "class_subject_id"
    )
    rows = rows.filter(Q(author_membership=membership) | Q(class_subject_id__in=taught)).order_by(
        "lesson_date", "timetable_entry__starts_at", "external_id"
    )
    plans = [
        plan for plan in rows[: MAX_PLANS_PER_PDF + 1]
        if plan.author_membership_id == membership.id or effective_teacher_id(plan) == membership.id
    ]
    if not plans:
        raise NothingToPrint("You have no lesson plans for that week." if week else "You have no lesson plans this term.")
    if len(plans) > MAX_PLANS_PER_PDF:
        raise NothingToPrint(f"That is more than {MAX_PLANS_PER_PDF} plans. Print one week at a time.")
    return plans, title


#: The weeks a signer is offered to print: this many back from this week, and this many ahead.
SIGNER_WEEKS_BACK = 26
SIGNER_WEEKS_AHEAD = 4
#: The most plans looked at to find them, so one request never reads a whole school's history.
_SIGNER_ROWS = 6000


def _signed_by_them(membership, rows) -> list:
    """The plans among these that this person signs, sent for signing or already decided (never a draft)."""
    rows = rows.exclude(state=LessonPlanState.DRAFT)
    return [plan for plan in rows[:_SIGNER_ROWS] if access.may_sign(membership, plan)]


def _class_order(plan) -> tuple:
    academic_class = plan.class_subject.academic_class
    return (academic_class.level_order, academic_class.name.casefold(), plan.lesson_date,
            plan.timetable_entry.starts_at, plan.external_id)


def signer_weeks(membership) -> list[dict]:
    """The weeks holding plans this person signs, newest first: how many plans, how many signed, and the classes."""
    from .signing import _rows

    this_week = week_of(timezone.localdate())
    rows = _rows(membership.school).filter(
        lesson_date__gte=this_week - timedelta(weeks=SIGNER_WEEKS_BACK),
        lesson_date__lt=this_week + timedelta(weeks=SIGNER_WEEKS_AHEAD + 1),
    ).order_by("-lesson_date")
    weeks: dict = {}
    for plan in _signed_by_them(membership, rows):
        week = weeks.setdefault(week_of(plan.lesson_date), {"plans": 0, "signed": 0, "classes": {}})
        week["plans"] += 1
        week["signed"] += plan.state == LessonPlanState.APPROVED
        academic_class = plan.class_subject.academic_class
        entry = week["classes"].setdefault(academic_class.id, {
            "id": str(academic_class.id), "name": academic_class.name, "section": academic_class.section,
            "order": (academic_class.level_order, academic_class.name.casefold()), "plans": 0,
        })
        entry["plans"] += 1
    return [
        {
            "week": monday.isoformat(),
            "plans": week["plans"],
            "signed": week["signed"],
            "classes": [
                {key: value for key, value in item.items() if key != "order"}
                for item in sorted(week["classes"].values(), key=lambda item: item["order"])
            ],
        }
        for monday, week in sorted(weeks.items(), reverse=True)
    ]


def signer_plans(membership, *, week: date, class_id: str | None = None) -> tuple[list, str]:
    """Every plan this person signs for the week of that day, from every teacher, class by class, and what the
    PDF is called; only one class's when a class is named."""
    from .signing import _rows

    start = week_of(week)
    rows = _rows(membership.school).filter(lesson_date__gte=start, lesson_date__lte=start + timedelta(days=6))
    if class_id:
        try:
            rows = rows.filter(class_subject__academic_class_id=uuid.UUID(str(class_id)))
        except ValueError:
            raise NothingToPrint("There is no such class here.") from None
    plans = sorted(_signed_by_them(membership, rows), key=_class_order)
    if not plans:
        raise NothingToPrint("There are no plans for you to sign that week." if not class_id
                             else "There are no plans of that class for you to sign that week.")
    if len(plans) > MAX_PLANS_PER_PDF:
        raise NothingToPrint(f"That is more than {MAX_PLANS_PER_PDF} plans. Print one class at a time.")
    title = f"Lesson plans for the week of {start.day} {start:%B %Y}"
    if class_id:
        title += f", {plans[0].class_subject.academic_class.name}"
    return plans, title


def _decisions(plans) -> dict:
    """The decision on each plan's current version, if any."""
    found = {}
    rows = LessonPlanReview.objects.filter(plan__in=plans).select_related("signature")
    versions = {plan.id: plan.version for plan in plans}
    for review in rows:
        if versions.get(review.plan_id) == review.plan_version:
            found[review.plan_id] = review
    return found


# -- the pages -----------------------------------------------------------------------------------------------------


def _words(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return '<p class="none">Not written.</p>'
    return "".join(f"<p>{escape(part).replace(chr(10), '<br>')}</p>" for part in value.split("\n\n") if part.strip())


def _header(header) -> str:
    logo = f'<img class="logo" alt="" src="{header.logo}">' if header.logo else ""
    lines = [f'<div class="name">{escape(header.school_name)}</div>']
    if header.motto:
        lines.append(f'<div class="motto">{escape(header.motto)}</div>')
    contact = " · ".join(v for v in (header.address, *header.contacts) if v)
    if contact:
        lines.append(f'<div class="contact">{escape(contact)}</div>')
    return f'<header class="school" style="border-color:{header.main}">{logo}<div class="who">{"".join(lines)}</div></header>'


def _why_unsigned(plan, review) -> str:
    if plan.state == LessonPlanState.SUBMITTED:
        return "Waiting for signature."
    if plan.state == LessonPlanState.NEEDS_CHANGES:
        who = escape(review.signer_name) if review is not None and review.signer_name else "The signer"
        note = f": {escape(plan.review_comment)}" if plan.review_comment else "."
        return f"Returned for changes by {who}{note}"
    return "Not sent for signing yet."


def _signature(plan, review, pictures: dict) -> str:
    if review is None or review.decision != LessonPlanReviewDecision.APPROVED or plan.state != LessonPlanState.APPROVED:
        return (f'<div class="unsigned"><div class="stamp">Not signed yet</div>'
                f'<div class="why">{_why_unsigned(plan, review)}</div></div>')
    if review.signature_id not in pictures:
        data = signatures.picture_bytes(review.signature) if review.signature_id else None
        pictures[review.signature_id] = shared.data_uri(data, max_side=shared.pixels_for(70)) if data else None
    picture = pictures[review.signature_id]
    mark = f'<img class="sig" alt="Signature" src="{picture}">' if picture else '<div class="sig gone">Signed</div>'
    when = long_date(review.reviewed_at.date())
    title = f", {escape(review.signer_title)}" if review.signer_title else ""
    return (f'<div class="signed"><div class="label">Approved and signed</div>{mark}<div class="rule"></div>'
            f'<div class="who"><b>{escape(review.signer_name)}</b>{title}</div><div class="when">{when}</div></div>')


def _plan_page(plan, review, header_html: str, pictures: dict, *, first: bool) -> str:
    from .services import _membership_name

    entry = plan.timetable_entry
    topic = plan.curriculum_topic
    facts = [
        ("Class", plan.class_subject.academic_class.name),
        ("Subject", plan.class_subject.subject.name),
        ("Date", long_date(plan.lesson_date)),
        ("Period", f"{entry.period_number} · {entry.starts_at:%H:%M} to {entry.ends_at:%H:%M}"),
        ("Term", f"{entry.term.name}, {entry.term.session.name}"),
        ("Room", entry.room or "Not set"),
        ("Topic", f"Week {topic.sequence}: {topic.title}"),
        ("Teacher", _membership_name(plan.author_membership)),
    ]
    rows = "".join(
        f"<tr><th>{escape(facts[i][0])}</th><td>{escape(facts[i][1])}</td>"
        f"<th>{escape(facts[i + 1][0])}</th><td>{escape(facts[i + 1][1])}</td></tr>"
        for i in range(0, len(facts), 2)
    )
    parts = "".join(
        f'<section class="part"><h2>{label}</h2>{_words(getattr(plan, field))}</section>' for field, label in _SECTIONS
    )
    tag = "" if plan.state == LessonPlanState.APPROVED else '<div class="tag">Not signed yet</div>'
    breaking = "" if first else " next"
    return (f'<article class="plan{breaking}">{tag}{header_html}<div class="title">Lesson plan</div>'
            f'<table class="facts">{rows}</table>{parts}{_signature(plan, review, pictures)}</article>')


def _contents(plans, decisions, title: str, header_html: str, *, teachers: bool) -> str:
    from .services import _membership_name

    signed = sum(1 for plan in plans if plan.state == LessonPlanState.APPROVED)
    rows = []
    for plan in plans:
        review = decisions.get(plan.id)
        state = ("Signed by " + escape(review.signer_name)) if plan.state == LessonPlanState.APPROVED and review else (
            "Not signed yet"
        )
        teacher = f"<td>{escape(_membership_name(plan.author_membership))}</td>" if teachers else ""
        rows.append(
            f"<tr><td>{plan.lesson_date:%a %d %b}</td><td>{escape(plan.class_subject.academic_class.name)}</td>"
            f"<td>{escape(plan.class_subject.subject.name)}</td>{teacher}<td>{escape(plan.curriculum_topic.title)}</td>"
            f"<td class=\"{'ok' if plan.state == LessonPlanState.APPROVED else 'not'}\">{state}</td></tr>"
        )
    heads = "<th>Date</th><th>Class</th><th>Subject</th>" + ("<th>Teacher</th>" if teachers else "")
    return (f'<article class="contents">{header_html}<div class="title">{escape(title)}</div>'
            f'<div class="count">{len(plans)} plans · {signed} signed · {len(plans) - signed} not signed yet</div>'
            f'<table class="list"><tr>{heads}<th>Topic</th><th>Signature</th></tr>'
            f'{"".join(rows)}</table></article>')


_CSS = """
@page { size: A4; margin: 14mm 15mm 16mm 15mm;
  @bottom-left { content: "%(title)s"; font: 7.5pt "SkulGen Noto Sans"; color: #555; }
  @bottom-right { content: "Page " counter(page) " of " counter(pages); font: 7.5pt "SkulGen Noto Sans"; color: #555; } }
body { font-family: "SkulGen Noto Sans", sans-serif; font-size: 10.5pt; line-height: 1.4; color: #1A1A1A; }
article.next { break-before: page; } article { position: relative; }
header.school { display: flex; align-items: center; gap: 4mm; border-bottom: 2pt solid; padding-bottom: 2mm; }
header.school .logo { width: 17mm; height: 17mm; object-fit: contain; }
header.school .who { flex: 1; text-align: center; }
.name { font-size: 1.35em; font-weight: bold; text-transform: uppercase; }
.motto { font-style: italic; font-size: 0.9em; } .contact { font-size: 0.78em; }
.title { margin: 3mm 0 2mm; text-align: center; font-weight: bold; font-size: 1.15em; text-transform: uppercase; }
.count { text-align: center; margin-bottom: 3mm; }
table.facts { width: 100%%; border-collapse: collapse; margin-bottom: 3mm; }
table.facts th, table.facts td { border: 0.6pt solid #999; padding: 1.2mm 2mm; text-align: left; vertical-align: top; }
table.facts th { width: 16%%; background: #F2F2F2; font-weight: bold; font-size: 0.9em; }
table.facts td { width: 34%%; }
section.part { margin: 0 0 2.5mm; break-inside: avoid-page; }
section.part h2 { font-size: 0.95em; text-transform: uppercase; margin: 0 0 0.8mm; padding-bottom: 0.5mm;
  border-bottom: 0.6pt solid #CCC; break-after: avoid; }
section.part p { margin: 0 0 1.2mm; } .none { color: #777; font-style: italic; }
.signed, .unsigned { margin-top: 5mm; width: 75mm; margin-left: auto; break-inside: avoid; }
.signed .label { font-size: 0.8em; text-transform: uppercase; color: #444; }
.signed img.sig { display: block; max-width: 70mm; max-height: 22mm; margin: 1mm 0 0; }
.signed .sig.gone { height: 14mm; font-style: italic; color: #555; }
.signed .rule { border-top: 0.6pt solid #000; margin-top: 0.5mm; }
.signed .who { margin-top: 1mm; } .signed .when { font-size: 0.85em; color: #444; }
.unsigned { border: 1.6pt solid #B3261E; color: #B3261E; padding: 2mm 3mm; text-align: center; }
.unsigned .stamp { font-weight: bold; font-size: 1.25em; text-transform: uppercase; letter-spacing: 1pt; }
.unsigned .why { font-size: 0.85em; color: #5A1A16; }
.tag { position: absolute; top: -8mm; right: 0; font-size: 7.5pt; font-weight: bold; color: #B3261E;
  text-transform: uppercase; letter-spacing: 0.6pt; }
table.list { width: 100%%; border-collapse: collapse; font-size: 0.9em; }
table.list th, table.list td { border-bottom: 0.5pt solid #BBB; padding: 1.2mm 1.5mm; text-align: left; vertical-align: top; }
table.list th { background: #F2F2F2; } table.list tr { break-inside: avoid; }
td.ok { color: #1B5E20; } td.not { color: #B3261E; font-weight: bold; }
"""


def build(school, plans, *, title: str, teachers: bool = False) -> str:
    """The pages as HTML. ``teachers`` adds each plan's teacher to the first page, for plans from many teachers."""
    header_html = _header(shared.school_header(school, logo_mm=17))
    decisions = _decisions(plans)
    pictures: dict = {}
    body = []
    if len(plans) > 1:
        body.append(_contents(plans, decisions, title, header_html, teachers=teachers))
    for plan in plans:
        body.append(_plan_page(plan, decisions.get(plan.id), header_html, pictures, first=not body))
    # Written into the stylesheet, so nothing that could end a CSS string or the <style> element.
    footer = "".join(c for c in title if c not in '"\\<>' and c.isprintable())
    css = _CSS % {"title": footer}
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{css}</style></head>'
            f"<body>{''.join(body)}</body></html>")


def make(school, plans, *, title: str, teachers: bool = False) -> bytes:
    """The PDF. Raises RendererUnavailable when this server cannot make one."""
    return shared.html_to_pdf(build(school, plans, title=title, teachers=teachers))


def file_name(words: str) -> str:
    name = "".join(c if c.isalnum() or c in " ._-" else " " for c in words)
    return " ".join(name.split())[:120] or "lesson-plans"
