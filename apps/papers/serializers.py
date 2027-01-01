"""What the app is sent about papers (docs/contracts/question-papers.md)."""

from apps.academics.models import AcademicLifecycleStatus, CurriculumTopic, TeachingAssignment

from . import access, content, sealing, services
from .constants import PaperKind, PaperState
from .paper_html import default_title


def _name(membership) -> str:
    if membership is None:
        return ""
    user = membership.user
    full = user.get_full_name().strip() if hasattr(user, "get_full_name") else ""
    return full or getattr(user, "email", "") or ""


def _halves(value):
    return content.as_marks(value)


def summary(paper, membership) -> dict:
    class_subject = paper.class_subject
    mine = paper.author_id == membership.id
    return {
        "id": str(paper.id),
        "state": paper.state,
        "kind": paper.kind,
        "kindLabel": PaperKind(paper.kind).label,
        "title": paper.title,
        "shownTitle": paper.title or default_title(paper),
        "classSubjectId": str(class_subject.id),
        "class": {"id": str(class_subject.academic_class_id), "name": class_subject.academic_class.name,
                  "section": class_subject.academic_class.section},
        "subject": {"id": str(class_subject.subject_id), "name": class_subject.subject.name},
        "term": {"id": str(paper.term_id), "name": paper.term.name, "session": paper.term.session.name},
        "mine": mine,
        "author": _name(paper.author),
        "totalMarks": _halves(paper.total_halves),
        "questionCount": paper.question_count,
        "examDate": paper.exam_date.isoformat() if paper.exam_date else None,
        "version": paper.version,
        "returnReason": paper.return_reason if paper.state == PaperState.DRAFT else "",
        "submittedAt": paper.submitted_at.isoformat() if paper.submitted_at else None,
        "reviewedAt": paper.reviewed_at.isoformat() if paper.reviewed_at else None,
        "updatedAt": paper.updated_at.isoformat(),
    }


def _may(paper, membership) -> dict:
    reviewer = access.may_review(membership, paper)
    author = paper.author_id == membership.id
    editable = access.may_edit(membership, paper)
    return {
        "edit": editable,
        "submit": editable,
        "withdraw": author and paper.state == PaperState.REVIEW,
        "approve": reviewer and paper.state == PaperState.REVIEW,
        "return": reviewer and paper.state == PaperState.REVIEW,
        "reopen": paper.state == PaperState.APPROVED and (
            reviewer or (author and access.may_set_for(membership, paper.class_subject))
        ),
        "discard": author and paper.state == PaperState.DRAFT,
        "pdf": True,
    }


def _events(paper) -> list[dict]:
    return [
        {"action": event.action, "at": event.created_at.isoformat(), "by": _name(event.actor),
         "reason": event.reason, "detail": event.detail}
        for event in paper.events.select_related("actor__user")[:100]
    ]


def detail(paper, membership) -> dict:
    document = sealing.open_paper(paper)
    marks = content.marks(document)
    out = summary(paper, membership)
    out.update({
        "minutes": paper.minutes,
        "instructions": paper.instructions,
        "largeType": paper.large_type,
        "content": document,
        "marks": marks,
        "problems": services.readiness(paper, document) if paper.state == PaperState.DRAFT else [],
        "reviewedBy": _name(paper.reviewed_by),
        "may": _may(paper, membership),
        "topics": [
            {"id": str(topic.id), "termId": str(topic.term_id), "title": topic.title, "sequence": topic.sequence}
            for topic in CurriculumTopic.objects.filter(class_subject=paper.class_subject)
        ],
        "history": _events(paper),
    })
    return out


def choices(membership) -> dict:
    """The class subjects this teacher may set papers for, with their open terms and syllabus topics."""
    rows = []
    if access.may_set(membership):
        assignments = TeachingAssignment.objects.filter(
            teacher_membership=membership, ended_at__isnull=True
        ).select_related("class_subject__academic_class", "class_subject__subject", "class_subject__session")
        for assignment in assignments:
            class_subject = assignment.class_subject
            if not access.may_set_for(membership, class_subject):
                continue
            terms = class_subject.session.terms.exclude(status=AcademicLifecycleStatus.CLOSED)
            rows.append({
                "id": str(class_subject.id),
                "class": {"id": str(class_subject.academic_class_id), "name": class_subject.academic_class.name,
                          "section": class_subject.academic_class.section},
                "subject": {"id": str(class_subject.subject_id), "name": class_subject.subject.name},
                "session": {"id": str(class_subject.session_id), "name": class_subject.session.name},
                "terms": [{"id": str(t.id), "name": t.name, "status": t.status} for t in terms],
                "topics": [
                    {"id": str(topic.id), "termId": str(topic.term_id), "title": topic.title, "sequence": topic.sequence}
                    for topic in class_subject.topics.all()
                ],
            })
    rows.sort(key=lambda row: (row["class"]["name"], row["subject"]["name"]))
    return {
        "classSubjects": rows,
        "kinds": [{"value": k.value, "label": k.label} for k in PaperKind],
        "canSet": access.may_set(membership),
        "canReview": access.may_review_any(membership),
    }


def bank_item(item, question, membership) -> dict:
    return {
        "id": str(item.id),
        "type": item.question_type,
        "marks": _halves(item.marks_halves),
        "subject": {"id": str(item.subject_id), "name": item.subject.name},
        "class": {"id": str(item.academic_class_id), "name": item.academic_class.name},
        "topic": {"id": str(item.topic_id), "title": item.topic.title} if item.topic_id else None,
        "mine": item.author_id == membership.id,
        "addedAt": item.created_at.isoformat(),
        "question": question,
    }
