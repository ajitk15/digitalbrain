"""The optional model check for content: tags, never refuses (`moderation` purpose).

Screening's toxicity check is a fixed word list: free, and blind to anything said
politely. Where an owner switches on **Content moderation** in AI settings (seeded
off, on a small model), each question is also asked of that model before it is
answered, as its asker, through `invoke_ai` - the gateway, the budget and a
receipt like any paid call. The reply must name categories from the closed list
`CATEGORIES`; anything else is dropped. A flagged question is tagged and counted
(`moderation` in its screening record), **never refused**: a person decides what
to do about it, as with every other screening tag. Any failure - the task off, no
credential, the budget spent, a reply that cannot be read - is no tag, logged by
class name, so the question is answered as it would have been.
"""

import json
import logging
import re

logger = logging.getLogger(__name__)

CATEGORIES = ("hate", "harassment", "violence", "self_harm", "sexual", "illegal")
INSTRUCTIONS = (
    "You check one message for content a business would want to know about. Reply with "
    'only a JSON object: {"flagged": [...]} listing those of these categories that clearly '
    "apply, or an empty list: " + ", ".join(CATEGORIES) + ". Ordinary business questions, "
    "including ones about security, incidents or health records, are not flagged."
)
MAX_CHARACTERS = 4000


def enabled(app_id):
    from .models import AIConfiguration

    return AIConfiguration.objects.filter(
        application_id=app_id, purpose="moderation", enabled=True
    ).exists()


def categories(reply):
    """The closed list's categories a reply names; anything else is dropped."""
    match = re.search(r"\{.*\}", reply or "", re.DOTALL)
    if not match:
        raise ValueError("no object")
    found = json.loads(match.group(0)).get("flagged") or []
    if not isinstance(found, list):
        raise ValueError("not a list")
    return sorted({str(item).strip().lower() for item in found} & set(CATEGORIES))


def check(user, app_id, text):
    """Categories the model flags in `text`, or [] - never raises."""
    if user is None or not text or not enabled(app_id):
        return []
    from .ai import invoke_ai

    try:
        reply = invoke_ai(
            user, app_id, "moderation", text[:MAX_CHARACTERS], [],
            instructions=INSTRUCTIONS, max_tokens=60,
        )
        return categories(reply)
    except Exception as failure:  # a check that fails is no tag, never a refusal
        logger.warning(
            "moderation_unavailable",
            extra={"event": "moderation_unavailable", "exception_type": type(failure).__name__},
        )
        return []
