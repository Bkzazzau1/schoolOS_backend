"""Names and limits the designs feature shares with the app (docs/contracts/design-format.md)."""

from apps.schools.models import Role

#: The school's brand kit: one record a school, written by the owner, read by everyone in the school.
BRAND_KIT = "school_brand_kit"
BRAND_KIT_ID = "brand-kit"

#: A signature or a stamp named in the brand kit. Its picture is a private media file (owner type BRAND_MARK,
#: the mark's id as owner id, category BRAND_MARK_CATEGORY).
BRAND_MARK = "school_brand_mark"
BRAND_MARK_CATEGORY = "brand_mark"
MARK_KINDS = ("signature", "stamp")
MAX_MARKS = 6
MAX_MARK_USERS = 10

#: The high-quality print logo: a media file owned by the brand kit (owner type BRAND_KIT), category school_logo.
#: The small logo in the appearance record stays what screens show.
PRINT_LOGO_CATEGORY = "school_logo"

#: A school's draft designs, edited offline like any synced record. One a product for the whole school (entity id
#: the product, "report_card") and at most one a product for each section ("report_card:primary").
DESIGN = "school_design"
SECTION_SEPARATOR = ":"

#: What devices print from: the latest published version of each design, written only by the server.
PUBLISHED_DESIGN = "school_design_published"

#: Who edits drafts; who may also look at them (the principal previews); who publishes.
DESIGN_EDITORS = frozenset({Role.PROPRIETOR, Role.ADMINISTRATOR})
DESIGN_READERS = DESIGN_EDITORS | {Role.PRINCIPAL}
PUBLISHERS = frozenset({Role.PROPRIETOR})

#: People who may be named to use a signature or stamp: the school's own staff, never a parent or a pupil.
MARK_USER_ROLES = frozenset(
    {Role.PROPRIETOR, Role.PRINCIPAL, Role.ADMINISTRATOR, Role.ACCOUNTANT, Role.TEACHER, Role.STAFF}
)

#: Entity types this feature reads but does not own (another feature's records, read as data).
APPEARANCE = "school_appearance"
APPEARANCE_ID = "theme"
SECTION = "academic_section"

#: Print logos and the pictures of signatures and stamps must be one of these, so both renderers (WeasyPrint on the
#: server, the pdf package in the app) can place them.
PRINTABLE_IMAGE_TYPES = frozenset({"image/png", "image/jpeg"})
