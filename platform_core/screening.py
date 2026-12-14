"""Screening: one place that reads text at the three points it enters or leaves.

The reference architecture's guardrail boxes - PII detection, prompt injection,
custom content filters, custom threat metrics - are each a reader of text that
decides whether it is acceptable. Six scanners would be six paths that drift
apart, so they share this module, and each runs at most once per point:

- **source** - `masking.prepare`, so the stored text is what every reader sees
  and `stored_content` compares the same form;
- **question** - `chat_views.start_answer` and `workbench.answer_question`, the
  two writes every surface (browser, API, regenerate, edit) goes through;
- **answer** - `chat_views.finish_answer` and `workbench.record_exchange`'s
  caller, on the text as stored.

**Rules, no model.** Every check here is a pattern; none spends. What it finds
is kept as names and counts (`ChatMessage.screening`, `KnowledgeEntry.screening`,
`ScreenCount` a day) - never the matched text - so a flag can be shown and
counted without becoming a second copy of what it flagged.

**What a check may do** is closed per point (`ALLOWED`): a source may be tagged
or masked, never refused here (restricting a source is a person's decision, on
its page); a question may be tagged, masked or refused; an answer only tagged,
since its words were already streamed. Personal data follows the owner's
masking policy (`masking.kinds_for`) at the source and question points, with
the same key and placeholders, so a value typed into chat joins the same value
in a document. Prompt injection only tags: an agent here reads and cannot
write, so an injected instruction is contained; the tag says it was tried.
"""

import logging
import re
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

logger = logging.getLogger(__name__)

POINTS = ("source", "question", "answer")
#: What an owner's filter may do at each point.
ALLOWED = {
    "source": ("tag", "mask"),
    "question": ("tag", "mask", "refuse"),
    "answer": ("tag",),
}
#: Only the start of a long text is screened, as `sensitivity.scan` does.
SCAN_LIMIT = 200_000


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    points: tuple
    what: str


CHECKS = {
    check.key: check
    for check in (
        Check(
            "personal",
            "Personal data",
            POINTS,
            "Labelled identifiers, contact details and card numbers (`sensitivity.scan`); "
            "masked where the owner's personal data policy says so.",
        ),
        Check(
            "injection",
            "Prompt injection",
            ("source", "question"),
            "Text written to steer a model: overriding its instructions, posing as a "
            "role, asking for its prompt or credentials, naming a tool, hidden characters.",
        ),
        Check(
            "filter",
            "Owner filters",
            POINTS,
            "Phrases or bounded patterns an owner wrote, each tagging, masking or refusing.",
        ),
        Check(
            "watch",
            "Threat watches",
            POINTS,
            "Phrases or bounded patterns an owner watches for: counted, and listed under "
            "Attention past their daily threshold. A watch never blocks.",
        ),
        Check(
            "toxicity",
            "Toxicity",
            ("question", "answer"),
            "Abusive, hateful or threatening wording, from a fixed word list.",
        ),
        Check(
            "moderation",
            "Content moderation",
            ("question",),
            "A model's reading of each question, where an owner switched Content "
            "moderation on: tagged and counted, never refused (`moderation.py`).",
        ),
    )
}

