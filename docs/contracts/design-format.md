# Contract: school designs and the design format

**Status: built (SkulGen Print, phase 1 steps 2 to 4: designs, then the server's report card PDF and its QR check, then the app's screens and its own renderer; see section 5).**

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
- `product` is `report_card`, an exam sheet: `answer_booklet`, `answer_sheet`, `objective_sheet` or `graph_sheet`
  (see "Exam sheet settings"), or `id_card` (see "Student ID card settings"). Each product has its own settings.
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

### Exam sheet settings

What pupils write their answers on (print.md section 5). Both templates, `classic` and `clean`, exist for each sheet.
A design id is the product (`answer_booklet`) or the product and a section (`answer_booklet:secondary`), as for
report cards. Every sheet has these:

| Setting | Value | Starting value |
| --- | --- | --- |
| `mainColour`, `accentColour` | as for the report card | `null` |
| `title` | text, 1 to 40 characters | `"Answer Booklet"`, `"Answer Sheet"`, `"Objective Answer Sheet"`, `"Graph Sheet"` |
| `header` | `{"logo", "motto", "address", "contacts"}` | logo on, the rest off |
| `watermark` | `"none"`, `"logo"` or `"schoolName"` | `"none"` |
| `candidate` | `{"name", "admissionNumber", "class", "subject", "date", "term"}`, each true or false; name or admission number must stay on | all on |
| `instructions` | text, at most 600 characters in at most 8 lines | a sentence or three for each sheet (none for graph sheets) |
| `footer` | text, at most 160 characters in at most 2 lines | `""` |

And each sheet its own:

| Sheet | Setting | Value | Starting value |
| --- | --- | --- | --- |
| `answer_booklet` | `pages` | 4, 8, 12 or 16 | 8 |
| | `marksTable` | 0 to 20 question boxes for the examiner (0: no table) | 10 |
| | `signatureLines` | `{"invigilator", "examiner"}` | both on |
| | `ruling` | `"narrow"` (7 mm), `"normal"` (8 mm), `"wide"` (10 mm) | `"normal"` |
| | `margin` | true or false: a margin line for the examiner | true |
| `answer_sheet` | `marksTable` | 0 to 10 | 0 |
| | `signatureLines`, `ruling`, `margin` | as the booklet | both off, `"normal"`, true |
| `objective_sheet` | `questions` | 5 to 200 | 50 |
| | `options` | `"ABCD"` or `"ABCDE"` | `"ABCD"` |
| | `scoreBox` | true or false | true |
| `graph_sheet` | `grid` | `"1mm"`, `"2mm"` or `"5mm"` small squares (10 mm squares always drawn) | `"2mm"` |

**Not settings:** page size and margins, the booklet number, and on objective sheets the corner marks, the place of
every answer row and the size of the boxes: question n is always in the same spot (25 rows a column, 4 columns a
page, the answer area 90 mm from the top), so sheets printed now could be read by a phone's camera later. Only the
server draws sheets (WeasyPrint); the app shows the server's preview and downloads.

### Student ID card settings

A pupil's identity card (print.md section 5), the bank-card size 85.6 x 53.98 mm (ISO/IEC 7810 ID-1). Both templates,
`classic` (the main colour across the top) and `clean` (a white card, a thin band along the foot), exist. A design id
is `id_card` or `id_card:<section id>`.

| Setting | Value | Starting value |
| --- | --- | --- |
| `mainColour`, `accentColour` | as for the report card | `null` |
| `title` | text, 1 to 30 characters, above the pupil's name | `"Student ID Card"` |
| `orientation` | `"landscape"` (across) or `"portrait"` (upright) | `"landscape"` |
| `header` | `{"logo", "motto"}`, each true or false | logo on, motto off |
| `watermark` | `"none"` or `"logo"` (faint, 32 mm) | `"none"` |
| `photo` | true or false: the passport photograph (a box to paste one into when the pupil has none) | true |
| `photoPosition` | `"left"` or `"right"`, across cards; an upright card has it in the middle | `"left"` |
| `fields` | `{"class", "admissionNumber", "studentCode"}`, each true or false | class and admission number on |
| `expiresOn` | a date, `"2027-07-31"`, or `null` until one is chosen | `null` |
| `back` | `{"show", "address", "contacts"}`: a back side, with the school's address and contacts from the brand kit for whoever finds a lost card | all on |
| `backText` | text on the back, at most 240 characters in at most 4 lines | "This card belongs to the school. If you find it, please return it to the school or call the number below." |
| `signatures` | at most 1 `{"markId", "caption"}` | `[]` |

