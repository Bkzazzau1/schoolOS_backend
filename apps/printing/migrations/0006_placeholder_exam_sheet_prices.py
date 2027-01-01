"""Exam sheets from SkulGen Print (print.md 5), with PLACEHOLDER prices: SkulGen has not set its prices yet
(print.md 13). Every band is marked `placeholder`, so the app says the prices are not final and nobody can pay one.
Only adds: a product already there is left as it is.

A booklet's price depends on its pages, which its design sets: the order fills in the "pages" choice itself
(`setBy: design`), and the school never picks it."""

import datetime

from django.db import migrations

PLACEHOLDER = "PLACEHOLDER: not a real price yet. SkulGen sets its prices (print.md 13)."
STARTS = datetime.date(2026, 12, 31)
#: (from, to) of each band.
RANGES = ((1, 499), (500, 1999), (2000, None))

#: code, name, unit, options, {options key: [(price, printer's cost) in naira for each range]}
PRODUCTS = [
    ("answer_booklet", "Answer booklets", "booklet",
     {"pages": {"label": "Pages", "default": "8", "setBy": "design",
                "choices": {"4": "4 pages", "8": "8 pages", "12": "12 pages", "16": "16 pages"}}},
     {"pages=4": [(90, 55), (75, 45), (60, 36)],
      "pages=8": [(150, 90), (125, 75), (100, 60)],
      "pages=12": [(210, 125), (175, 105), (140, 84)],
      "pages=16": [(270, 160), (225, 135), (180, 108)]}),
    ("answer_sheet", "Answer sheets", "sheet", {}, {"": [(40, 24), (30, 18), (25, 15)]}),
    ("objective_sheet", "Objective answer sheets", "sheet", {}, {"": [(35, 21), (28, 17), (22, 13)]}),
    ("graph_sheet", "Graph sheets", "sheet", {}, {"": [(40, 24), (30, 18), (25, 15)]}),
]


def add(apps, schema_editor):
    Product = apps.get_model("printing", "PrintProduct")
    Band = apps.get_model("printing", "PrintPriceBand")
    for code, name, unit, options, prices in PRODUCTS:
        if Product.objects.filter(code=code).exists():
            continue
        product = Product.objects.create(code=code, name=name, kind="exam_sheet", unit=unit, minimum_quantity=1,
                                         options=options)
        for key, bands in prices.items():
            for (low, high), (price, cost) in zip(RANGES, bands):
                Band.objects.create(
                    product=product, options_key=key, min_quantity=low, max_quantity=high,
                    unit_price_minor=price * 100, unit_cost_minor=cost * 100, setup_minor=0,
                    delivery_minor=5000 * 100, rush_percent=25, currency="NGN", starts_on=STARTS, placeholder=True,
                    note=PLACEHOLDER,
                )


class Migration(migrations.Migration):
    dependencies = [("printing", "0005_exam_sheet_orders")]

    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
