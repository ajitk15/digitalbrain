"""Tonality: an owner's answer style, and how every answer measures against it.

The reference architecture's "Tonality" box. An owner chooses a style on AI
settings (`AIConfiguration.style` on Chat conversation): plain, formal or brief,
or none - the default, which asks the model nothing new, so an application that
never chose one reads exactly the prompt it always did. A chosen style is given
to the model beside the question (`framed`), as an agent profile's instructions
are; chat's prompt, numbering and citation checks are unchanged. Changing what a
model reads is measured first: `chat_pack` and `llm_drift` with the style on.

Every answer is measured by rules, never a model (`measure`, kept on
`ChatMessage.tone`): sentences, words a sentence, hedges, a reading-ease score,
and - when a style was chosen - whether the answer fits it and why not. Numbers
and short reasons only, never text. AI settings and the chat agent's page show
the last `WINDOW_DAYS` (`summary`).
"""

import re
from datetime import timedelta

STYLES = {
    "": ("None", "The model is asked nothing about style."),
    "plain": (
        "Plain",
        "Write in plain words for a non-specialist: short sentences, no jargon left "
        "unexplained.",
    ),
    "formal": (
        "Formal",
        "Write formally: complete sentences, no contractions, no exclamation marks, "
        "no casual asides.",
    ),
    "brief": (
        "Brief",
        "Be brief: answer in at most three short sentences or a short list, nothing more.",
    ),
}
WINDOW_DAYS = 30
#: Where a style is judged departed from.
PLAIN_WORDS_A_SENTENCE = 22
PLAIN_READING_EASE = 45
BRIEF_WORDS = 90
HEDGE_SHARE = 0.04

HEDGES = re.compile(
    r"\b(?:might|may|perhaps|possibly|probably|likely|unlikely|seems?|appears?|"
    r"i think|i believe|it is possible|could be|not sure|unclear)\b",
    re.IGNORECASE,
)
CONTRACTION = re.compile(r"\b\w+'(?:t|s|re|ve|ll|d|m)\b", re.IGNORECASE)
WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")
SENTENCE_END = re.compile(r"[.!?]+(?:\s|$)")
#: Markdown and citation markers are not prose.
NOT_PROSE = re.compile(r"`[^`]*`|\[\d+\]|^\s*[-*#>|].*$", re.MULTILINE)


def instruction(style):
    return STYLES.get(style or "", STYLES[""])[1] if style else ""


def framed(style, question):
    """The question as the model reads it under this style; unchanged with none."""
    if not style or style not in STYLES:
        return question
    return f"Answer style an owner of this application chose: {STYLES[style][1]}\n\n{question}"


def style_for(app_id):
    """The style chosen on this application's Chat conversation task, or ""."""
    from .models import AIConfiguration

    return (
        AIConfiguration.objects.filter(application_id=app_id, purpose="chat")
        .values_list("style", flat=True)
        .first()
        or ""
    )


def _syllables(word):
    word = word.lower().strip("'")
    groups = re.findall(r"[aeiouy]+", word)
    count = len(groups) - (1 if word.endswith("e") and len(groups) > 1 else 0)
    return max(1, count)


def measure(text, style=""):
    """Figures for one answer, and whether it fits `style`. None for no prose."""
    prose = NOT_PROSE.sub(" ", text or "")
    words = WORD.findall(prose)
    if not words:
        return None
    sentences = max(1, len(SENTENCE_END.findall(prose)))
    per_sentence = len(words) / sentences
    syllables = sum(_syllables(word) for word in words) / len(words)
    ease = round(206.835 - 1.015 * per_sentence - 84.6 * syllables, 1)
    hedges = len(HEDGES.findall(prose))
    found = {
        "words": len(words),
        "sentences": sentences,
        "words_a_sentence": round(per_sentence, 1),
        "reading_ease": ease,
        "hedges": hedges,
    }
    if style in STYLES and style:
        reasons = []
        if style == "plain":
            if per_sentence > PLAIN_WORDS_A_SENTENCE:
                reasons.append("long sentences")
            if ease < PLAIN_READING_EASE:
                reasons.append("hard to read")
        elif style == "formal":
            if CONTRACTION.search(prose):
                reasons.append("contractions")
            if "!" in prose:
                reasons.append("exclamation marks")
        elif style == "brief" and len(words) > BRIEF_WORDS:
            reasons.append("too long")
        if hedges / len(words) > HEDGE_SHARE:
            reasons.append("hedging")
        found.update({"style": style, "fits": not reasons, "departs": reasons})
    return found


def summary(app, days=WINDOW_DAYS):
    """The last `days` of answers' tone: averages and the share that fit."""
    from django.utils import timezone

    from .models import ChatMessage

    since = timezone.now() - timedelta(days=days)
    rows = [
        tone
        for tone in ChatMessage.objects.filter(
            application=app, role="assistant", status="complete", created_at__gte=since
        )
        .exclude(tone=None)
        .values_list("tone", flat=True)
        if isinstance(tone, dict) and tone.get("words")
    ]
    if not rows:
        return None
    judged = [row for row in rows if "fits" in row]
    departs = {}
    for row in judged:
        for reason in row.get("departs", []):
            departs[reason] = departs.get(reason, 0) + 1
    return {
        "answers": len(rows),
        "words": round(sum(row["words"] for row in rows) / len(rows)),
        "words_a_sentence": round(sum(row["words_a_sentence"] for row in rows) / len(rows), 1),
        "reading_ease": round(sum(row["reading_ease"] for row in rows) / len(rows), 1),
        "hedges": round(sum(row["hedges"] for row in rows) / len(rows), 2),
        "judged": len(judged),
        "fit_share": round(100 * sum(row["fits"] for row in judged) / len(judged), 1)
        if judged
        else None,
        "departs": sorted(departs.items(), key=lambda item: -item[1]),
        "days": days,
    }


def set_style(user, app, style):
    from django.core.exceptions import ValidationError

    from .models import AIConfiguration
    from .services import audit

    if style not in STYLES:
        raise ValidationError("Choose a style from the list.")
    changed = AIConfiguration.objects.filter(application=app, purpose="chat").update(style=style)
    if not changed:
        raise ValidationError("Configure Chat conversation first.")
    audit(user, "ai.style_set", app.pk, app.product.portfolio.organization,
          details={"style": style or "none"})
