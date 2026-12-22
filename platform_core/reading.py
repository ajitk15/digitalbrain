"""Reading a source at the passage an answer quoted, and nothing else.

A citation used to open the source's management page: its checks, its type, its
capability, what rests on it, and the text in a box at the foot. Somebody asking
"does it really say that?" had to find the words again themselves. This draws the
title, how old it is, who may open it and the text, scrolled to the quoted passage
with the lines nearest the question marked. Everything else about the source is one
link away for whoever may change it, on the page it was always on.

**The passage never travels in an address.** The link names the answer and which of
its citations was pressed; the words are read from that answer here, and only for
the person who asked. What is marked is found in the source as it stands now, so a
source rewritten since says that it was rather than pointing at the wrong lines.
"""

import re
import uuid
from dataclasses import dataclass

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_GET

from . import attention, personal, presenting
from .models import ChatMessage, KnowledgeEntry
from .workbench import access

#: How much of a long source is drawn before and after the passage.
BEFORE, AFTER = 4000, 8000

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


@dataclass
class Block:
    """One paragraph, heading, list item or table of a source, and where it sits."""

    kind: str
    text: str
    start: int
    end: int
    #: Part of what the answer quoted.
    quoted: bool = False
    #: The part of it nearest the question.
    marked: bool = False

    @property
    def shown(self):
        """The text with its emphasis drawn. Escaped first: a source is never markup."""
        if self.kind in {"table", "code"}:
            return self.text
        safe = str(escape(self.text))
        safe = _BOLD.sub(r"<strong>\1</strong>", safe)
        return mark_safe(_CODE.sub(r"<code>\1</code>", safe))  # noqa: S308 - escaped above


def blocks(text):
    """A source's text as blocks, in order, each with its offsets in the original."""
    found, at, held, fence = [], 0, None, False

    def add(kind, line, start, end):
        nonlocal held
        if held is not None and held.kind == kind and kind in {"text", "table", "code"}:
            held.text += "\n" + line
            held.end = end
            return
        held = Block(kind, line, start, end)
        found.append(held)

    for raw in text.splitlines(keepends=True):
        line, start = raw.rstrip("\r\n"), at
        at += len(raw)
        bare = line.strip()
        if bare.startswith("```"):
            fence, held = not fence, None
        elif fence:
            add("code", line, start, at)
        elif not bare:
            held = None
        elif re.match(r"#{1,6}\s", bare):
            held = None
            add("heading", bare.lstrip("#").strip(" #"), start, at)
            held = None
        elif bare.startswith("|"):
            add("table", bare, start, at)
        elif _ITEM.match(line):
            held = None
            add("item", _ITEM.sub("", line).strip(), start, at)
        else:
            # A line under a list item is the rest of that item.
            if held is not None and held.kind == "item":
                held.text += " " + bare
                held.end = at
            else:
                add("text", bare, start, at)
    return found


def passage(content, excerpt):
    """(start, end) of a quoted passage in a source's text now, or None."""
    excerpt = (excerpt or "").strip()
    if not excerpt:
        return None
    at = content.find(excerpt)
    if at >= 0:
        return at, at + len(excerpt)
    # The same words over other line breaks: a table row quoted as one line.
    words = excerpt.split()
    if len(words) > 400:
        return None
    match = re.search(r"\s+".join(re.escape(word) for word in words), content)
    return (match.start(), match.end()) if match else None


def asked_about(request, app, entry):
    """(excerpt, question, answer) when the link names an answer of this person's that
    cites this source; (None, "", None) for anything else, which opens it at its start."""
    try:
        message = ChatMessage.objects.get(
            pk=uuid.UUID(request.GET.get("from", "")),
            application=app,
            user=request.user,
            role="assistant",
        )
        citation = message.citations[int(request.GET.get("cite", "")) - 1]
    except (ValueError, IndexError, TypeError, ChatMessage.DoesNotExist):
        return None, "", None
    if citation.get("id") != str(entry.pk):
        return None, "", None
    question = (
        ChatMessage.objects.filter(
            conversation=message.conversation, role="user", sequence__lt=message.sequence
        )
        .order_by("-sequence")
        .values_list("body", flat=True)
        .first()
    )
    return citation.get("excerpt", ""), question or "", message


def line_asked(request, content):
    """(start, end) of the line the Map names, `?line=12`. Counted from one."""
    asked = request.GET.get("line", "")
    if not asked.isdecimal() or len(asked) > 7:
        return None
    lines = content.splitlines(keepends=True)
    number = int(asked)
    if not 1 <= number <= len(lines):
        return None
    start = sum(len(line) for line in lines[: number - 1])
    return start, start + len(lines[number - 1].rstrip("\r\n"))


def words_sought(request, content):
    """(start, end) of the first place the words a list was searched for are, `?q=`."""
    sought = request.GET.get("q", "").strip()[:200]
    at = content.casefold().find(sought.casefold()) if sought else -1
    # Folding can lengthen a letter ("ß"), and then the places no longer agree.
    if at < 0 or content[at : at + len(sought)].casefold() != sought.casefold():
        return None
    return at, at + len(sought)


def mark(found, span, question):
    """Say which blocks were quoted, and which of those is nearest the question."""
    from .ranking import query_terms, terms

    quoted = [block for block in found if block.start < span[1] and block.end > span[0]]
    for block in quoted:
        block.quoted = True
    wanted = set(query_terms(question))
    body = [block for block in quoted if block.kind != "heading"] or quoted
    if body:
        max(body, key=lambda block: len(wanted & set(terms(block.text)))).marked = True


@login_required
@require_GET
def source_read(request, pk, entry_id):
    app, grant = access(request.user, pk, "knowledge")
    # Not found, like the source's own page: a source its system closed to this
    # person, or one archived since the answer, is not named here either.
    entry = get_object_or_404(
        KnowledgeEntry.objects.visible_to(request.user).select_related("document"),
        pk=entry_id, application=app, active=True,
    )
    excerpt, question, answer = asked_about(request, app, entry)
    span = passage(entry.content, excerpt) or (
        line_asked(request, entry.content) if excerpt is None else None
    )
    sought = None if span or excerpt is not None else words_sought(request, entry.content)
    span = span or sought
    found = blocks(entry.content)
    if span:
        mark(found, span, question)
    start, end = span or (0, 0)
    drawn = [block for block in found if block.end > start - BEFORE and block.start < end + AFTER]
    personal.source_opened(request.user, app)
    if answer is not None and span is not None:
        # Checking an answer is opening what it quoted, not any source from anywhere.
        presenting.note(request, "source")
    from .source_library import entry_origin

    return render(
        request,
        "source_read.html",
        {
            "application": app,
            "grant": grant,
            "entry": entry,
            "title": entry.document.name if entry.document else entry.title,
            "origin": (
                entry.document.get_origin_display()
                if entry.document
                else entry_origin(app, entry)["label"]
            ),
            "answer": answer,
            "from_map": answer is None and span is not None and sought is None,
            # What the Library was searched for, so Close goes back to that list.
            "sought": request.GET.get("q", "").strip()[:200] if sought else "",
            "searched": request.GET.get("q", "").strip()[:200],
            "blocks": drawn,
            "passage": span,
            # The answer quoted something that is not here any more.
            "moved": excerpt is not None and span is None,
            "cut_before": bool(drawn and found and drawn[0] is not found[0]),
            "cut_after": bool(drawn and found and drawn[-1] is not found[-1]),
            "limited": entry.access_principals is not None,
            "can_manage": attention.writes(grant) and not presenting.active(request),
        },
    )
