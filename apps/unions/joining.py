"""The two ways a register fills up without the administrator typing every
line: proprietors applying through the chapter's public form, and a
spreadsheet of the members the union already has.

The public form is open to the whole internet, so nothing a stranger types
there becomes a member, takes a member number, or tells them who already is
one. It only puts a line in front of the chapter's administrator.
"""

import csv
import io
import re
import zipfile
from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.errors import Rejected
from apps.transferverify.models import AssociationStatus, SchoolProprietorAssociation

from .models import ApplicationStatus, MemberStatus, UnionApplication, UnionMember
from .services import _add_to_register, _chapter, _member_fields

#: A chapter cannot have more than this many applications waiting. The form
#: is public; this is what stops it being used to fill the database.
MAX_WAITING = 300

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000
#: How many skipped rows are listed back, row by row.
MAX_REPORTED = 200


# --- Applying through the public form --------------------------------------


@transaction.atomic
def set_open_to_applications(*, user, association_id, is_open: bool) -> SchoolProprietorAssociation:
    association = _chapter(user, association_id)
    association.open_to_applications = bool(is_open)
    association.save(update_fields=["open_to_applications", "updated_at"])
    return association


def joining_form(association_id) -> dict | None:
    """What the public form shows for a chapter's link: the chapter and the
    active chapters under it, so a proprietor picks their own. None when the
    link is not (or no longer) open."""
    try:
        association = SchoolProprietorAssociation.objects.get(id=association_id)
    except (SchoolProprietorAssociation.DoesNotExist, ValueError, TypeError, ValidationError):
        return None
    if association.status != AssociationStatus.ACTIVE or not association.open_to_applications:
        return None
    under = [c for c in association.descendants() if c.status == AssociationStatus.ACTIVE]
    return {"association": association, "chapters": [association, *sorted(under, key=lambda c: c.name.lower())]}


@transaction.atomic
def apply_to_join(*, association_id, payload: dict) -> None:
    """Returns nothing on purpose: the form says the same thing whether the
    application was stored or the person is already known, so it cannot be
    used to find out whose phone number is on a union's register."""
    form = joining_form(association_id)
    if form is None:
        raise Rejected("This chapter is not taking applications at the moment.")
    chosen = str(payload.get("chapter_id") or form["association"].id)
    chapter = next((c for c in form["chapters"] if str(c.id) == chosen), None)
    if chapter is None:
        raise Rejected("Choose your chapter from the list.")
    fields = _member_fields(payload)
    if not fields["phone"]:
        raise Rejected("Enter your phone number.")
    if not fields["school_name"]:
        raise Rejected("Enter the name of your school.")

    same = Q(phone=fields["phone"])
    if fields["email"]:
        same |= Q(email__iexact=fields["email"])
    already_member = UnionMember.objects.filter(same, association=chapter).exclude(status=MemberStatus.LEFT).exists()
    already_waiting = UnionApplication.objects.filter(same, association=chapter, status=ApplicationStatus.PENDING).exists()
    if already_member or already_waiting:
        return
    # Lock the chapter so the cap holds when many arrive at once.
    SchoolProprietorAssociation.objects.select_for_update().get(id=chapter.id)
    if UnionApplication.objects.filter(association=chapter, status=ApplicationStatus.PENDING).count() >= MAX_WAITING:
        raise Rejected("This chapter has many applications waiting already. Please try again in a few days.")
    UnionApplication.objects.create(
        association=chapter, full_name=fields["full_name"], phone=fields["phone"], email=fields["email"],
        school_name=fields["school_name"], note=fields["note"][:500],
    )


def waiting(association) -> list[UnionApplication]:
    return list(UnionApplication.objects.filter(association=association, status=ApplicationStatus.PENDING))


def _application(association, application_id) -> UnionApplication:
    try:
        application = UnionApplication.objects.select_for_update().get(id=application_id, association=association)
    except (UnionApplication.DoesNotExist, ValueError, TypeError, ValidationError):
        raise Rejected("That application is not for this chapter.")
    if application.status != ApplicationStatus.PENDING:
        raise Rejected("That application has already been decided.")
    return application


@transaction.atomic
def approve_application(*, user, association_id, application_id) -> UnionMember:
    association = _chapter(user, association_id)
    application = _application(association, application_id)
    # The register's own rules apply: someone already on it is refused, with their member number said.
    member = _add_to_register(association, {
        "full_name": application.full_name, "phone": application.phone, "email": application.email,
        "school_name": application.school_name, "note": application.note,
    })
    application.status = ApplicationStatus.APPROVED
    application.member = member
    application.decided_at, application.decided_by = timezone.now(), user
    application.save(update_fields=["status", "member", "decided_at", "decided_by"])
    return member


@transaction.atomic
def decline_application(*, user, association_id, application_id) -> str:
    association = _chapter(user, association_id)
    application = _application(association, application_id)
    application.status = ApplicationStatus.DECLINED
    application.decided_at, application.decided_by = timezone.now(), user
    application.save(update_fields=["status", "decided_at", "decided_by"])
    return application.full_name


# --- Bringing in a spreadsheet ---------------------------------------------

