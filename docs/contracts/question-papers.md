# Contract: question papers

**Status: built on the server (`apps/papers/`) and in the app (`lib/features/papers/`), 1 January 2027.** The plan is
in `docs/features/print.md` section 10.1.

A teacher sets a test, examination or assignment paper in SkulGen instead of uploading a finished file. It can have
maths, tables and pictures. A reviewer approves it. Then the school downloads the paper and its marking scheme as PDFs
and prints them itself. Ordering papers from SkulGen Print comes later (print.md 10.2).

Papers are **not synced records**. They stay on the server, sealed with the vault key, and reach a device only while
someone has one open. Every call below needs a connection. Add `?membership=<id>` to every call, as elsewhere.

## Who may

| Person | May |
| --- | --- |
| Teacher | Set papers for the class subjects they teach now, from their Question Papers screen (`teacher.question-papers`). Change their own paper only while it is a draft |
| Owner | From their Question Papers screen (`owner.question-papers`): review every paper sent for review, open the approved ones |
| Principal | Review Secondary papers |
| Section head (a `sectionHead` job assignment) | Review papers of their own stage |
| Anyone with the duty `papers.approve` | Review papers, within their stage if they have one |
| Anyone else, including other teachers and the administrator | Nothing (403, or "not found" for one paper) |

- Someone limited to one campus reviews only that campus's classes.
- Nobody reviews their own paper.
- A reviewer opens a paper only while it is waiting for review or approved, never while it is a draft.
- SkulGen's staff never see papers: they are not in the console or Django's admin.

## States

`draft` → `review` (the teacher sends it) → `approved`. From `review`, the teacher may take it back (`withdraw`), or a
reviewer sends it back with a reason (`return`). Either way it is a draft again. An approved paper is locked. To change
it, the teacher opens it again (`reopen`; a reviewer may too, with a reason). It is a draft again and needs approving
again. A draft can be `discard`ed; nobody sees it after that.

Every change raises `version`. `save`, `submit`, `approve` and `return` must send the version the person opened. An
older one is refused with `changed`, so nobody overwrites anyone, and an approval is always of what the reviewer saw.

## Endpoints

| Call | Body | Answer |
| --- | --- | --- |
| `GET schools/<id>/papers/choices/` | | `{classSubjects: [{id, class {id,name,section}, subject {id,name}, session {id,name}, terms [{id,name,status}], topics [{id,termId,title,sequence}]}], kinds [{value,label}], canSet, canReview}` |
| `GET schools/<id>/papers/?view=mine\|review\|approved` | | `{view, papers: [summary]}`, newest first. `mine` is the teacher's own; `review` waits for this reviewer; `approved` is what this reviewer may open |
| `POST schools/<id>/papers/` | `{requestId, classSubjectId, termId, kind?, title?, minutes?, instructions?, examDate?, largeType?, content?}` | 201 the paper (200 with the same paper if `requestId` was already used) |
| `GET schools/<id>/papers/<paper>/` | | the paper |
| `POST .../<paper>/save/` | `{version, content?, kind?, title?, minutes?, instructions?, examDate?, largeType?}` | the paper |
| `POST .../<paper>/submit/` | `{version}` | the paper, or 422 `not_ready` with `problems` |
| `POST .../<paper>/withdraw/` | | the paper |
| `POST .../<paper>/approve/` | `{version}` | the paper |
| `POST .../<paper>/return/` | `{version, reason}` | `{id, state, version}`: the reviewer no longer sees a draft |
| `POST .../<paper>/reopen/` | `{reason}` (optional for its teacher) | the paper, or `{id, state, version}` for a reviewer |
| `POST .../<paper>/discard/` | | `{id, discarded: true}` |
| `GET .../<paper>/pdf/?part=paper\|scheme` | | `application/pdf` |
| `GET .../<paper>/answer-sheet/?kind=blank\|named&section=<place>` | | `application/pdf`: the objective answer sheet (below) |
| `GET schools/<id>/papers/bank/?subjectId=&classId=&topicId=&type=&q=` | | `{questions: [{id, type, marks, subject, class, topic, mine, addedAt, question}]}`, at most 100 |
| `GET schools/<id>/papers/bank/<question>/pictures/<file>/` | | the picture's bytes |