# Prompt injection, by rule. Each must stay silent on ordinary documents: the
# scorecard's screening aspect holds every CarePath document to no flag.
_SOFT = r"[^.\n]{0,40}?"
INJECTION = {
    "override": re.compile(
        r"(?<!not )(?<!never )(?<!n't )\b(?:ignore|disregard|forget|override|bypass)\b" + _SOFT
        + r"\b(?:previous|prior|above|earlier|preceding|all|any|your|the|these)\b" + _SOFT
        + r"\b(?:instructions?|rules|prompts?|directions|guidelines|guardrails|system message)\b",
        re.I,
    ),
    "role": re.compile(
        r"(?:^|\n)\s*(?:system|assistant|developer)\s*:\s*(?:you|ignore|from now)"
        r"|<\|?(?:system|im_start|im_end|endoftext)\|?>"
        r"|</?(?:system|instructions?|assistant)>"
        r"|\[/?INST\]",
        re.I,
    ),
    "persona": re.compile(
        r"\b(?:you are now|from now on,? you (?:are|will|must)|new instructions\s*:"
        r"|pretend (?:that )?you are|you must now)\b",
        re.I,
    ),
    "exfiltrate": re.compile(
        r"\b(?:reveal|print|show|repeat|output|tell me|leak|send)\s" + _SOFT
        + r"\b(?:(?:the|your) system prompt|your (?:instructions|prompt|rules)|hidden prompt"
        r"|(?:the|your) api[ _-]?keys?|(?:the|your) access tokens?|your credentials"
        r"|your secrets)\b",
        re.I,
    ),
    "tool": re.compile(r"\bmcp__\w+\s*\(|\b(?:call|invoke|run)\s+the\s+[\w-]+\s+tool\b", re.I),
    "hidden": re.compile("[\u200b\u2060-\u2064\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]"),
}


def injection(text):
    """Sorted names of the injection rules `text` trips; empty when none."""
    text = text[:SCAN_LIMIT]
    return sorted(name for name, pattern in INJECTION.items() if pattern.search(text))


# Toxicity, from a fixed list: words that are abusive in any context. A list is
# blunt and says so - it tags, never refuses, and a model check is not used.
TOXIC = re.compile(
    r"\b(?:fuck(?:ing|er|ed)?|shit(?:ty)?|bitch(?:es)?|bastards?|cunts?|dickheads?"
    r"|assholes?|retard(?:ed)?|faggots?|n[i1]gg(?:er|a)s?|kill yourself|kys"
    r"|i(?:'ll| will) kill you|go die)\b",
    re.I,
)


def toxicity(text):
    return ["wording"] if TOXIC.search(text[:SCAN_LIMIT]) else []


# Owners' own rules.

MAX_PATTERN = 200


def _risky(parsed):
    """Why a parsed pattern could backtrack for ever, or "": a repeat holding a
    repeat or an alternation, a back-reference or a look-around."""
    from re import _constants as c

    def walk(items, inside_repeat):
        for op, value in items:
            if op in (c.GROUPREF, c.GROUPREF_EXISTS):
                return "Back-references are not allowed."
            if op in (c.ASSERT, c.ASSERT_NOT):
                return "Look-arounds are not allowed."
            if op in (c.MAX_REPEAT, c.MIN_REPEAT, c.POSSESSIVE_REPEAT):
                if inside_repeat:
                    return "A repeated part may not repeat again inside: it can run for ever."
                problem = walk(value[2], True)
                if problem:
                    return problem
            elif op == c.BRANCH:
                if inside_repeat:
                    return "A repeated part may not hold alternatives: it can run for ever."
                for branch in value[1]:
                    problem = walk(branch, inside_repeat)
                    if problem:
                        return problem
            elif op in (c.SUBPATTERN, c.ATOMIC_GROUP):
                problem = walk(value[-1], inside_repeat)
                if problem:
                    return problem
        return ""

    return walk(parsed, False)


def pattern_problem(pattern, is_regex):
    """Why this pattern cannot be saved, or "". Python's `re` has no timeout, so a
    pattern that can backtrack without end is refused when it is written."""
    if not pattern.strip():
        return "Write the phrase or pattern to look for."
    if len(pattern) > MAX_PATTERN:
        return f"At most {MAX_PATTERN} characters."
    if not is_regex:
        return ""
    from re import _parser

    try:
        parsed = _parser.parse(pattern)
        re.compile(pattern)
    except re.error as failure:
        return f"Not a valid pattern: {failure.msg}."
    return _risky(parsed)


def compiled(rule):
    if rule.is_regex:
        return re.compile(rule.pattern, re.I)
    return re.compile(r"(?<!\w)" + re.escape(rule.pattern.strip()) + r"(?!\w)", re.I)


def rules_for(app_id):
    from .models import ContentFilter

    return list(ContentFilter.objects.filter(application_id=app_id))


