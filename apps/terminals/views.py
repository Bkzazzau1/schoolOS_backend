"""The address the terminals themselves call.

This speaks the "push" protocol the common, inexpensive attendance terminals
use (ZKTeco and the many machines compatible with it): the terminal is given
this server's address once, and from then on it calls in by itself - to ask
for its settings, to hand over each recognition as it happens, and to ask
whether there is anything for it to do. Nothing has to be installed at the
school and the school's network needs no special setup, because the terminal
always makes the call.

The protocol is plain text and the machine cannot sign in. What it has is its
serial number, so:
- a serial no school has registered is refused, and the machine keeps its
  records to send again once somebody registers it;
- a terminal can only ever add punches under numbers. It cannot read
  anything, and it cannot touch any other record;
- a punch for a number nobody at the school has is kept aside, not guessed at.
"""

from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import services

#: How often, in seconds, the terminal asks whether there is anything to do.
ASK_EVERY = 30


def _say(text: str, status: int = 200) -> HttpResponse:
    return HttpResponse(text + "\n", status=status, content_type="text/plain")


def _terminal(request):
    return services.find_terminal(request.GET.get("SN"))


def _settings(terminal) -> str:
    zone_hours = int(timezone.now().astimezone(services.school_zone()).utcoffset().total_seconds() // 3600)
    return "\n".join(
        [
            f"GET OPTION FROM: {terminal.serial}",
            f"ATTLOGStamp={terminal.attlog_stamp or 0}",
            "OPERLOGStamp=9999",
            "ATTPHOTOStamp=9999",
            "ErrorDelay=60",
            f"Delay={ASK_EVERY}",
            "TransTimes=00:00;14:05",
            "TransInterval=1",
            "TransFlag=TransData AttLog",
            f"TimeZone={zone_hours}",
            "Realtime=1",
            "Encrypt=None",
        ]
    )


@csrf_exempt
def cdata(request):
    terminal = _terminal(request)
    if terminal is None:
        return _say("UNKNOWN DEVICE", 404)
    now = timezone.now()
    if request.method != "POST":
        services.heard(terminal, now)
        return _say(_settings(terminal))
    body = request.body.decode("utf-8", errors="replace")
    if request.GET.get("table", "").upper() == "ATTLOG":
        return _say(f"OK: {services.take_punches(terminal, body, now, request.GET.get('Stamp', ''))}")
    # Enrolments, photos, the machine's own log: acknowledged and not kept. No
    # fingerprint template or photograph of anybody is stored on this server.
    services.heard(terminal, now)
    return _say(f"OK: {len([line for line in body.splitlines() if line.strip()])}")


@csrf_exempt
def anything_else(request, what=""):
    """The terminal asking for work, reporting a command done, or checking the line."""
    terminal = _terminal(request)
    if terminal is None:
        return _say("UNKNOWN DEVICE", 404)
    services.heard(terminal, timezone.now())
    return _say("OK")
