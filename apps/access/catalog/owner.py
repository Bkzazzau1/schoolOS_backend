from .base import PROPRIETOR, workspace

# The owner's workspace. Screen keys match proprietor_workspace_page.dart.
OWNER = workspace(
    "owner",
    "Owner",
    {PROPRIETOR},
    [
        ("overview", "Executive Overview", "essential"),
        ("finance", "Owner Finance", "sensitive"),
        ("finance-approvals", "Concession Approvals", "sensitive"),
        ("collections", "Smart Money Collection", "sensitive"),
        ("mandates", "Mandates & Direct Debit", "sensitive"),
        ("enrollment", "Enrollment & Admissions"),
        ("alumni", "Alumni Management", "sensitive"),
        ("staff", "Staff & HR"),
        ("staffing", "Staffing"),
        ("jobs", "Jobs & Delegation", "sensitive"),
        ("staff-profiles", "Staff Profiles", "sensitive"),
        ("payroll", "Payroll & Salaries", "sensitive"),
        ("reports", "Executive Reports", "sensitive"),
        ("campuses", "Campus Comparison"),
        ("ai", "Proprietor AI"),
        ("structure", "Structure & Leadership"),
        ("appearance", "School Appearance"),
        # The brand kit, report card designs and (later) print orders (apps/designs).
        ("printing", "SkulGen Print"),
        # Question papers waiting for the owner's approval, and the approved ones (apps/papers).
        ("question-papers", "Question Papers"),
        # Lesson plans waiting for the owner's signature, and the signed and returned ones (apps/lesson_delivery).
        ("lesson-plans", "Lesson Plans"),
        # Every stage's class registers, read-only, and how many a day each calls (apps/class_register).
        ("attendance", "Attendance"),
        ("school-life", "School Life"),
        ("fingerprint", "Fingerprint Reader"),
        ("transferverify", "TransferVerify", "sensitive"),
        ("subscriptions", "Subscriptions", "sensitive"),
        # A hub for administrative setup screens (currently just Jobs & Delegation).
        ("settings", "Settings"),
        # Decides who sees what, so it can never be handed to anyone else.
        ("access", "Access & Activities", "owner-only", "sensitive"),
    ],
)
