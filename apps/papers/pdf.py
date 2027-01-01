"""The PDF of a paper or its marking scheme, made while the person waits (a few seconds at most) and never kept: each
one made is recorded (services.record_pdf), and a paper not yet approved prints "DRAFT: NOT APPROVED" across
every page.
"""

from apps.designs import shared
from apps.media.constants import Status
from apps.media.models import MediaAsset

from . import maths, sealing
from .constants import PICTURE_CATEGORY, PICTURE_OWNER, PICTURE_WIDTHS_MM, PaperState
from .paper_html import Pictures, build

RendererUnavailable = shared.RendererUnavailable
MathsUnavailable = maths.MathsUnavailable

PARTS = ("paper", "scheme")


def _pictures(paper, document) -> dict[str, str]:
    widest: dict[str, int] = {}

    def walk(item):
        if item.get("picture"):
            asset = item["picture"]["asset"]
            widest[asset] = max(widest.get(asset, 0), PICTURE_WIDTHS_MM[item["picture"]["size"]])
        for part in item.get("parts") or []:
            walk(part)

    for section in document["sections"]:
        for question in section["questions"]:
            walk(question)
    if not widest:
        return {}
    found = {}
    assets = MediaAsset.objects.filter(
        school=paper.school, owner_type=PICTURE_OWNER, owner_id=str(paper.id), category=PICTURE_CATEGORY,
        status__in=[Status.VERIFIED, Status.AVAILABLE], deleted_at__isnull=True, id__in=list(widest),
    )
    for asset in assets:
        uri = shared.data_uri(shared.read_picture(asset), max_side=shared.pixels_for(widest[str(asset.id)]))
        if uri:
            found[str(asset.id)] = uri
    return found


def type_size(paper) -> float:
    return 14.0 if paper.large_type else 11.0


def make(paper, *, part: str) -> bytes:
    """The PDF. Raises RendererUnavailable or MathsUnavailable when this server cannot make it."""
    document = sealing.open_paper(paper)
    look = Pictures(_pictures(paper, document), maths.draw, type_size(paper))
    header = shared.school_header(paper.school)
    draft = paper.state != PaperState.APPROVED
    scheme = part == "scheme"
    html = build(paper, document, header, look, scheme=scheme, draft=draft)
    if not scheme:
        # Laid out once to learn the last page, so "Turn over" comes off it; the words do not move.
        pages = len(shared.render(html).pages)
        html = build(paper, document, header, look, scheme=False, draft=draft, last_page=pages)
    return shared.html_to_pdf(html)
