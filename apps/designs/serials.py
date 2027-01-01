"""Answer booklet numbers (print.md 5): unique within a school, given out only by the server, in runs.

A booklet's number is six digits or more ("000123"), counted for the whole school, so it says nothing about the
pupil. A blank booklet for the school to photocopy has none: its box is left empty, because copies of one number
would not be unique.
"""

from django.db import IntegrityError, transaction

from .models import SerialBatch, SerialCounter

#: The most numbers one run may take (a big school's whole year of booklets fits many times over).
MAX_RUN = 20000


def text(number: int) -> str:
    return f"{number:06d}"


def allocate(school, product: str, count: int, *, purpose: str, membership=None, reference: str = "",
             class_id: str = "", term_id: str = "") -> list[str]:
    """`count` new numbers, one after another, recorded as one run. Safe when two requests ask at the same moment."""
    if count <= 0:
        return []
    if count > MAX_RUN:
        raise ValueError("Too many booklet numbers at once.")
    for attempt in range(2):
        try:
            with transaction.atomic():
                counter = SerialCounter.objects.select_for_update().filter(school=school).first()
                if counter is None:
                    counter = SerialCounter.objects.create(school=school, last=0)
                    counter = SerialCounter.objects.select_for_update().get(school=school)
                first = counter.last + 1
                counter.last += count
                counter.save(update_fields=["last"])
                SerialBatch.objects.create(
                    school=school, product=product, first=first, last=counter.last, count=count, purpose=purpose,
                    reference=reference[:80], class_id=str(class_id or "")[:64], term_id=str(term_id or "")[:64],
                    created_by=membership,
                )
            return [text(n) for n in range(first, first + count)]
        except IntegrityError:  # another request made the school's counter at the same moment: use theirs
            if attempt:
                raise
    return []  # pragma: no cover
