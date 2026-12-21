"""How SkulGen's server names itself when it calls another service (Paystack, Monnify, Remita, Lendsqr, Termii).

Python's own client calls itself "Python-urllib/3.x", and Paystack's firewall (Cloudflare, "Error 1010: Access denied") turns that name
away before Paystack ever sees the request - so a school's correct key looked refused. A plain name of SkulGen's own is let through.
"""

USER_AGENT = "SkulGen/1.0 (+https://skulgen.com)"