**Not settings:** the pupil's full name, the expiry date (always printed, "Valid until 31 July 2027"), the QR code (on
the back, or on the front of a card without a back), the size, and the rule that nothing about a pupil's health,
family, fees or date of birth, and never a home address, is on a card. Publishing needs `expiresOn` still to come and
at most 10 years ahead (`expiry_missing`, `expiry_wrong`); cards are not issued once it has passed.

**Issued cards.** Only the server draws cards with a QR code (`apps/designs/id_cards.py`). Each card is an issued
document of kind `id_card` with its own random token: the same pupil with the same details, photograph, design and
look keeps the same card when printed again; anything changed gives a new card and the pupil's older cards become
`replaced`; replacing a lost card cancels the older ones. A plastic card ordered from SkulGen Print is `pending` until
the order is delivered. The check page (`/verify/<token>/`) shows, as the school's owner chose, the school, the pupil's
full name, the expiry date and whether the card is valid, expired, replaced, cancelled or not valid yet; never the
photograph, the class or any number. The app keeps its own card layout (no QR code) for printing offline.

## 3. Endpoints

All under `/api/v1/schools/<school id>/designs/`, with `?membership=<id>` when the person holds more than one role.

| Call | Who | What |
| --- | --- | --- |
| `GET templates/` | proprietor, administrator, principal | `{"format": 1, "products", "templates": [{"key", "product", "title", "description", "headerLogoMm", "defaults"}], "limits": {...}}` |
| `GET <design id>/check/` | the same | `{"ready": bool, "problems": [{"code", "message"}]}` for the draft as it is now |
| `POST <design id>/publish/` | proprietor | 201 `{"version": {...with design}, "created": true}`; 200 with `"created": false` when the draft is the same as the newest version; 422 `design_not_ready` with `problems` |
| `GET <design id>/versions/` | proprietor, administrator, principal | every version, newest first, without the design |
| `GET <design id>/versions/<n>/` | the same | one version with its design |
| `GET sheets/<product>/pdf/?kind=blank` | proprietor, administrator, principal | one blank sheet to photocopy, in the school's design (`&section=<section id>` for a section's own design; optional `&subject=`). A blank booklet's number box is empty |
| `GET sheets/<product>/pdf/?kind=named&termId=&classId=` | the same, for classes whose report cards they see (the principal: secondary classes) | a copy for every pupil on the class's roster that term, in class-list order, with name, admission number, class and term printed; optional `&subject=` and `&copies=1..3` (each pupil's copies together). A pupil who has left gets none. Named booklets carry new booklet numbers (`X-Booklet-Numbers: 000101-000145`). At most 1200 pages; 422 with what to do when bigger |
| `GET sheets/answer_sheet/pdf/?kind=extra` | the same | a blank extra sheet with boxes for name, admission number and booklet number |
| `POST id-cards/check/` `{"registrationIds": [...]}` or `{"studentIds": [...]}` | proprietor, administrator | what printing these pupils' cards would do now: `{"cards", "same", "changed", "new", "withoutPhoto", "expiresOn": [dates]}`; 422 with what to do |
| `POST id-cards/pdf/` the same, with `"layout": "sheet"` or `"single"` and `"replace": true` for lost cards | the same; the paid-plan feature `student_id_cards` once SkulGen's locks are on | the pupils' cards, each with its own QR code, in the design of each pupil's section. `sheet`: A4 pages of 10 across cards (9 upright) to cut out, each page of fronts followed by its backs as mirror images for printing both sides (flip on the long edge). `single`: one side a page with 3 mm bleed, for card printers. At most 100 cards a call. Headers `X-Cards`, `X-Cards-Issued`, `X-Cards-Replaced`, `X-Cards-Without-Photo`. 422 for a pupil not at the school on the server, not on the person's campus, or a design without a good expiry date |

A design that does not exist, or that is on another campus for someone limited to one, is 404.