#: Column headings people actually use, with spaces and punctuation removed.
_COLUMNS = {
    "full_name": {"name", "fullname", "names", "membername", "membersname", "proprietor", "proprietorname",
                  "proprietorsname", "nameofproprietor", "nameofmember"},
    "phone": {"phone", "phonenumber", "phoneno", "mobile", "mobilenumber", "mobileno", "gsm", "gsmno", "gsmnumber",
              "telephone", "tel", "contact", "contactnumber", "whatsapp"},
    "email": {"email", "emailaddress", "mail"},
    "school_name": {"school", "schoolname", "nameofschool", "schools"},
    "position": {"position", "office", "post", "role", "title", "designation"},
    "joined_on": {"joined", "joinedon", "datejoined", "joiningdate", "dateofjoining", "membersince", "since"},
}
TEMPLATE_HEADINGS = ["Name", "Phone", "Email", "School", "Position", "Joined"]
_DATE_SHAPES = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d.%m.%Y", "%d %B %Y", "%d %b %Y")


def template_csv() -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(TEMPLATE_HEADINGS)
    writer.writerow(["Hajiya Amina Bello", "08031234567", "amina@example.com", "Bright Stars Academy", "Member", "2024-01-15"])
    return out.getvalue()


def _rows_of(upload) -> list[list]:
    name = (getattr(upload, "name", "") or "").lower()
    if upload.size > MAX_UPLOAD_BYTES:
        raise Rejected("That file is larger than 2 MB. Split it into smaller files.")
    data = upload.read()
    if name.endswith(".xlsx"):
        return _rows_of_xlsx(data)
    if name.endswith(".csv") or name.endswith(".txt"):
        return _rows_of_csv(data)
    if name.endswith(".xls"):
        raise Rejected("Old .xls files cannot be read. In Excel choose Save As and pick .xlsx or CSV.")
    raise Rejected("Upload an Excel file (.xlsx) or a CSV file.")


def _rows_of_csv(data: bytes) -> list[list]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    first_line = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first_line.count)
    try:
        return [row for _, row in zip(range(MAX_ROWS + 2), csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))]
    except csv.Error:
        raise Rejected("That CSV file could not be read. Save it again from Excel as CSV and retry.")


def _rows_of_xlsx(data: bytes) -> list[list]:
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        raise Rejected("That Excel file could not be opened. Save it again as .xlsx and retry.")
    try:
        sheet = book.worksheets[0] if book.worksheets else None
        if sheet is None:
            return []
        return [list(row) for _, row in zip(range(MAX_ROWS + 2), sheet.iter_rows(values_only=True))]
    finally:
        book.close()


def _text(cell) -> str:
    if cell is None:
        return ""
    if isinstance(cell, float) and cell.is_integer():
        cell = int(cell)
    return str(cell).strip()


def _phone(cell) -> str:
    """Excel turns 08031234567 into the number 8031234567. Put the 0 back."""
    text = _text(cell)
    if isinstance(cell, (int, float)) and not isinstance(cell, bool) and len(text) == 10 and text[0] in "789":
        return "0" + text
    return text


def _joined(cell) -> date | str:
    if isinstance(cell, datetime):
        return cell.date()
    if isinstance(cell, date):
        return cell
    text = _text(cell)
    if not text:
        return ""
    for shape in _DATE_SHAPES:
        try:
            return datetime.strptime(text, shape).date()
        except ValueError:
            continue
    raise Rejected(f'The joining date "{text}" is not a date. Use YYYY-MM-DD or DD/MM/YYYY.')


def _heading_map(first_row: list) -> dict[str, int]:
    found: dict[str, int] = {}
    for index, cell in enumerate(first_row):
        key = re.sub(r"[^a-z]", "", _text(cell).lower())
        for field, names in _COLUMNS.items():
            if key in names and field not in found:
                found[field] = index
    return found


def import_members(*, user, association_id, upload) -> dict:
    """Adds every row that can be added and says exactly which could not and
    why - one bad row never loses the rest of the file."""
    association = _chapter(user, association_id)
    if upload is None:
        raise Rejected("Choose the spreadsheet file first.")
    rows = _rows_of(upload)
    while rows and not any(_text(cell) for cell in rows[0]):
        rows.pop(0)
    if not rows:
        raise Rejected("That file is empty.")
    columns = _heading_map(rows[0])
    if "full_name" not in columns:
        raise Rejected('The first row must be the column headings, and one of them must be "Name". '
                       "Download the template to see the layout.")
    body = rows[1:]
    if len(body) > MAX_ROWS:
        raise Rejected(f"That file has more than {MAX_ROWS} rows. Split it into smaller files.")

    def value(row, field):
        index = columns.get(field)
        return row[index] if index is not None and index < len(row) else None

    added, skipped = 0, []
    for offset, row in enumerate(body):
        if not any(_text(cell) for cell in row):
            continue
        row_number = offset + 2  # as the spreadsheet numbers it, headings being row 1
        name = _text(value(row, "full_name"))
        try:
            with transaction.atomic():
                _add_to_register(association, {
                    "full_name": name,
                    "phone": _phone(value(row, "phone")),
                    "email": _text(value(row, "email")),
                    "school_name": _text(value(row, "school_name")),
                    "position": _text(value(row, "position")),
                    "joined_on": _joined(value(row, "joined_on")),
                })
            added += 1
        except Rejected as problem:
            skipped.append({"row": row_number, "name": name or "(no name)", "why": problem.message})
    return {
        "added": added,
        "skipped": skipped[:MAX_REPORTED],
        "skipped_count": len(skipped),
        "missing_columns": sorted(set(TEMPLATE_HEADINGS) - {
            {"full_name": "Name", "phone": "Phone", "email": "Email", "school_name": "School",
             "position": "Position", "joined_on": "Joined"}[field] for field in columns
        }),
    }