**Summary:** `id, state, kind, kindLabel, title, shownTitle` (the title, or "First Term Examination"), `classSubjectId,
class {id,name,section}, subject {id,name}, term {id,name,session}, mine, author, totalMarks, questionCount, examDate,
version, returnReason` (while a draft), `submittedAt, reviewedAt, updatedAt`.

**The paper:** the summary and `minutes, instructions, largeType, content`, `marks {total, sections [..], questions
{id: marks}}`. It also has `problems`: while a draft, what still stops it going for review, in words to show. Then
`reviewedBy`, `may {edit, submit, withdraw, approve, return, reopen, discard, pdf}`, `topics` (the class subject's syllabus
topics) and `history [{action, at, by, reason, detail}]`.

Refusals are 422 `{code, message}`:
- `rejected`: not a paper, too long or too many
- `changed`
- `locked`: not in a state that allows it
- `not_ready`: with `problems`
- `not_your_subject`
- `vault_unavailable`: the server's secure storage is not set up

A PDF the server cannot make is 503 `pdf_unavailable`, or 503 `maths_unavailable` when the server cannot draw maths.

Notifications never name the subject or the class:
- `question_paper_review` tells reviewers
- `question_paper_approved` and `question_paper_returned` tell the teacher

Each carries `data.paperId`.

## The paper's content

```json
{"sections": [
  {"id": "sa", "title": "Section A: Objective", "instructions": "", "answer": {"mode": "all"},
   "questions": [ ... ]},
  {"id": "sb", "title": "Section B: Theory", "answer": {"mode": "any", "count": 3}, "questions": [ ... ]}
]}
```

- Every section, question and part has an `id` the app chooses: letters, numbers, `-` or `_`, at most 40 characters,
  unique in the paper.
- Limits:
  - 10 sections and 200 questions
  - 2 to 5 options
  - 10 parts, and parts of parts one level deep
  - a table of at most 15 rows by 8 columns, every row the same width
  - 4,000 characters of text, 500 per option or table cell
- Questions are numbered from 1 in each section; parts are (a), (b); their parts are (i), (ii). The server labels
  them; the app sends no labels. A section with no title prints as "Section A", "Section B", and so on.

Every question has `id, type, text, table?` (rows of cells; the first row is the heading),
`picture? {asset, size: small|medium|large}`, `topicId?` (one of the class subject's topics), `guide?` (for the
marking scheme only) and `marks`. By type:

| `type` | Fields | Marks |
| --- | --- | --- |
| `choice` | `options [..]`, `answer` (the right option's index) | `marks`, default 1 |
| `true_false` | `answer` true or false | `marks`, default 1 |
| `fill` | `text` with a blank (`___`) for each answer; `answer [..]`, one per blank | `marks`, default 1 |
| `matching` | `left [..]` (column A, 2 to 12), `right [..]` (column B, at least as many, up to 15), `answer [..]` (for each item of A, the index of its match in B) | `marks`, default 1 per item of A |
| `short` | `answer` (the model answer), `space` | `marks` |
| `theory` | `parts [..]`, or without parts `answer` and `space` | the sum of its parts, or `marks` |

A part has `id, text, table?, picture?, answer?, guide?, space?`, and either `marks` or its own `parts` (then its marks
are theirs added up). `space` is the room left to answer on the paper: `{"kind": "none"}`, `{"kind": "lines",
"lines": 1..40}` or `{"kind": "graph", "cm": 3..24}`.

Marks go in halves (2.5, not 2.25), from ½ to 100. The server adds them up. A section that says "answer any 3" is
worth the marks of its 3 highest-marked questions.

A draft may be unfinished: no answer chosen, empty words, maths that cannot be printed. It is saved, and `problems`
says what is left.

## Writing a question

Text fields (`text`, options, items, table cells, answers, guides, instructions) use a small markup. The app
(`lib/features/papers/`) and the server (`apps/papers/markup.py`) must read it the same way:

| Write | Prints |
| --- | --- |
| `\(\frac{3}{4}\)` | maths, in TeX |
| `**bold**` | **bold** |
| `*italic*` | *italic* |
| `__underlined__` | underlined |
| `___` (three or more underscores) | a blank to fill in, numbered in order |
| `\*`, `\_`, `\\` | the character itself |
| a new line | a new line |

- A marker opens only before a character that is not a space, and closes only after one, so "2 * 3" stays as it is.
- A marker with no partner on the same line prints as it is.
- A style never runs past the end of a line.
- `\(` without a closing `\)` is a problem.

Maths may use only these TeX commands. The app's maths buttons insert them, and both renderers draw every one:

- `frac dfrac tfrac sqrt binom`
- `text mathrm mathbf mathit`
- accents: `vec overline underline hat bar dot ddot overrightarrow tilde`
- brackets: `left right langle rangle lfloor rfloor lceil rceil vert Vert`
- operators and relations:
  - `times div pm mp cdot ast circ bullet`
  - `le leq ge geq ne neq approx equiv cong sim simeq propto parallel perp mid`
- sets:
  - `in notin ni subset subseteq supset supseteq`
  - `cup cap emptyset varnothing setminus forall exists neg`
- arrows: `to rightarrow leftarrow leftrightarrow Rightarrow Leftarrow Leftrightarrow longrightarrow
  rightleftharpoons uparrow downarrow mapsto`
- calculus: `sum prod int lim infty partial nabla`
- functions: `sin cos tan sec csc cot log ln exp min max`
- geometry: `angle triangle`
- dots: `ldots cdots vdots ddots dots`
- logic and primes: `therefore because prime`
- the Greek letters
- spacing: `quad qquad`
- layouts: `begin end`, only with `pmatrix bmatrix vmatrix matrix cases`

The symbols `\{ \} \% \, \; \: \! \| \\ \&` are allowed too. Braces must balance.

Maths is drawn in display style: a fraction is full size. Degrees are `^{\circ}`. Chemistry prints upright with
`\mathrm{H_2O}`.

## Pictures

- A picture is a private media file (`docs/MEDIA.md`) owned by its paper: `ownerType` `question_paper`, `ownerId` the
  paper's id, category `question_picture` (JPEG or PNG, at most 8 MB).
- Only the paper's teacher adds one, while it is a draft. Whoever may open the paper sees it.
- A paper whose pictures are still uploading, or missing, cannot go for review.
- It prints 45, 85 or 170 mm wide (small, medium, large).

## The question bank

- When a paper is approved, each of its questions is kept in the bank, sealed like the paper.
- Its teacher sees them at once. Other teachers of the same subject see them from the day after the exam date, or
  after the term ends if there is none. Opening the paper again takes them out until it is approved again.
- The same question is kept once per subject.
- To reuse one, the app copies its `question` into the new paper with a new `id`. For each picture, it fetches the
  bank picture and uploads it as the new paper's own, then puts the new file's id in `picture.asset`.
- A multiple-choice question can also go into a CBT test, and a CBT test's questions can start a paper's objective
  section. The app does both.

## The PDFs

Made while the person waits, never stored. Every one made is recorded in the paper's history (`pdf`, with `part` and
`draft`).

- **The paper:**
  - the school's header from its brand kit (name, logo, motto, address)
  - the title, session, subject, class, time allowed and total marks
  - lines for the candidate's name and admission number, and the instructions
  - each section with its marks and "Answer all..." or "Answer any N..."
  - the questions; objective options in 4, 2 or 1 columns by their length
  - answer lines and graph boxes
  - "Page 1 of 4" on every page, "Turn over" on all but the last, "End of paper"
  - type is 11pt, or 14pt with `largeType` (the default for Nursery classes)
- **The marking scheme:** the same header, marked "not for pupils" on every page, with every answer, model answers,
  marks and the teacher's guide.
- A paper that is not approved prints "DRAFT: NOT APPROVED" across every page.
- **The objective answer sheet** (`answer-sheet/`): only for an approved paper, and for one section made only of
  multiple-choice questions (the first such section, or `section=<place>` counting from 0), because questions are
  numbered afresh in each section. It is the school's objective sheet design (design-format.md) with exactly that
  section's number of questions, A to D (A to E when any question has five options), and the paper's title (with
  the section's name when the paper has more than one section), class, subject and term printed. `kind=named` gives a
  copy for every pupil on the class's roster, for whoever sees the class's report cards (the owner, the administrator,
  the principal for secondary classes); the teacher prints the blank one to photocopy (named is 422 for them).
  Recorded in the history as `pdf` with `part: "answer_sheet"`. 422 for a draft, a paper with no objective section or
  a section that is not one.