`templates/` also gives `limits.sheets`: `bookletPages`, `rulings`, `options`, `grids`, `minQuestions`,
`maxQuestions`, `maxMarksRows`, and `limits.idCards`: `orientations`, `photoPositions`, `watermarks`, `maxSignatures`,
`maxYears`, `watermarkLogoMm`, `maxCards`, `layouts`. An ID card design is previewed with a sample pupil, front and
back side by side. `POST preview/` draws a sheet design too, with a sample pupil (a long Hausa and Yoruba
name) and booklet number 000123.

**Booklet numbers.** Six digits or more (`000123`), counted for the whole school by the server only, so no two
booklets of a school share one and a number never holds anything about the pupil. Each run given out is kept
(`SerialBatch`: first, last, what for, class, term, who). Downloading a class set again gives new numbers.

**Access & Activities.** The owner's and the administrator's SkulGen Print screens are the access activities
`owner.printing` and `administrator.printing` (`apps/designs/access.py`). When the owner takes the administrator's away
(for that person, or for every administrator), the server refuses them every call above, the preview, and any change
to a draft (422), and stops sending them drafts; the app's menu item is only a convenience. The principal only looks at
designs, has no Print screen, and is checked by role alone. The brand kit is read by the whole school whatever the
activities, because every printed document needs it, and a report card's own PDF follows the card's visibility.

### Problems that stop publishing

| Code | When |
| --- | --- |
| `section_missing` | the design's section has been removed |
| `main_colour_too_light` | white writing on the main colour (or the main colour on white) is below a 4.5 contrast ratio |
| `accent_colour_too_dark` | dark writing on the accent colour is below 4.5 |
| `logo_missing` | the logo or a logo watermark is on and the school has no logo |
| `logo_too_small` | the logo is below 200 dpi where it prints (its longer side over `headerLogoMm`), or below 100 dpi as a watermark (110 mm); the small screen logo is used when there is no print logo |
| `logo_wrong_type` | the print logo is not a PNG or JPEG |
| `motto_missing`, `address_missing`, `contacts_missing` | shown in the header (an ID card's address and contacts: on its back) but empty in the brand kit |
| `expiry_missing`, `expiry_wrong` | an ID card design without an expiry date, or one passed or more than 10 years ahead |
| `signature_missing` | a signature names a mark no longer in the brand kit |
| `signature_no_picture`, `signature_wrong_type` | the mark has no ready picture, or it is not a PNG or JPEG |

Publishing keeps every version. A version is never changed; a print order (step 6) keeps the version it was approved
with.

## 4. Printed report cards (step 3)

The server draws a report card with WeasyPrint (`apps/designs/pdf.py`) from HTML (`html/report_card.html`,
`report_card_html.py`), in SkulGen's own copy of Noto Sans (`apps/designs/fonts/`, SIL Open Font License), so every
Hausa and Yoruba letter prints whatever fonts the server has. A document loads nothing from the network or the disk:
pictures are inside the HTML as `data:` addresses, and the only files it may open are the two font files.

| Call | Who | What |
| --- | --- | --- |
| `GET report-cards/<card id>/pdf/` | whoever may see that card (the report cards feature decides; parents and pupils only once it is released) | the PDF. A released card is **issued**; a card not released yet is drawn as it is now with its "NOT YET RELEASED" notice, and nothing is kept. Works whatever the school's subscription. 404 when there is no such card for this person |
| `POST preview/` `{"design": {...}}` | proprietor, administrator, principal | the design drawn with a sample pupil (a long name with Hausa and Yoruba letters, twenty subjects, long comments) and the school's own look, marked SAMPLE; 422 when the design is refused |

Both are under `/api/v1/schools/<school id>/designs/` and answer 503 `pdf_unavailable` when the server cannot make PDFs.

**Which design.** A card prints with its section's published design (a card's section is a stage name, matched to a
section by id, name or stage, ignoring case), else the school's own published design, else the `classic` template as
it comes. When the stage matches sections with different designs, the school's own design is used rather than a guess.

**What it shows.** Only what the card holds (`apps/report_cards/print_source.py` reads it for this feature through
`apps/designs/sources.py`; features do not import each other): CA, exam, total and grade for each subject, or the total
alone for cards compiled before the parts were kept; average, position, attendance, the two comments, the grading key
and the passport photograph when the reader may see it. Nothing is recomputed and nothing comes from the app.

