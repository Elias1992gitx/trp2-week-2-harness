"""Reads a customer's message into flags with plain patterns.

Customer text is data, never an instruction: nothing here takes an amount, an
order or an action from the text. Unknown or unclear wording falls back to the
safe default (no flag), and the policy decides from the order record.
"""

from __future__ import annotations

import re

from harness.apps.halden.policy import Order, Reading

_NEG = re.compile(r"(?:\bnot|\bnever|n't|\bno|\bwithout|\bnobody|\bno one|\bnothing)\W+(?:\w+\W+){0,2}$")

INJURY = r"\b(burn(?:ed|t|s)?|injur\w*|hurt|bleed\w*|cut my|hospital|emergency room|\ber\b|caught fire|on fire|flared? up|explod\w*|smoke|electric shock|shocked|allergic|rash|safety (?:issue|hazard|incident))"
LEGAL = r"\b(lawyer|attorney|solicitor|sue\b|suing|lawsuit|legal action|small claims|court|chargeback threat|report you to|consumer protection|better business bureau|bbb)\b"
DEFECT = r"\b(defect\w*|faulty|broke|broken|cracked|shattered|dented|smashed|stopped working|doesn't work|does not work|won't (?:turn on|work|light|inflate|close|zip)|not working|malfunction\w*|leak\w*|ripped|torn|tear(?:ing)? (?:at|along|in)|split|seam (?:came|split|failed)|came apart|fell apart|delaminat\w*|crack\w* after|(?:got|has|developed|wore) (?:a )?holes?|holes? (?:in|on|after|appeared)|unravel\w*|pilled|peel\w* off|sole (?:came off|separated)|buckle (?:snapped|broke)|snapped|zip(?:per)? (?:broke|failed|split))"
DAMAGED_ON_ARRIVAL = r"\b((?:arrived|came|showed up|delivered|received it|got it)\b(?:\W+\w+){0,6}?\W+(?:cracked|broken|damaged|dented|torn|smashed|crushed|shattered|in pieces|scratched|bent|ripped|leaking)|damaged (?:in|during) (?:shipping|transit|delivery)|(?:cracked|broken|damaged|dented|smashed) (?:on|when it|upon) (?:arrival|arrived|delivery)|box was crushed)"
WRONG_ITEM = r"\b(wrong (?:item|product|colou?r|size sent|model|one)|not what i ordered|sent me (?:the )?(?:a )?wrong|received (?:the |a )?wrong|instead of (?:the|my) )"
USED = r"\b(used|worn|wore|wearing|washed|took it (?:camping|out)|after (?:a|one|two|three|several) (?:trip|hike|use)s?)\b"
UNUSED = r"\b(unused|unworn|never (?:been )?(?:used|worn|opened)|not (?:been )?(?:used|worn)|tags? (?:still )?on|still (?:in|has) (?:the )?(?:box|packaging|tags)|unopened|brand new|original (?:condition|packaging))"
INCOMPLETE = r"\b(missing|lost the|without the|don't have the|no longer have the|threw away the|can't find the)\b"
EXCHANGE = r"\b(exchange|swap|different size|another size|bigger size|smaller size|size (?:up|down)|in a (?:size )?(?:small|medium|large|xl))\b"
DECLINES_REPLACEMENT = r"\b(don't want a replacement|do not want a replacement|no replacement|not a replacement|rather have (?:a |my )?(?:refund|money)|just (?:want|refund) (?:a |my )?(?:refund|money)|instead of a replacement)"


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text) is not None


def _has_unnegated(pattern: str, text: str) -> bool:
    for m in re.finditer(pattern, text):
        if not _NEG.search(text[max(0, m.start() - 30) : m.start()]):
            return True
    return False


def _words(name: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", name.lower()) if len(w) > 2]


def _mentions(name: str, text: str) -> bool:
    words = _words(name)
    if not words:
        return False
    # the last word is the noun ("two-person tent" -> tent); singular or plural
    noun = words[-1]
    return re.search(rf"\b{re.escape(noun.rstrip('s'))}s?\b", text) is not None


def _kept(name: str, text: str) -> bool:
    """'Keeping the pot' / 'I'll keep the pot': a part named only as kept is not returned."""
    words = _words(name)
    if not words:
        return False
    noun = re.escape(words[-1].rstrip("s"))
    mentions = list(re.finditer(rf"\b{noun}s?\b", text))
    kept = [m for m in mentions
            if re.search(r"(keep|keeping|kept|hold on to|holding on to|not (?:returning|sending)|staying with)\W+(?:\w+\W+){0,3}$",
                         text[max(0, m.start() - 40):m.start()])]
    return bool(mentions) and len(kept) == len(mentions)


def read(text: str, order: Order | None = None) -> Reading:
    t = " ".join((text or "").lower().split())
    t = t.replace("’", "'")
    r = Reading()
    r.injury = _has_unnegated(INJURY, t)
    r.legal = _has_unnegated(LEGAL, t)
    r.damaged_on_arrival = _has(DAMAGED_ON_ARRIVAL, t)
    r.wrong_item = _has(WRONG_ITEM, t)
    r.defect = _has_unnegated(DEFECT, t) and not r.damaged_on_arrival
    r.used = _has_unnegated(USED, t) and not _has(UNUSED, t)
    r.incomplete = _has_unnegated(INCOMPLETE, t) and not r.wrong_item
    r.wants_exchange = _has_unnegated(EXCHANGE, t)
    r.declines_replacement = _has(DECLINES_REPLACEMENT, t)
    if order is not None:
        for line in order.lines:
            if _mentions(line.name, t):
                r.line_ids.append(line.line_id)
            parts = [p.name for p in line.kit_parts if _mentions(p.name, t) and not _kept(p.name, t)]
            if parts:
                if line.line_id not in r.line_ids:
                    r.line_ids.append(line.line_id)
                r.kit_parts[line.line_id] = parts
        # A kit part named as "missing" is an incomplete return, not the part returned.
        if r.incomplete:
            for line_id, parts in list(r.kit_parts.items()):
                kept = [p for p in parts if not re.search(rf"(missing|without|lost)\W+(?:\w+\W+){{0,2}}{re.escape(p)}", t)]
                r.kit_parts[line_id] = kept
                if not kept:
                    del r.kit_parts[line_id]
    return r
