# Contract: school designs and the design format

**Status: built on the server (SkulGen Print, phase 1 step 2). The app's screens are step 4.**

A school makes its printed documents look like its own by choosing a ready-made template and changing the settings
this format allows. The same JSON document is read by the server (which makes the official PDF, with WeasyPrint) and
by the app (which prints offline with the `pdf` package). Both must draw the same thing from it, so both refuse a
setting they do not know instead of skipping it.

Code: `apps/designs/`. Examples both repositories test against: `apps/designs/examples/` (copy them into the app's
tests when its renderer reads designs).

## 1. Synced records

| Entity type | Entity id | Written by | Read by |
| --- | --- | --- | --- |
| `school_brand_kit` | `brand-kit` (one a school) | the proprietor | everyone in the school |
| `school_design` | `report_card` (whole school) or `report_card:<section id>` | the proprietor or the administrator | the proprietor, the administrator, the principal |
| `school_design_published` | the same as its draft | the server only, when the owner publishes | everyone in the school |

Someone the owner limited to one campus only receives, and only changes, the designs of that campus's sections. They
receive the whole school's design but cannot change it. A section design follows its section's `campusId`.

None of these records can be deleted.

### Brand kit

```json
{
  "motto": "Knowledge is light",
  "address": "4 Ahmadu Bello Way\nKaduna",
  "phone": "+234 803 000 0000",
  "email": "office@school.ng",
  "website": "school.ng",
  "marks": [
    {"id": "principal", "kind": "signature", "label": "Principal", "name": "Mrs. Hauwa Sule",
     "allowedMembershipIds": ["<membership id>"]}
  ]
}
```

- Every field may be empty. `motto` at most 120 characters, `address` 200 in at most 3 lines, `phone` 60 (numbers,
  spaces and `+ - ( ) / , .`), `email` an email address, `website` a web address.
- `marks`: at most 6 signatures and stamps. `id` is small letters, numbers and dashes (at most 40), unique in the kit.
  `kind` is `signature` or `stamp`. `label` (required, at most 40) is what it is; `name` (at most 80) whose it is.
- `allowedMembershipIds`: at most 10 people who work at the school (not parents, pupils or alumni). The owner may
  always use every mark. Only the owner receives these ids: everyone else receives `"mayUse": true|false` for
  themselves instead.
- The server stamps `updatedByMembershipId` and `updatedAt`.

The theme, colours and small logo stay in `school_appearance` (unchanged). Pictures never travel in the record:

| Picture | Media owner type | Owner id | Category | Who adds it | Who sees it |
| --- | --- | --- | --- | --- | --- |
| Print logo (high quality, for paper) | `school_brand_kit` | `brand-kit` | `school_logo` (2 MB) | the proprietor | everyone in the school |
| Signature or stamp | `school_brand_mark` | the mark's id | `brand_mark` (2 MB) | the owner, or someone named on the mark | the same people |

The newest file that is ready (`available`) is the one used; older ones stay as history. Print pictures must be PNG
or JPEG. The media service records everyone who opens a file. Someone not named on a signature cannot download it, so
when they print offline the signature line is left blank; the server's official copy always carries it.

### Draft design

```json
{"name": "Primary report card", "design": { ...a design document... }}
```

`product` and `section` are taken from the id (sending different ones is refused); `section` must be a real
`academic_section`. `name` is optional (at most 60). The server stores the design completed: every setting filled in.

### Published design

```json
{
  "designId": "report_card:primary", "product": "report_card", "section": "primary",
  "version": 3, "design": { ...the design document, complete... }, "checksum": "<sha256>",
  "publishedByMembershipId": "<id>", "publishedAt": "<ISO time>"
}
```

A card is printed with its section's published design if there is one, otherwise the whole school's, otherwise the
template `classic` with its starting settings.

## 2. The design document, format 1

```json
{"format": 1, "product": "report_card", "template": "classic", "settings": {}}
```

