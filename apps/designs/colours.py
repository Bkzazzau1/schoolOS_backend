"""The colours a design prints in, and whether writing on them can be read.

A design's colours are its own, or else the school's appearance colours. The ready-made schemes are only ids in the
appearance record (apps/structure/constants.py: THEMES); their colours live in the app. THEME_COLOURS mirrors
lib/core/appearance/school_theme.dart (`darkArgb`, `accentArgb`) so the server prints the same colours the school
sees on screen. A test keeps the ids in step with THEMES.
"""

THEME_COLOURS = {
    "skulgen": ("#2140AC", "#A8F0C8"),
    "forest": ("#153D34", "#C9F28D"),
    "ocean": ("#152B4D", "#A8D7FF"),
    "violet": ("#352047", "#E3BEFF"),
    "rose": ("#48202D", "#FFC5D6"),
    "amber": ("#44301A", "#FFDF9E"),
    "royal": ("#1F3FA8", "#D6E2FF"),
    "navy-gold": ("#0F2247", "#F2C94C"),
    "navy-red": ("#14264B", "#FFB4B4"),
    "crimson": ("#9B1C2E", "#FFD9DE"),
    "maroon": ("#5C1522", "#F8E9C8"),
    "emerald": ("#0B6B3A", "#D8F5B5"),
    "green-white": ("#1B7F3B", "#E8F7EC"),
    "teal": ("#0B5C63", "#A6EFE8"),
    "turquoise": ("#0E7C86", "#CFF7F2"),
    "sky": ("#1769AA", "#DCEEFF"),
    "indigo": ("#2E2A7A", "#C9C6FF"),
    "purple": ("#6A2C9C", "#F0DDFF"),
    "magenta": ("#9C1F6B", "#FFD1EA"),
    "sunset": ("#B4501A", "#FFE0C2"),
    "gold": ("#6B4E0B", "#FFE27A"),
    "coffee": ("#3E2A20", "#EAD5C2"),
    "olive": ("#4A5420", "#EFE9B8"),
    "slate": ("#37474F", "#D5E1E8"),
    "graphite": ("#212529", "#DDE1E6"),
}
DEFAULT_THEME = "skulgen"
CUSTOM_THEME = "custom"

#: The ink of ordinary writing on a printed page, and the paper.
INK = "#1A1A1A"
PAPER = "#FFFFFF"

#: The least contrast writing needs to be read on a printed page (the WCAG figure for ordinary text).
MIN_TEXT_CONTRAST = 4.5


def _argb_hex(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
        return None
    return f"#{value & 0xFFFFFF:06X}"


def school_colours(appearance: dict | None) -> tuple[str, str]:
    """(main, accent) of the school's appearance record: its own two colours or a ready-made scheme's."""
    appearance = appearance or {}
    if appearance.get("themeId") == CUSTOM_THEME:
        main, accent = _argb_hex(appearance.get("primaryArgb")), _argb_hex(appearance.get("accentArgb"))
        if main and accent:
            return main, accent
    return THEME_COLOURS.get(appearance.get("themeId"), THEME_COLOURS[DEFAULT_THEME])


def design_colours(settings: dict, appearance: dict | None) -> tuple[str, str]:
    """(main, accent) a design prints in: each its own, or else the school's."""
    main, accent = school_colours(appearance)
    return settings.get("mainColour") or main, settings.get("accentColour") or accent


def _luminance(hex_colour: str) -> float:
    def channel(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(one: str, other: str) -> float:
    """The WCAG contrast ratio of two colours, from 1 (the same) to 21 (black on white)."""
    lighter, darker = sorted((_luminance(one), _luminance(other)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)
