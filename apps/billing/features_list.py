"""The features, as a school owner would name them (see features.py for what each field does).

Checked against what really works for a school on 2027-01-02: screens that only show sample data or are empty
(the website manager, staff attendance desk, notices, meals, noticeboard, fee reminders, incidents, operations,
learning progress, every "AI" screen) are left out on purpose. A screen left out is never hidden by a package.
The lock codes are the ones in apps.billing.premium_access (a test checks they match).
"""

from .features import Feature

GROUPS = (
    "Students and families",
    "Teaching and learning",
    "Results and exams",
    "Attendance",
    "Staff",
    "Money",
    "School life",
    "Running the school",
    "Ordered separately",
)

FEATURES = (
    # -- what every school has, whatever it pays ------------------------------------------------------------------
    Feature(
        "student_records", "Student records and admissions",
        "Register pupils with their guardians and logins, keep each pupil's details, documents and passport "
        "photo, and move, promote or transfer them.",
        "Students and families",
        activities=("administrator.students", "administrator.registration", "administrator.lifecycle",
                    "administrator.records", "administrator.admissions", "owner.enrollment", "principal.students",
                    "teacher.students", "teacher.classes"),
        core=True),
    Feature(
        "parent_app", "Parent app and messages",
        "Parents see each child's day, attendance, released results, fees and receipts, and message the class "
        "teacher.",
        "Students and families",
        activities=("parent.children", "parent.messages", "teacher.family-messages", "teacher.messages"),
        core=True),
    Feature(
        "school_setup", "School set-up",
        "Sections, classes, sessions, terms, subjects and topics, stage heads and leaders, jobs and duties, and "
        "who sees which screen.",
        "Running the school",
        activities=("owner.structure", "administrator.academics", "administrator.curriculum", "owner.jobs",
                    "owner.access"),
        core=True),
    Feature(
        "staff_records", "Staff files and staff invitations",
        "Each staff member's file, qualifications and documents. Staff register themselves from a link and the "
        "owner approves them.",
        "Staff",
        activities=("owner.staff", "owner.staff-profiles", "principal.staff-profiles", "administrator.staff",
                    "administrator.staff-profiles"),
        core=True),
    Feature(
        "teaching_assignments", "Teaching assignments and class teachers",
        "Who teaches each subject in each class, each class's class teacher, and handing a class over.",
        "Staff",
        activities=("owner.staffing", "principal.assignments", "principal.class-teachers", "principal.teachers"),
        core=True),
    Feature(
        "class_register", "Class attendance register",
        "The class teacher calls the register up to three times a day; parents are told at once, and absences "
        "are emailed.",
        "Attendance",
        activities=("teacher.class-register", "owner.attendance", "principal.attendance", "parent.attendance"),
        core=True),
    Feature(
        "scores", "Entering and releasing scores",
        "Teachers enter test and exam scores; the office locks, releases or returns them.",
        "Results and exams",
        activities=("teacher.assessments", "administrator.assessment-release"),
        core=True),
    Feature(
        "school_fees", "School fees and receipts",
        "Fees for each section and term, each pupil's bill and balance, payments by cash, transfer or POS, and "
        "numbered receipts parents can see.",
        "Money",
        activities=("finance.fee-structure", "finance.accounts", "finance.receipts", "finance.debt-aging",
                    "owner.finance"),
        core=True),
    Feature(
        "community", "School community",
        "A private school feed where staff and parents post, comment and react.",
        "School life",
        activities=("schoollife.community",),
        core=True),
    Feature(
        "events", "Events and holidays",
        "The school calendar: events parents see, and holidays that the registers skip.",
        "School life",
        activities=("schoollife.events",),
        core=True),
    Feature(
        "offline_and_devices", "Works offline, on phones and the web",
        "Everything keeps working without internet and catches up later; data on the phone is encrypted; the "
        "same app runs in a web browser.",
        "Running the school",
        core=True),

    # -- sold in packages --------------------------------------------------------------------------------------------
    Feature(
        "timetable", "Timetable",
        "Build the timetable with clash checks; every teacher gets their own, with substitutions.",
        "Teaching and learning",
        activities=("administrator.timetable", "teacher.timetable", "principal.timetable"),
        entity_types=("academic_timetable_entry", "academic_timetable_override", "teacher_timetable_intent",
                      "teacher_timetable_schedule")),
    Feature(
        "weekly_learning", "Weekly learning notes",
        "Each week teachers tell parents what was covered and what comes next.",
        "Teaching and learning",
        activities=("teacher.weekly-progress", "parent.weekly-learning"),
        entity_types=("teacher_weekly_learning_update",)),
    Feature(
        "assignments", "Homework and assignments",
        "Set and close homework; pupils hand it in in the app; teachers mark it; parents follow it.",
        "Teaching and learning",
        activities=("teacher.assignments", "parent.assignments"),
        # Setting new homework needs the package; pupils still hand in, and teachers still mark, what was set.
        entity_types=("academic_assignment",)),
    Feature(
        "lesson_plans", "Lesson plans and signing",
        "Teachers write lesson plans; the stage head signs them with their own signature; print a week or a "
        "whole term.",
        "Teaching and learning",
        activities=("teacher.lesson-plans", "owner.lesson-plans"),
        entity_types=("teacher_lesson_plan", "lesson_plan_review", "lesson_delivery_record")),
    Feature(
        "syllabus", "Scheme of work tracking",
        "Each teacher's scheme of work, ticked off as lessons are recorded.",
        "Teaching and learning",
        activities=("teacher.syllabus",),
        entity_types=("teacher_syllabus_progress",)),
    Feature(
        "report_cards", "Report cards",
        "Compile each class's report cards, add class teacher remarks, approve them, release them to parents "
        "and print the official PDF.",
        "Results and exams",
        activities=("administrator.report-cards", "principal.results", "teacher.class-teacher"),
        entity_types=("academic_report_card_batch",),
        locks=("report_card_generation",)),
    Feature(
        "cbt", "Computer-based tests (CBT)",
        "Build tests that pupils sit in the app, marked for you.",
        "Results and exams",
        activities=("teacher.cbt",),
        # Only publishing a new test is refused (the lock). Drafts, closing a test and pupils' attempts never are.
        locks=("cbt_exam_publish",)),
    Feature(
        "question_papers", "Question papers",
        "Set papers from a question bank, send them for approval, and print papers and answer sheets.",
        "Results and exams",
        activities=("teacher.question-papers", "owner.question-papers")),
    Feature(
        "id_cards", "Student ID cards",
        "ID cards with the pupil's passport photo and a QR code anyone can check.",
        "Students and families",
        locks=("student_id_cards",)),
    Feature(
        "staff_clock_in", "Staff clock-in from their phone",
        "Staff clock in with their phone's fingerprint or screen lock, checked against the school's Wi-Fi.",
        "Attendance",
        entity_types=("staff_clock_day",),
        locks=("staff_phone_clock_in",)),
    Feature(
        "performance", "School and teacher performance",
        "Scorecards from the school's own records: class averages, attendance, syllabus coverage and each "
        "teacher's work.",
        "Running the school",
        activities=("principal.performance", "principal.academics", "teacher.performance")),
    Feature(
        "scholarships", "Scholarships and discounts",
        "Request a scholarship or discount for a pupil; it lowers the bill once the owner approves it.",
        "Money",
        activities=("finance.scholarships", "owner.finance-approvals"),
        entity_types=("concession_request",)),
    Feature(
        "expenses", "Expenses and income",
        "Record income, and expenses that wait for the owner's approval.",
        "Money",
        activities=("finance.expenses",),
        entity_types=("finance_cashflow_entry",)),
    Feature(
        "school_store", "School store",
        "Books, uniforms and other items with stock; counter sales; parents order in the app and collect.",
        "Money",
        activities=("finance.store",),
        entity_types=("finance_store_item", "finance_store_sale"),
        locks=("parent_store_ordering",)),
    Feature(
        "smart_collection", "Smart Money Collection",
        "Each family gets its own account number with the school's Paystack or Monnify account, and payments "
        "are matched to them.",
        "Money",
        activities=("owner.collections", "finance.collections")),
    Feature(
        "mandates", "Direct debit mandates",
        "Parents agree to direct debits; the school prepares and approves each debit run.",
        "Money",
        activities=("owner.mandates", "finance.mandates")),
    Feature(
        "payroll", "Payroll and salaries",
        "Each staff member's salary, who may approve and pay salaries, and the monthly payroll steps.",
        "Staff",
        activities=("owner.payroll", "finance.payroll"),
        entity_types=("owner_payroll_authorizer", "payroll_batch", "payroll_attendance_summary")),
    Feature(
        "transferverify", "TransferVerify",
        "Privately mark pupils who left owing fees and check pupils joining from other schools.",
        "Money",
        activities=("owner.transferverify", "parent.transferverify"),
        entity_types=("transferverify_bad_debt_classification",)),
    Feature(
        "announcements", "Announcements",
        "Send announcements to every family or every teacher in the app.",
        "School life",
        activities=("principal.communication",),
        entity_types=("principal_outgoing_communication",)),
    Feature(
        "gallery", "Photo and video gallery",
        "Term albums of photos and videos; parents see their child's class albums.",
        "School life",
        activities=("schoollife.gallery", "principal.gallery", "teacher.gallery"),
        entity_types=("gallery_media_album",)),
    Feature(
        "excursions", "Excursions",
        "Plan trips with leadership sign-off and photos.",
        "School life",
        activities=("schoollife.excursions", "principal.excursions", "teacher.excursions"),
        entity_types=("school_excursion",)),
    Feature(
        "clubs_and_houses", "Clubs, houses and assemblies",
        "Clubs and their coordinators, houses and house points, assemblies and service projects.",
        "School life",
        activities=("schoollife.activities", "schoollife.houses", "schoollife.assembly", "schoollife.service"),
        entity_types=("school_activity", "school_house", "assembly_session", "service_project")),
    Feature(
        "boarding", "Boarding",
        "Dormitories, house parents and capacity.",
        "School life",
        activities=("schoollife.boarding",),
        entity_types=("boarding_dorm",)),
    Feature(
        "transport", "School transport and drivers",
        "Routes, stops, vehicles and riders; drivers run the morning and afternoon trips with safety checks and "
        "incident reports.",
        "School life",
        activities=("schoollife.transport", "driver.morning", "driver.afternoon", "driver.riders", "driver.route",
                    "driver.vehicle-check", "driver.incidents", "driver.messages", "driver.history"),
        entity_types=("driver_afternoon_run", "driver_alert", "driver_alert_receipt", "driver_message",
                      "driver_message_receipt", "driver_morning_run", "driver_transport_assignment",
                      "driver_transport_event", "driver_transport_incident", "driver_vehicle_check",
                      "driver_vehicle_defect", "school_transport_route", "transport_assignment_event",
                      "transport_case_event", "transport_rider_assignment", "transport_rider_assignment_event",
                      "transport_route_event", "transport_route_plan", "transport_vehicle_clearance",
                      "transport_vehicle_event")),
    Feature(
        "visitors", "Visitors and lost property",
        "A visitor log, and found items with claims.",
        "School life",
        activities=("schoollife.visitors", "schoollife.lost-found"),
        entity_types=("visitor_record", "lost_found_item")),
    Feature(
        "alumni", "Alumni",
        "Leavers become alumni with a directory, reunions, mentoring, jobs and give-back pledges.",
        "School life",
        activities=("owner.alumni", "principal.alumni", "administrator.alumni", "alumni.profile",
                    "alumni.directory", "alumni.events", "alumni.mentorship", "alumni.opportunities",
                    "alumni.give-back")),
    Feature(
        "campuses", "Several campuses",
        "Run several campuses: sections, staff and leaders per campus, and staff who see only their own campus.",
        "Running the school",
        activities=("owner.campuses",)),
    Feature(
        "owner_reports", "Owner's reports",
        "Ready-made reports on staff, fees, concessions, payroll and enrolment.",
        "Running the school",
        activities=("owner.reports", "finance.reports", "finance.reconciliation")),
    Feature(
        "appearance", "School logo and colours",
        "The school's own logo and colours across the app.",
        "Running the school",
        activities=("owner.appearance",),
        entity_types=("school_appearance",)),

    # -- ordered from SkulGen, never part of a package -----------------------------------------------------------------
    Feature(
        "skulgen_print", "SkulGen Print",
        "Design report cards, exam sheets and ID cards, and have SkulGen print and deliver them.",
        "Ordered separately",
        activities=("owner.printing", "administrator.printing"),
        add_on=True),
    Feature(
        "fingerprint_readers", "Fingerprint readers",
        "Pupils and staff scan a finger at the gate; parents are told when their child arrives and leaves.",
        "Ordered separately",
        activities=("owner.fingerprint", "principal.fingerprint", "administrator.fingerprint",
                    "general.fingerprint"),
        add_on=True),
    Feature(
        "gate_terminals", "Gate terminals",
        "Staff clock in at a terminal at the school gate.",
        "Ordered separately",
        add_on=True),
)
