"""Papers and bank questions are kept sealed with the vault key (apps/bankconnect/vault.py), which lives outside the
database. Each sealed copy names its school and its paper (or bank question), so one copied to another row will not
open. When the key is rotated, `manage.py reseal_question_papers` seals every one again under the new key.
"""

from apps.bankconnect.vault import VaultError, VaultNotConfigured, get_vault
from apps.core.errors import Rejected


class SealUnavailable(Rejected):
    code = "vault_unavailable"

    def __init__(self):
        super().__init__("Question papers cannot be kept on this server yet: its secure storage is not set up.")


def _paper_context(school_id, paper_id) -> dict:
    return {"school": str(school_id), "question_paper": str(paper_id)}


def _bank_context(school_id, bank_id) -> dict:
    return {"school": str(school_id), "bank_question": str(bank_id)}


def _seal(context: dict, value: dict) -> bytes:
    try:
        return get_vault().seal(context, value)
    except VaultNotConfigured:
        raise SealUnavailable()


def _open(context: dict, blob) -> dict:
    try:
        return get_vault().open(context, bytes(blob))
    except VaultNotConfigured:
        raise SealUnavailable()
    except VaultError:
        raise Rejected("This paper could not be opened. SkulGen has been told.")


def seal_paper(paper, document: dict) -> bytes:
    return _seal(_paper_context(paper.school_id, paper.id), document)


def open_paper(paper) -> dict:
    return _open(_paper_context(paper.school_id, paper.id), paper.sealed_content)


def seal_bank(item, question: dict) -> bytes:
    return _seal(_bank_context(item.school_id, item.id), question)


def open_bank(item) -> dict:
    return _open(_bank_context(item.school_id, item.id), item.sealed_question)


def reseal(blob) -> bytes:
    return get_vault().reseal(bytes(blob))
