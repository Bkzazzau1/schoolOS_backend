"""Values the School Store shares with the app. Each mirrors the app's.

A school's own shop - uniforms, books, stationery - sold to students at the point of sale. A sale is
paid there and then (cash, transfer or POS, like a fee payment in `apps.financeledger`), or - where the
school collects through Smart Money Collection - put on the FAMILY'S ACCOUNT: the child takes the item
now and the family pays later into its own store account number, which is never its school-fees
account (see ledger.py and accounts.py).
"""

import re

STORE_ITEM = "finance_store_item"
STORE_SALE = "finance_store_sale"

#: The sale is not paid now: it goes on the family's store account (see ledger.py).
FAMILY_ACCOUNT = "Family account"

MAX_AMOUNT = 100_000_000
MAX_NOTE = 300
MAX_SALE_ITEMS = 20
MAX_QUANTITY = 1000
MAX_STOCK = 1_000_000

#: Ids like "SALE-1234567890" / "ITEM-1234567890". Any tidy id is accepted, so two devices that pick
#: the same one are told there is a conflict instead of overwriting each other.
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{2,63}$")
