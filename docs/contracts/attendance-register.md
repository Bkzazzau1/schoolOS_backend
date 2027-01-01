# Contract: the attendance register

**Status: built on the server (`apps/class_register/`) and in the app.** Decided with the school owner on
2027-01-01.

A school has one pupil attendance: the class register. The class teacher calls it up to three times a day.
Parents, report cards, the Principal and the Head Teachers all read this one register. Teachers no longer
take attendance in every lesson. The old per-lesson register (`teacher_lesson_attendance_register`) has gone
from the app. Its past records are kept, and a report card falls back to them only for a term with no
register marks.

## How many registers a day

| Times | Registers |
|---|---|
| 1 | morning |
| 2 | morning, afternoon (the default) |
| 3 | morning, afternoon, evening (extra lessons) |

The head of each stage decides how many:
- the Principal for Secondary;
- a section head (a `sectionHead` job assignment) for their own stage, such as the Head Teacher of Nursery or Primary;
- the owner for any stage.

The administrator can see the setting but cannot change it.

- `GET attendance/times/` → `{"stages": [{"stage": "primary", "name": "Primary", "times": 2, "sessions":
  ["morning", "afternoon"], "setBy": "", "setAt": null, "mayChange": true}]}`, listing the stages this person
  sees.
- `POST attendance/times/` with `{"stage": "Primary", "times": 3}` answers the same. It is refused with 422
  `rejected` when times is not 1, 2 or 3, or the school has no class in that stage. Anyone who is not that
  stage's head gets 403.
- Each change is also published to every member of staff as the server-made sync record `register_times`,
  id = the stage in lower case, payload `{id, stage, times, sessions, setBy, setAt}`. The teacher's phone
  reads it to offer the right registers. With no record, a stage calls 2.

## Calling a register (sync)

The entity is `class_day_register`:
- id `<classId>|<YYYY-MM-DD>` for the morning register;
- id `<classId>|<YYYY-MM-DD>|afternoon` or `...|evening` for the others. Spelling out `|morning` is refused,
  so each register has exactly one id.

The payload is `{id, entries: [{studentId, status}]}`, where status is `present`, `late`, `absent` or
`excused`.

Rules:
- Only the class's own class teacher can call it.
- It can be backdated up to 14 days; future days are refused.
- A register the stage does not call is refused, for example: "Primary calls 2 registers a day, so there is
  no evening register. The head of Primary decides how many."
- The morning and afternoon registers name every pupil (the app requires it). The evening register names
  only the pupils at extra lessons. A pupil left out gets no evening mark; if they were named before, their
  mark is removed.

The stored register also carries `session`, `className`, `section`, `teacherName`, `submittedAt` and `counts`.

## A pupil's day

Each register makes a mark for each pupil it names (`StudentSessionMark`) and keeps one `StudentDay`. The
parents' record is `student_attendance_day`, id `<studentCode>|<date>`:
- The day's `status` is the first register's mark. The exception: a pupil marked absent and then present
  or late in a later register came late, so the day is `late`.
- The record adds `sessions`: `{"morning": "present", "afternoon": "absent"}`.
- Gate arrivals and departures (fingerprint reader) are kept as before.

## What parents are told

- **Morning:** every mark, as before. A correction is told only if the mark changed. If the gate already
  told them the child is in school, the register does not tell them again.
- **Afternoon and evening:** only an absence ("Amina is absent this afternoon"), or that an absence they
  were told about was a mistake ("Correction: Amina is in school this afternoon").
- Every absence is also emailed to guardians with an email address.
- The notification `data` is `{studentId, date, status, session}`.

## Report cards

`attendancePercent` counts the term's **morning and afternoon** marks: the share that are present or late.
Excused marks count neither way, and evening extra lessons are not counted. A term with no register marks
uses the old per-lesson figure.

## What the heads see (read-only)

Who sees which stages:
- the Principal: Secondary;
- a section head: their own stage;
- the owner and the administrator: every stage;
- someone limited to one campus: only that campus's classes.

Anyone else gets 403.

- `GET attendance/summary/?date=YYYY-MM-DD` (today when no date is given) returns:
  - `{date, stages: [as above], classes: [...], totals: {...}}`;
  - each class is `{id, name, section, pupils, classTeacher, sessions: {morning: {taken: true, present, late, absent, excused, by, at}, afternoon: {taken: false}}}`,
    with only the registers that stage calls;
  - `totals` is `{pupils, morning: {classes, taken, present, late, absent, excused}, ...}`.
- `GET attendance/register/?classId=&date=&session=` returns
  `{classId, className, section, date, session, taken, by, at, counts, entries: [{studentId, studentName, status}]}`.
  `status` is `""` for a pupil this register did not mark. An unknown class, or one this person does not
  see, is 404.
