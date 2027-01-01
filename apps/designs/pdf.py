"""Turning a document's HTML into a PDF, with WeasyPrint.

WeasyPrint needs the Pango libraries of the machine it runs on. The live server has them; a developer's Windows
machine usually does not, so WeasyPrint is imported only when a PDF is made, and `available()` says whether it can
be. The fonts are SkulGen's own copy of Noto Sans (fonts/, SIL Open Font License), so every letter of Nigerian names
prints whatever fonts the server has.

A document may load nothing from the network or the disk: the only addresses allowed are data: (pictures already
inside the HTML) and the font files.
"""

import contextlib
import io
from pathlib import Path

FONTS_DIR = Path(__file__).resolve().parent / "fonts"


class RendererUnavailable(Exception):
    """This server cannot make PDFs (WeasyPrint or its libraries are missing)."""


_loaded: dict = {}


def _weasyprint():
    """WeasyPrint, imported once; the answer (even "not here") is remembered so its warning prints only once."""
    if "module" not in _loaded:
        try:
            # WeasyPrint prints a long notice when the Pango libraries are missing; the reason is kept instead.
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                import weasyprint
            _loaded["module"] = weasyprint
        except (ImportError, OSError) as error:  # OSError: the Pango libraries are not installed
            _loaded["module"] = None
            _loaded["error"] = str(error)
    if _loaded["module"] is None:
        raise RendererUnavailable(_loaded["error"])
    return _loaded["module"]


def available() -> bool:
    try:
        _weasyprint()
    except RendererUnavailable:
        return False
    return True


#: The four faces of Noto Sans SkulGen prints with (italic is used by question papers, apps/papers).
_FACES = (
    (400, "normal", "NotoSans-Regular.ttf"),
    (700, "normal", "NotoSans-Bold.ttf"),
    (400, "italic", "NotoSans-Italic.ttf"),
    (700, "italic", "NotoSans-BoldItalic.ttf"),
)


def font_faces() -> str:
    """The @font-face rules every document's stylesheet starts with."""
    rules = []
    for weight, style, name in _FACES:
        rules.append(
            '@font-face { font-family: "SkulGen Noto Sans"; font-weight: %d; font-style: %s; src: url("%s"); }'
            % (weight, style, (FONTS_DIR / name).as_uri())
        )
    return "\n".join(rules)


def _fetcher_class(weasyprint):
    allowed_files = {(FONTS_DIR / name).as_uri() for _weight, _style, name in _FACES}

    class OnlyOurOwn(weasyprint.urls.URLFetcher):
        def fetch(self, url, headers=None):
            if url.startswith("data:") or url in allowed_files:
                return super().fetch(url, headers)
            raise ValueError("A SkulGen document loads nothing from outside itself.")

    return OnlyOurOwn


def _prepared(html: str):
    weasyprint = _weasyprint()
    from weasyprint.text.fonts import FontConfiguration

    fonts = FontConfiguration()
    fetcher = _fetcher_class(weasyprint)(timeout=5, allowed_protocols=("data", "file"))
    stylesheet = weasyprint.CSS(string=font_faces(), font_config=fonts, url_fetcher=fetcher)
    return weasyprint.HTML(string=html, url_fetcher=fetcher), {"stylesheets": [stylesheet], "font_config": fonts}


def html_to_pdf(html: str) -> bytes:
    """The PDF for this HTML. Raises RendererUnavailable if this server cannot make one."""
    document, options = _prepared(html)
    return document.write_pdf(**options)


def htmls_to_pdf(htmls: list[str]) -> bytes:
    """One PDF of several documents, each laid out with its own page size and styles (ID cards of two designs)."""
    if len(htmls) == 1:
        return html_to_pdf(htmls[0])
    documents = [render(html) for html in htmls]
    return documents[0].copy([page for document in documents for page in document.pages]).write_pdf()


def render(html: str):
    """The laid-out document (WeasyPrint's own), for tests that look at where each piece of text landed."""
    document, options = _prepared(html)
    return document.render(**options)
