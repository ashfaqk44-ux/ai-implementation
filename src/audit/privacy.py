"""Masking of personal data in free text before it is sent to the LLM.

Human-written notes are free text: a real estate agent may type a phone number, an e-mail
address or the client's name. Agents that send note text to the LLM pass it through
`redact()` first (data minimisation, PDPL). The data is synthetic, but the PoC behaves as it
would with real data.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Phone-like: starts with +, 00 or 0 (UAE style: +971 50..., 050...), then 7 or more digits with
# spaces, dots, dashes or brackets between. Plain amounts such as 4500000 are not matched.
PHONE = re.compile(r"(?<![\w.])(?:\+|0)\d[\d\s().-]{5,}\d(?![\w.])")


def redact(text: str | None, names: Iterable[str | None] = ()) -> str:
    """Replace e-mail addresses, phone numbers and the given names with placeholders."""
    if not text:
        return ""
    out = EMAIL.sub("[email]", text)
    out = PHONE.sub(lambda m: "[phone]" if sum(c.isdigit() for c in m.group()) >= 7 else m.group(), out)
    for name in names:
        for part in {name, *(name or "").split()} if name else ():
            if part and len(part) >= 3:
                out = re.sub(rf"\b{re.escape(part)}\b", "[client]", out, flags=re.IGNORECASE)
    return out