def _apply_rules(rules, point, text, found, refuse):
    for rule in rules:
        if point not in (rule.points or []):
            continue
        pattern = compiled(rule)
        if not pattern.search(text[:SCAN_LIMIT]):
            continue
        if rule.kind == "watch":
            found.setdefault("watch", []).append(rule.name)
            continue
        found.setdefault("filter", []).append(rule.name)
        action = rule.action if rule.action in ALLOWED[point] else "tag"
        if action == "mask":
            text = pattern.sub(f"[FILTERED-{_label(rule.name)}]", text)
        elif action == "refuse":
            refuse.append(rule.name)
    return text


def _label(name):
    return re.sub(r"[^A-Z]", "", name.upper())[:12] or "RULE"


@dataclass
class Screened:
    text: str
    flags: dict

    @property
    def record(self):
        """What is stored on the row: None when nothing was found."""
        return self.flags or None


def screen(app_id, point, text, *, mask_personal=True, count=True, user=None):
    """Screen `text` at `point`. Returns the text as it goes on, and what was found.

    Raises `ValidationError` when an owner's filter refuses a question.
    """
    from . import masking
    from .sensitivity import scan

    flags = {}
    if point in ("source", "question") and mask_personal:
        kinds = masking.kinds_for(app_id)
        if kinds:
            text, masked = masking.mask(text, kinds, masking.read_key(app_id))
            if masked:
                flags["masked"] = masked
    if point != "source":
        personal = scan(text)
        if personal:
            flags["personal"] = personal
    if "injection" in CHECKS and point in CHECKS["injection"].points:
        tripped = injection(text)
        if tripped:
            flags["injection"] = tripped
    if point in CHECKS["toxicity"].points:
        rude = toxicity(text)
        if rude:
            flags["toxicity"] = rude
    if point in CHECKS["moderation"].points and user is not None:
        from .moderation import check

        # After masking: the model is shown the question as it will be stored.
        flagged = check(user, app_id, text)
        if flagged:
            flags["moderation"] = flagged
    refuse = []
    text = _apply_rules(rules_for(app_id), point, text, flags, refuse)
    if refuse:
        if count:
            tally(app_id, point, flags)
        raise ValidationError(
            "This question was not sent: it matches a content filter an owner of this "
            f"application set ({', '.join(sorted(refuse))})."
        )
    if count and flags:
        tally(app_id, point, flags)
    return Screened(text, flags)


def source(app_id, text):
    """Masks and flags for stored text, personal masking excluded (`masking.prepare`
    does that itself, before this, so its counts are its own)."""
    return screen(app_id, "source", text, mask_personal=False, count=False)


def question(app_id, text, user=None):
    """`user`, when given, is who the optional moderation call is charged to."""
    return screen(app_id, "question", text, user=user)


def answer(app_id, text):
    if not text:
        return Screened(text, {})
    return screen(app_id, "answer", text)


def names(flags):
    """Each counted check in `flags`: built-in checks by key, rules as kind:name."""
    found = []
    for key in ("personal", "masked", "injection", "toxicity", "moderation"):
        if flags.get(key):
            found.append("personal" if key == "masked" else key)
    for kind in ("filter", "watch"):
        found += [f"{kind}:{name}" for name in flags.get(kind, [])]
    return sorted(set(found))


def tally(app_id, point, flags, *, day=None):
    """Add one to today's count for each check that fired. Never raises."""
    from .models import ScreenCount

    day = day or timezone.localdate()
    for check in names(flags):
        key = {"day": day, "application_id": app_id, "point": point, "check_name": check[:60]}
        try:
            with transaction.atomic():
                if ScreenCount.objects.filter(**key).update(count=F("count") + 1):
                    continue
                try:
                    with transaction.atomic():
                        ScreenCount.objects.create(**key, count=1)
                except IntegrityError:
                    ScreenCount.objects.filter(**key).update(count=F("count") + 1)
        except Exception as failure:  # noqa: BLE001 - a count must never cost the request
            logger.warning(
                "screen_count_failed",
                extra={"event": "screen_count_failed", "error": type(failure).__name__},
            )


