"""Attendance for the heads of the school, read-only (docs/contracts/attendance-register.md). Class teachers
call registers through sync (`class_day_register`); this is for seeing them, and for setting how many a day
each stage calls.

- GET  schools/<id>/attendance/summary/?date=YYYY-MM-DD   every class this person sees: its pupils, and each
                                                          register of the day with how many were present
- GET  schools/<id>/attendance/register/?classId=&date=&session=   one register, pupil by pupil
- GET  schools/<id>/attendance/times/                     how many registers a day each stage they see calls
- POST schools/<id>/attendance/times/                     {stage, times}: for the head of that stage

With no date, today. Refusals are 422 {"code", "message"}; anyone who sees no attendance gets 403.
"""

import datetime
import uuid

from django.db.models import Count
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.academics.models import AcademicClass, AcademicLifecycleStatus, AcademicSession
from apps.class_teachers.models import ClassTeacherAssignment
from apps.core.permissions import require_membership

from . import access
from .models import ClassDayRegister, DayMark, RegisterTime, RegisterTimes, StudentSessionMark
from .services import DEFAULT_TIMES, SESSIONS, person_name, pupils_of, sessions_for, set_times, stage_key


def _viewer(request, school_id):
    membership = require_membership(request.user, school_id, membership_id=request.query_params.get("membership"))
    if not access.sees_attendance(membership):
        raise PermissionDenied("The school's attendance is not shown to you.")
    return membership


def _refused(code: str, message: str) -> Response:
    return Response({"code": code, "message": message}, status=422)


def _day(request) -> datetime.date | None:
    raw = request.query_params.get("date")
    return parse_date(raw) if raw else timezone.localdate()


def _classes(membership) -> list[AcademicClass]:
    rows = AcademicClass.objects.filter(school_id=membership.school_id, is_active=True).order_by("level_order", "name")
    return [row for row in rows if access.sees_class(membership, row)]


def _session_id(school_id):
    sessions = AcademicSession.objects.filter(school_id=school_id)
    current = sessions.filter(status=AcademicLifecycleStatus.ACTIVE).order_by("-starts_on").first()
    current = current or sessions.order_by("-starts_on").first()
    return current.id if current else None


def _stages(membership, classes) -> list[dict]:
    names = {}
    for row in classes:
        names.setdefault(stage_key(row.section), row.section)
    kept = {row.stage: row for row in RegisterTimes.objects.filter(school_id=membership.school_id, stage__in=names)}
    result = []
    for key, name in names.items():
        row = kept.get(key)
        times = row.times if row else DEFAULT_TIMES
        result.append({
            "stage": key, "name": name, "times": times, "sessions": sessions_for(times),
            "setBy": row.set_by_name if row else "", "setAt": row.updated_at.isoformat() if row else None,
            "mayChange": access.heads_stage(membership, name),
        })
    return result


def _empty_counts() -> dict:
    return {mark: 0 for mark in DayMark.values}