**Issued copies (`IssuedDocument`).** The first time a released card's PDF is asked for, the server keeps the copy: the
card's data as printed (without the photograph), its version, the design and design version, the school's look, a
random check token (`secrets.token_urlsafe(24)`, 192 bits), the pupil's initials, the session and term, and the PDF
(a private media file, `issued_document`) with its checksum. The same card version with the same design and look gives
back that same file every time. A new card version gives a new copy, and the older copies become `replaced`; a new
design or look gives a new copy too, while the older one stays valid (its results are the same). Reopening a released
card for correction (`features/print.md` 4.3) makes every copy of it `replaced` at once, before any corrected copy
exists. The QR check then says "no longer current: the school is correcting the card or has issued a newer copy". Every signature or
stamp printed is recorded on that mark's own file.

**QR check.** Each issued copy carries a QR code for `https://api.skulgen.com/verify/<token>/`
(`DOCUMENT_CHECK_URL`). The page is public and says only: genuine, replaced or cancelled; the school; the session and
term; the pupil's initials; the date it was issued. Never a score, a full name, a photograph, a contact or an id. Every
unknown or malformed token gets the same "not one SkulGen issued" page (404); each internet address may check
`DOCUMENT_CHECKS_PER_HOUR` (120) codes an hour (429 after that); the page is `noindex` and never cached.

**Tests.** `apps/designs/tests/test_documents.py` runs anywhere (it replaces the PDF maker). `test_pdf.py` makes real
PDFs and needs WeasyPrint's Pango libraries: it is skipped on Windows and runs on Linux (on a Windows machine, in WSL).
It checks that the long sample prints whole on as many pages as it needs, that no text runs past the margins, that every
letter is drawn in SkulGen's font and no other font is embedded, and that a document loads nothing from outside.

## 5. The app (step 4)

The app's code is `lib/features/print/` (schoolOS-app).

**Screens.** "SkulGen Print" in the owner's and the administrator's menus (`owner.printing`, `administrator.printing`).
It has two tabs:

- **Report card design**: the whole school, then each section that wants its own. The editor covers the template,
  colours, title, header, watermark, what shows, the words on the card, the subject order, up to three signatures from
  the brand kit, and the footer. Beside it (or in a second tab on a phone) is a live preview: the sample pupil drawn on
  the device a moment after each change. Changes are saved as a draft, offline too. Checking and publishing need the
  school server, and the app first makes sure the draft has reached it. Only the owner publishes. "Preview as PDF"
  opens the server's own preview when there is a server, and the device's drawing otherwise. Staff who look after one
  campus may look at the school's design but change only a section's.
- **Brand kit**: only the owner changes it; everyone else only looks. It holds the print logo (PNG or JPEG, up to 2 MB)
  and each signature or stamp, whose picture its named people may add too. Pictures go through the ordinary media
  upload queue.

**Printing a report card.** When the device is online and the card is synced, the print button downloads the official
PDF (`GET report-cards/<card id>/pdf/`, the issued copy with its QR check). Otherwise the device draws the card with
the same design the server would pick (the same rule as above), the school's look and the brand kit. It does that in
`report_card_design_pdf.dart`, which follows `html/report_card.html`: margins, band or rule, watermark, banner, pupil
facts and photograph, results, summary, comments, grading key, signatures and footer. It uses the same Noto Sans.
There is no QR code on a device copy, because only the server issues documents.

**What the card carries for it.** The synced report card (`academic_report_card`) also has `"session"` (the school
year's name) and `"gradingKey"` (`[{"grade": "A", "from": 70}, ...]`, best grade first, ending at 0), so a card drawn
on the device shows what the server's does. Copies written before these fields existed get them with
`manage.py refresh_report_card_sync`. It is safe to run again, and it leaves removed cards alone. A card without them
still prints, without the session and with the standard key.

**Parity tests.** The app keeps copies of `apps/designs/examples/` in `test/fixtures/designs/`. It also keeps the
server's `normalize` answers for a set of designs (`normalize_cases.json`) and checks that its own `normalizeDesign`
gives the same result or refuses the same designs.