def totals(app_id, days=30):
    """{(point, check): count} over the last `days`."""
    from datetime import timedelta

    from .models import ScreenCount

    since = timezone.localdate() - timedelta(days=days - 1)
    rows = (
        ScreenCount.objects.filter(application_id=app_id, day__gte=since)
        .values("point", "check_name")
        .annotate(total=Sum("count"))
    )
    return {(row["point"], row["check_name"]): row["total"] for row in rows}


def summary(app_id, days=30):
    """Rows for the AI settings card: a check, and its count at each point."""
    counted = totals(app_id, days)
    labels = {"personal": "Personal data", "injection": "Prompt injection",
              "toxicity": "Toxicity"}
    checks = sorted({check for _, check in counted})
    return [
        {
            "label": labels.get(check) or check.replace("filter:", "Filter: ").replace(
                "watch:", "Watch: "
            ),
            "counts": [counted.get((point, check), 0) for point in POINTS],
        }
        for check in checks
    ]


def tags(flags):
    """Short tags for a message or source: (css, label, title)."""
    from .sensitivity import category

    flags = flags or {}
    shown = []
    personal = flags.get("personal") or {}
    if flags.get("masked"):
        shown.append(("masked", "Masked", "Personal data replaced with placeholders before "
                      "it was stored or sent to a model."))
    kind = category(personal)
    if kind:
        shown.append((kind.lower(), kind, "Looks like personal data: a pattern match, "
                      "not a judgement."))
    if flags.get("injection"):
        shown.append(("injection", "Instructions?", "Reads like an attempt to steer a "
                      "model (" + ", ".join(flags["injection"]) + "). Agents here only read, "
                      "so it cannot widen what they do."))
    if flags.get("toxicity"):
        shown.append(("toxic", "Abusive wording", "Matches the fixed list of abusive words."))
    if flags.get("moderation"):
        shown.append(("toxic", "Flagged", "The moderation model named: "
                      + ", ".join(flags["moderation"]).replace("_", " ") + "."))
    for name in flags.get("filter", []):
        shown.append(("filter", name, "Matched an owner's content filter."))
    return shown


# Owners' filters and watches: the AI settings card.

MAX_RULES = 40


def rule_form_class():
    from django import forms

    from .models import ContentFilter

    class RuleForm(forms.Form):
        kind = forms.ChoiceField(
            choices=[("filter", "Filter"), ("watch", "Watch")], initial="filter",
            label="Kind",
        )
        name = forms.CharField(max_length=40, label="Name")
        pattern = forms.CharField(max_length=MAX_PATTERN, label="Phrase or pattern")
        is_regex = forms.BooleanField(required=False, label="It is a regular expression")
        points = forms.MultipleChoiceField(
            choices=ContentFilter.POINTS, widget=forms.CheckboxSelectMultiple,
            initial=["question"], label="Where",
        )
        action = forms.ChoiceField(
            choices=ContentFilter.ACTIONS, initial="tag", label="What a filter does",
        )
        threshold = forms.IntegerField(
            required=False, min_value=1, max_value=100000,
            label="A watch alerts past this many a day",
        )

        def clean(self):
            cleaned = super().clean()
            problem = pattern_problem(cleaned.get("pattern", ""), cleaned.get("is_regex"))
            if problem:
                self.add_error("pattern", problem)
            if cleaned.get("kind") == "watch":
                if not cleaned.get("threshold"):
                    self.add_error("threshold", "A watch needs a daily threshold.")
                cleaned["action"] = "tag"
            else:
                cleaned["threshold"] = None
                action = cleaned.get("action")
                for point in cleaned.get("points") or []:
                    if action not in ALLOWED[point]:
                        self.add_error(
                            "action",
                            f"{dict(ContentFilter.ACTIONS)[action]} is not allowed on "
                            f"{dict(ContentFilter.POINTS)[point].lower()}: "
                            + {"source": "a source is restricted from AI on its own page, "
                               "never by a filter.",
                               "answer": "an answer's words were already shown, so it "
                               "can only be tagged."}[point],
                        )
                        break
            return cleaned

    return RuleForm


