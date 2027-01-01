"""Drawing one PDF page on top of many others, cheaply: the way a class set of objective sheets is made.

An objective sheet's hundred rows of answer boxes are the same on every pupil's copy, and drawing them takes most of
the time a sheet takes. So they are drawn once, and each pupil's page (their name and boxes, drawn quickly) uses that
one drawing: the PDF holds it once, as a form, and every page that shows it points at it. A class of sixty comes out
in a few seconds and stays small.
"""

import io

from .pdf import RendererUnavailable


def _pypdf():
    try:
        import pypdf
        from pypdf import generic
    except ImportError as error:  # pragma: no cover - the live server has it (requirements.txt)
        raise RendererUnavailable(f"pypdf is not installed: {error}") from error
    return pypdf, generic


def stamped(pages_pdf: bytes, template_pdf: bytes, template_for: list[int]) -> bytes:
    """Every page of `pages_pdf`, with page `template_for[i]` of `template_pdf` drawn over page i (-1: nothing).
    Both PDFs must have pages of the same size."""
    pypdf, generic = _pypdf()
    name = generic.NameObject
    writer = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(pages_pdf)))
    forms = []
    for page in pypdf.PdfReader(io.BytesIO(template_pdf)).pages:
        form = generic.DecodedStreamObject()
        form.set_data(page.get_contents().get_data() if page.get_contents() is not None else b"")
        form.update({
            name("/Type"): name("/XObject"),
            name("/Subtype"): name("/Form"),
            name("/BBox"): generic.ArrayObject([generic.FloatObject(float(v)) for v in page.mediabox]),
            name("/Resources"): page["/Resources"].clone(writer) if "/Resources" in page else generic.DictionaryObject(),
        })
        forms.append(writer._add_object(form.flate_encode()))

    begin = writer._add_object(_stream(generic, b"q\n"))
    for index, page in enumerate(writer.pages):
        chosen = template_for[index] if index < len(template_for) else -1
        if chosen < 0:
            continue
        key = f"/SkulGenStamp{chosen}"
        resources = page.setdefault(name("/Resources"), generic.DictionaryObject())
        resources = resources.get_object()
        xobjects = resources.get("/XObject")
        if xobjects is None:
            xobjects = generic.DictionaryObject()
            resources[name("/XObject")] = xobjects
        xobjects.get_object()[name(key)] = forms[chosen]
        contents = page.get("/Contents")
        if contents is None:
            existing = []
        elif isinstance(contents.get_object(), generic.ArrayObject):
            existing = list(contents.get_object())
        else:
            existing = [contents]
        # The page's own drawing is wrapped so whatever it leaves set does not move the stamp.
        end = writer._add_object(_stream(generic, f"\nQ\nq {key} Do Q\n".encode()))
        page[name("/Contents")] = generic.ArrayObject([begin, *existing, end])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _stream(generic, data: bytes):
    stream = generic.DecodedStreamObject()
    stream.set_data(data)
    return stream
