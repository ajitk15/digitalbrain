"""Small safe presentation subset: source/provider HTML is always escaped."""

import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()


#: An answer's [n] or [2,3] citation markers.
CITATION = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]")


def citation(match):
    """Each number a small badge: text, never a link.

    `data-cite` lets chat.js light up the matching source; without it the badge
    still reads as the number it always was.
    """
    return "".join(
        f'<sup class="cite" data-cite="{number}"><span class="sr-only">source </span>'
        f"{number}</sup>"
        for number in re.findall(r"\d+", match.group(1))
    )


#: **bold**, and *emphasis* hugging its words - so "2 * 3 * 4" stays arithmetic.
STRONG = re.compile(r"\*\*([^*]+)\*\*")
EMPHASIS = re.compile(r"(?<![*\w])\*(?![\s*])([^*\n]*?[^\s*])\*(?![*\w])")


def prose(part):
    """Citations and emphasis, for text outside a code span."""
    part = CITATION.sub(citation, part)
    part = STRONG.sub(r"<strong>\1</strong>", part)
    # User stories are written "*As* a nurse *I want*": shown raw, the asterisks
    # read as noise in every excerpt quoted from one.
    return EMPHASIS.sub(r"<em>\1</em>", part)


@register.filter
def inline(value):
    value = str(escape(value))
    # Code spans first, and markup only outside them: `items[1]` and `a*b*c` are code.
    parts = re.split(r"(`[^`]+`)", value)
    return "".join(
        f"<code>{part[1:-1]}</code>" if index % 2 else prose(part)
        for index, part in enumerate(parts)
    )


@register.filter
def chat_text(value):
    blocks = []
    paragraph = []
    code = []
    in_code = False
    in_quote = False
    list_kind = None

    def flush():
        if paragraph:
            blocks.append("<p>" + "<br>".join(inline(line) for line in paragraph) + "</p>")
            paragraph.clear()

    lines = str(value).splitlines()
    skip_until = 0
    for index, line in enumerate(lines):
        if index < skip_until:
            continue
        if (
            not in_code
            and "|" in line
            and index + 1 < len(lines)
            and re.fullmatch(r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*", lines[index + 1])
        ):
            flush()
            if list_kind:
                blocks.append(f"</{list_kind}>")
                list_kind = None

            def cells(row):
                return row.strip().strip("|").split("|")

            blocks.append('<div class="chat-table"><table><thead><tr>')
            blocks.extend("<th>" + inline(cell.strip()) + "</th>" for cell in cells(line))
            blocks.append("</tr></thead><tbody>")
            skip_until = index + 2
            while (
                skip_until < len(lines) and "|" in lines[skip_until] and lines[skip_until].strip()
            ):
                blocks.append("<tr>")
                blocks.extend(
                    "<td>" + inline(cell.strip()) + "</td>" for cell in cells(lines[skip_until])
                )
                blocks.append("</tr>")
                skip_until += 1
            blocks.append("</tbody></table></div>")
            continue
        if line.strip().startswith("```"):
            flush()
            if list_kind:
                blocks.append(f"</{list_kind}>")
                list_kind = None
            if in_code:
                blocks.append("<pre><code>" + str(escape("\n".join(code))) + "</code></pre>")
                code = []
            in_code = not in_code
            continue
        if in_code:
            code.append(line)
            continue
        quote = re.match(r"^\s*> ?(.*)", line)
        if quote and not in_code:
            if list_kind:
                blocks.append(f"</{list_kind}>")
                list_kind = None
            flush()
            if not in_quote:
                blocks.append('<blockquote class="chat-note">')
                in_quote = True
            blocks.append("<p>" + inline(quote[1]) + "</p>")
            continue
        if in_quote:
            blocks.append("</blockquote>")
            in_quote = False
        item = re.match(r"^\s*(?:[-*] |\d+\. )(.*)", line)
        kind = "ol" if re.match(r"^\s*\d+\. ", line) else "ul"
        if list_kind and (not item or kind != list_kind):
            blocks.append(f"</{list_kind}>")
            list_kind = None
        if item:
            flush()
            if not list_kind:
                blocks.append(f"<{kind}>")
                list_kind = kind
            blocks.append("<li>" + inline(item[1]) + "</li>")
        elif not line.strip():
            flush()
        elif re.match(r"^#{1,6} ", line):
            flush()
            # h1/h2 both become h3: the page already owns h1 and h2, so an answer
            # must not outrank its own container.
            depth = len(line) - len(line.lstrip("#"))
            tag = "h3" if depth <= 2 else ("h4" if depth == 3 else "h5")
            blocks.append(f"<{tag}>" + inline(re.sub(r"^#{1,6} ", "", line)) + f"</{tag}>")
        else:
            paragraph.append(line)
    flush()
    if in_quote:
        blocks.append("</blockquote>")
    if list_kind:
        blocks.append(f"</{list_kind}>")
    if in_code:
        blocks.append("<pre><code>" + str(escape("\n".join(code))) + "</code></pre>")
    return mark_safe("".join(blocks))


@register.filter
def source_chips(citations, body=None):
    """Group verified citations by source document, the cited ones first.

    One document cited five times is one chip carrying [1,2,3,4,5], not five
    identical rows. The numbers are the inline [n] markers in the answer, so the
    grouping never breaks the link between a claim and its evidence.

    Given the answer's text, a chip is `cited` when the answer actually points
    at one of its numbers. Retrieval hands the model more sources than it uses,
    and listing all of them at the same weight made eight sources look like the
    basis of a two-line answer that rested on two. An answer with no markers at
    all - source excerpts, a graph answer - has every chip cited, since there is
    nothing to tell them apart by.

    The digest is deliberately dropped: it is a server-side integrity token used
    to verify a citation against its source, and has no business in the browser.
    """
    chips = {}
    for index, citation_row in enumerate(citations or [], 1):
        key = citation_row.get("id")
        chip = chips.setdefault(
            key,
            {
                "id": key,
                "title": citation_row.get("title", ""),
                "graph_version": citation_row.get("graph_version"),
                # How old it is and whether it still stands (`date_sources`).
                "as_of": citation_row.get("as_of"),
                "stands": citation_row.get("stands", ""),
                "numbers": [],
                "excerpts": [],
            },
        )
        chip["numbers"].append(index)
        chip["excerpts"].append({"number": index, "text": citation_row.get("excerpt", "")})
    marked = {
        int(number)
        for group in CITATION.findall(str(body or ""))
        for number in re.findall(r"\d+", group)
    }
    rows = list(chips.values())
    for chip in rows:
        chip["cited"] = not marked or bool(marked & set(chip["numbers"]))
    return sorted(rows, key=lambda chip: not chip["cited"])


@register.filter
def source_groups(citations, body=None):
    """The chips split for the page: what the answer cites, and the rest."""
    chips = source_chips(citations, body)
    return {
        "cited": [chip for chip in chips if chip["cited"]],
        "more": [chip for chip in chips if not chip["cited"]],
    }


@register.filter
def screen_tags(flags):
    """(css, label, title) for each thing `screening` flagged on a message or source."""
    from ..screening import tags

    return tags(flags)