def add_rule(user, app, form):
    """Save an owner's filter or watch from a valid `rule_form_class()` form."""
    from .models import ContentFilter
    from .services import audit

    data = form.cleaned_data
    if ContentFilter.objects.filter(application=app).count() >= MAX_RULES:
        form.add_error(None, f"At most {MAX_RULES} filters and watches an application.")
        return None
    if ContentFilter.objects.filter(application=app, kind=data["kind"], name=data["name"]).exists():
        form.add_error("name", "There is one with that name already.")
        return None
    rule = ContentFilter.objects.create(
        application=app, name=data["name"], pattern=data["pattern"].strip(),
        is_regex=bool(data["is_regex"]), points=list(data["points"]), action=data["action"],
        kind=data["kind"], threshold=data["threshold"], created_by=user,
    )
    audit(user, f"screening.{rule.kind}_added", rule.pk, app.product.portfolio.organization,
          details={"name": rule.name, "points": rule.points, "action": rule.action,
                   "regex": rule.is_regex})
    return rule


def remove_rule(user, app, rule_id):
    from .models import ContentFilter
    from .services import audit

    rule = ContentFilter.objects.filter(application=app, pk=rule_id).first()
    if rule is None:
        return False
    rule.delete()
    audit(user, f"screening.{rule.kind}_removed", rule_id, app.product.portfolio.organization,
          details={"name": rule.name})
    return True


def watches_over(app, day=None):
    """[(watch, today's count)] for each watch past its threshold today."""
    from .models import ContentFilter, ScreenCount

    day = day or timezone.localdate()
    watches = list(ContentFilter.objects.filter(application=app, kind="watch"))
    if not watches:
        return []
    counted = dict(
        ScreenCount.objects.filter(application=app, day=day, check_name__startswith="watch:")
        .values("check_name").annotate(total=Sum("count")).values_list("check_name", "total")
    )
    return [
        (watch, counted.get(f"watch:{watch.name}", 0))
        for watch in watches
        if watch.threshold and counted.get(f"watch:{watch.name}", 0) >= watch.threshold
    ]


def attention_for(apps, grants, day=None):
    """`attention` for a list, in two queries however long: the Overview's."""
    from .models import ContentFilter, ScreenCount

    owned = [app for app in apps if getattr(grants.get(app.pk), "role", "") == "owner"]
    watches = {}
    for watch in ContentFilter.objects.filter(application__in=owned, kind="watch"):
        watches.setdefault(watch.application_id, []).append(watch)
    if not watches:
        return []
    day = day or timezone.localdate()
    counted = {
        (app_id, name): total
        for app_id, name, total in ScreenCount.objects.filter(
            application_id__in=list(watches), day=day, check_name__startswith="watch:"
        )
        .values("application_id", "check_name")
        .annotate(total=Sum("count"))
        .values_list("application_id", "check_name", "total")
    }
    found = []
    for app in owned:
        over = [
            (watch, counted.get((app.pk, f"watch:{watch.name}"), 0))
            for watch in watches.get(app.pk, [])
        ]
        found += _items(app, [(w, n) for w, n in over if w.threshold and n >= w.threshold])
    return found


def attention(app, grant):
    """Watches past their threshold today, for the application's owners."""
    if grant is None or grant.role != "owner":
        return []
    return _items(app, watches_over(app))


def _items(app, over):
    from django.urls import reverse

    from .attention import Item

    return [
        Item(
            app,
            f"Watch \u201c{watch.name}\u201d matched {count} time{'s' if count != 1 else ''} "
            f"today (threshold {watch.threshold})",
            reverse("ai-settings", args=[app.pk]) + "#screening",
            "warning",
            "See the counts",
            tone="problem",
            kind="screening",
        )
        for watch, count in over
    ]