class SummaryView(APIView):
    def get(self, request, school_id):
        membership = _viewer(request, school_id)
        day = _day(request)
        if day is None:
            return _refused("rejected", "date is a date: YYYY-MM-DD.")
        classes = _classes(membership)
        stages = _stages(membership, classes)
        sessions_of = {stage["stage"]: stage["sessions"] for stage in stages}
        session_id = _session_id(membership.school_id)
        registers = {
            (row.academic_class_id, row.session): row
            for row in ClassDayRegister.objects.filter(
                academic_class__in=classes, date=day,
            ).select_related("teacher_membership__user")
        }
        tallies: dict = {}
        for row in StudentSessionMark.objects.filter(register__in=registers.values()).values(
            "register_id", "status"
        ).annotate(n=Count("id")):
            tallies.setdefault(row["register_id"], _empty_counts())[row["status"]] = row["n"]
        teachers = {
            row.academic_class_id: person_name(row.teacher_membership)
            for row in ClassTeacherAssignment.objects.filter(
                academic_class__in=classes, ended_at__isnull=True
            ).select_related("teacher_membership__user")
        }
        totals = {"pupils": 0, **{session: {"classes": 0, "taken": 0, **_empty_counts()} for session in SESSIONS}}
        rows = []
        for academic_class in classes:
            pupils = len(pupils_of(academic_class, session_id))
            totals["pupils"] += pupils
            sessions = {}
            for session in sessions_of[stage_key(academic_class.section)]:
                register = registers.get((academic_class.id, session))
                total = totals[session]
                total["classes"] += 1
                if register is None:
                    sessions[session] = {"taken": False}
                    continue
                counts = tallies.get(register.id, _empty_counts())
                total["taken"] += 1
                for mark, n in counts.items():
                    total[mark] += n
                sessions[session] = {"taken": True, **counts, "by": person_name(register.teacher_membership),
                                     "at": register.submitted_at.isoformat()}
            rows.append({
                "id": str(academic_class.id), "name": academic_class.name, "section": academic_class.section,
                "pupils": pupils, "classTeacher": teachers.get(academic_class.id, ""), "sessions": sessions,
            })
        return Response({
            "date": day.isoformat(),
            "stages": stages,
            "classes": rows,
            "totals": {key: value for key, value in totals.items() if key == "pupils" or value["classes"]},
        })


class RegisterView(APIView):
    def get(self, request, school_id):
        membership = _viewer(request, school_id)
        day = _day(request)
        session = request.query_params.get("session") or RegisterTime.MORNING
        if day is None or session not in RegisterTime.values:
            return _refused("rejected", "Send date (YYYY-MM-DD) and session (morning, afternoon or evening).")
        try:
            class_id = uuid.UUID(str(request.query_params.get("classId")))
        except ValueError:
            class_id = None
        academic_class = (
            AcademicClass.objects.filter(school_id=membership.school_id, id=class_id).first() if class_id else None
        )
        if academic_class is None or not access.sees_class(membership, academic_class):
            return Response({"code": "not_found", "message": "There is no such class here."}, status=404)
        register = ClassDayRegister.objects.filter(academic_class=academic_class, date=day, session=session).select_related(
            "teacher_membership__user"
        ).first()
        marks = {}
        if register is not None:
            for mark in StudentSessionMark.objects.filter(register=register).select_related("day__student"):
                marks[mark.day.student.student_code] = mark.status
        pupils = pupils_of(academic_class, _session_id(membership.school_id))
        entries = sorted(
            ({"studentId": code, "studentName": student.full_name, "status": marks.get(code, "")}
             for code, student in pupils.items()),
            key=lambda item: (item["studentName"].casefold(), item["studentId"]),
        )
        counts = _empty_counts()
        for entry in entries:
            if entry["status"]:
                counts[entry["status"]] += 1
        return Response({
            "classId": str(academic_class.id), "className": academic_class.name, "section": academic_class.section,
            "date": day.isoformat(), "session": session, "taken": register is not None,
            "by": person_name(register.teacher_membership) if register else "",
            "at": register.submitted_at.isoformat() if register else None,
            "counts": counts, "entries": entries,
        })


class TimesView(APIView):
    def get(self, request, school_id):
        membership = _viewer(request, school_id)
        return Response({"stages": _stages(membership, _classes(membership))})

    def post(self, request, school_id):
        membership = _viewer(request, school_id)
        body = request.data if isinstance(request.data, dict) else {}
        stage, times = body.get("stage"), body.get("times")
        if not isinstance(stage, str) or not isinstance(times, int) or isinstance(times, bool) or times not in (1, 2, 3):
            return _refused("rejected", "Send the stage and how many registers a day: 1, 2 or 3.")
        named = next(
            (row.section for row in AcademicClass.objects.filter(school_id=membership.school_id, is_active=True)
             if stage_key(row.section) == stage_key(stage)),
            None,
        )
        if named is None:
            return _refused("rejected", "The school has no classes in that stage.")
        if not access.heads_stage(membership, named):
            raise PermissionDenied(f"Only the head of {named} decides how many registers it calls.")
        set_times(membership, named, times)
        return Response({"stages": _stages(membership, _classes(membership))})