- `format` is the number 1. A reader that meets a format it does not know refuses the design.
- `product` is `report_card` (more products come later, each with its own settings).
- `template` is `classic` (the main colour across the top, the logo beside the school's name) or `clean` (a white
  page, the school's colour in the headings and lines).
- A setting left out takes its template's starting value. An unknown setting, anywhere, is refused.

### Report card settings

| Setting | Value | Starting value |
| --- | --- | --- |
| `mainColour` | `"#RRGGBB"`, or `null` for the school's main colour | `null` |
| `accentColour` | `"#RRGGBB"`, or `null` for the school's accent colour | `null` |
| `title` | text, 1 to 40 characters | `"Report Card"` |
| `header` | `{"logo", "motto", "address", "contacts"}`, each true or false | logo on, the rest off |
| `watermark` | `"none"`, `"logo"` or `"schoolName"` | `"none"` |
| `show` | `{"admissionNumber", "position", "attendance", "photo", "gradingKey"}`, each true or false | all on |
| `labels` | `subject`, `ca`, `exam`, `total`, `grade`, `position`, `attendance`, `average` (1 to 30 characters each), `teacherComment`, `headComment` (1 to 40) | `Subject`, `CA`, `Exam`, `Total`, `Grade`, `Position`, `Attendance`, `Average`, `Class teacher's comment`, `Head's comment` |
| `subjectOrder` | `"asCompiled"` or `"alphabetical"` | `"asCompiled"` |
| `subjectsFirst` | up to 30 subject names (1 to 60 characters, each once), printed first in this order; the rest follow `subjectOrder` | `[]` |
| `signatures` | up to 3 `{"markId", "caption"}`: a mark in the brand kit and the words under it (1 to 40) | `[]` |
| `footer` | text, at most 160 characters in at most 2 lines | `""` |

Colours are stored in capitals (`#0B5D3B`). Text is tidied: spaces at the ends removed and runs of spaces made one.
A control character is refused. The school's colours are its appearance record's own two, or its ready-made scheme's
(`apps/designs/colours.py` mirrors `lib/core/appearance/school_theme.dart`).

**Not settings, so no design can change them:** scores, CA and exam parts, totals, grades, averages, positions,
student identity, comments, the QR code, margins and the smallest text size. A design can hide an optional part
(`show`) but never type over a result. CA and exam columns print only when the card has the parts.

## 3. Endpoints

All under `/api/v1/schools/<school id>/designs/`, with `?membership=<id>` when the person holds more than one role.

| Call | Who | What |
| --- | --- | --- |
| `GET templates/` | proprietor, administrator, principal | `{"format": 1, "products", "templates": [{"key", "product", "title", "description", "headerLogoMm", "defaults"}], "limits": {...}}` |
| `GET <design id>/check/` | the same | `{"ready": bool, "problems": [{"code", "message"}]}` for the draft as it is now |
| `POST <design id>/publish/` | proprietor | 201 `{"version": {...with design}, "created": true}`; 200 with `"created": false` when the draft is the same as the newest version; 422 `design_not_ready` with `problems` |
| `GET <design id>/versions/` | proprietor, administrator, principal | every version, newest first, without the design |
| `GET <design id>/versions/<n>/` | the same | one version with its design |

A design that does not exist, or that is on another campus for someone limited to one, is 404.

### Problems that stop publishing

| Code | When |
| --- | --- |
| `section_missing` | the design's section has been removed |
| `main_colour_too_light` | white writing on the main colour (or the main colour on white) is below a 4.5 contrast ratio |
| `accent_colour_too_dark` | dark writing on the accent colour is below 4.5 |
| `logo_missing` | the logo or a logo watermark is on and the school has no logo |
| `logo_too_small` | the logo is below 200 dpi where it prints (its longer side over `headerLogoMm`), or below 100 dpi as a watermark (110 mm); the small screen logo is used when there is no print logo |
| `logo_wrong_type` | the print logo is not a PNG or JPEG |
| `motto_missing`, `address_missing`, `contacts_missing` | shown in the header but empty in the brand kit |
| `signature_missing` | a signature names a mark no longer in the brand kit |
| `signature_no_picture`, `signature_wrong_type` | the mark has no ready picture, or it is not a PNG or JPEG |

Publishing keeps every version. A version is never changed; a print order (step 6) keeps the version it was approved
with.
