"""What SkulGen offers, for anyone: the skulgen.com features page reads it (website/features/).

  GET public/packages/    every feature, the packages and what each includes, and the final prices only

Nothing about any school, and never a placeholder price (a price not yet final is shown as "ask us").
"""

from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import features as catalog
from . import packages

#: The public website's addresses: a page there may read this answer.
WEBSITE_ORIGINS = frozenset({"https://skulgen.com", "https://www.skulgen.com"})


def offer() -> dict:
    rows = []
    for package, price in packages.choosable():
        row = packages.describe_package(package, price)
        if not row["approved"]:
            row["perStudentMinor"] = None
        rows.append(row)
    return {
        "groups": list(catalog.GROUPS),
        "features": packages.catalog_rows(),
        "packages": rows,
        "yearDiscountPercent": 10,
        "freeDays": 30,
    }


class PublicPackagesView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get(self, request):
        response = Response(offer())
        response["Cache-Control"] = "public, max-age=300"
        origin = request.headers.get("Origin", "")
        if origin in WEBSITE_ORIGINS:
            response["Access-Control-Allow-Origin"] = origin
            response["Vary"] = "Origin"
        return response
