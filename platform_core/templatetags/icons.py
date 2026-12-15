# ruff: noqa: E501 - SVG path data is one token; wrapping it only makes it unreadable.
"""One icon set, named rather than pasted.

Icons were previously written as full inline SVG at every call site, which made
a nav entry twenty lines long and meant the same glyph existed in several
slightly different forms. `{% icon "graph" %}` renders from the registry below.

Two rules the call sites depend on:

* An unknown name raises rather than rendering nothing. A silently missing icon
  is the kind of thing nobody notices until a screenshot; a template error is
  found by the first test that renders the page.
* The icon goes BEFORE its label inside a link, so `<a>...>Label</a>` still
  holds and the navigation assertions that pin those strings keep working.
"""

from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()

#: Stroked 24x24 paths, so every icon shares one visual weight.
ICONS = {
    # Navigation and structure
    "graph": '<path d="M4 5a2 2 0 0 1 2-2h13v18H6a2 2 0 0 1-2-2z"/><path d="M9 8h6"/><path d="M9 12h4"/>',
    "chat": '<path d="M20 14a2 2 0 0 1-2 2H8l-4 4V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z"/>',
    "code": '<path d="m9 8-4 4 4 4"/><path d="m15 8 4 4-4 4"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.9 14.3a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-2.7 1.1v.2a2 2 0 1 1-4 0v-.1a1.6 1.6 0 0 0-2.8-1.1l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0-1.1-2.7h-.2a2 2 0 1 1 0-4h.1a1.6 1.6 0 0 0 1.1-2.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3h.1a1.6 1.6 0 0 0 1-1.5v-.2a2 2 0 1 1 4 0v.1a1.6 1.6 0 0 0 2.7 1.1l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0 1.1 2.7h.2a2 2 0 1 1 0 4h-.1a1.6 1.6 0 0 0-1.5 1z"/>',
    "overview": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    "organization": '<path d="M3 21h18"/><path d="M5 21V7l7-4 7 4v14"/><path d="M10 21v-5h4v5"/>',
    "application": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18"/>',
    "audit": '<path d="M14 3v5h5"/><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9l5 5v11a2 2 0 0 1-2 2z"/><path d="M9 13h6"/><path d="M9 17h4"/>',
    # One glyph per part of the product, so no two menu entries look alike:
    # Knowledge is what an application has read, Code Graph its code's
    # structure, ServiceOps the running service. The warning triangle is kept
    # for warnings; it used to stand for ServiceOps as well.
    "knowledge": '<path d="M2 5.5A1.5 1.5 0 0 1 3.5 4H9a3 3 0 0 1 3 3v13a2 2 0 0 0-2-2H3.5A1.5 1.5 0 0 1 2 16.5z"/><path d="M22 5.5A1.5 1.5 0 0 0 20.5 4H15a3 3 0 0 0-3 3v13a2 2 0 0 1 2-2h6.5a1.5 1.5 0 0 0 1.5-1.5z"/>',
    "code-graph": '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="8" r="2"/><path d="M6 7v10"/><path d="M18 10a6 6 0 0 1-6 6H8"/>',
    "network": '<circle cx="12" cy="5" r="2.2"/><circle cx="5" cy="18" r="2.2"/><circle cx="19" cy="18" r="2.2"/><path d="m10.9 6.9-4.8 9.2"/><path d="m13.1 6.9 4.8 9.2"/><path d="M7.2 18h9.6"/>',
    "pulse": '<path d="M3 12h4l2.5-6 5 12L17 12h4"/>',
    # Settings sections
    "sliders": '<path d="M4 6h11"/><path d="M19 6h1"/><circle cx="17" cy="6" r="2"/><path d="M4 18h1"/><path d="M9 18h11"/><circle cx="7" cy="18" r="2"/>',
    "cost": '<circle cx="12" cy="12" r="9"/><path d="M12 7v10"/><path d="M14.5 9.5A2.5 2.5 0 0 0 12 8c-1.4 0-2.5.9-2.5 2s1.1 2 2.5 2 2.5.9 2.5 2-1.1 2-2.5 2a2.5 2.5 0 0 1-2.5-1.5"/>',
    "plug": '<path d="M9 2v6"/><path d="M15 2v6"/><path d="M6 8h12v3a6 6 0 0 1-12 0z"/><path d="M12 17v5"/>',
    "people": '<circle cx="9" cy="8" r="3"/><path d="M3 20a6 6 0 0 1 12 0"/><path d="M16 5.5a3 3 0 0 1 0 5"/><path d="M18 20a6 6 0 0 0-3-5"/>',
    "toggle": '<rect x="2" y="7" width="20" height="10" rx="5"/><circle cx="16" cy="12" r="3"/>',
    "history": '<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/><path d="M12 8v4l3 2"/>',
    "key": '<circle cx="8" cy="15" r="4"/><path d="m10.8 12.2 8-8"/><path d="m17 5 2.5 2.5"/><path d="m14.5 7.5 2.5 2.5"/>',
    # Actions
    "upload": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 9 5-5 5 5"/><path d="M12 4v12"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 11 5 5 5-5"/><path d="M12 16V4"/>',
    "agent": '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V5"/><circle cx="12" cy="3.5" r="1.5"/><path d="M9 13v1"/><path d="M15 13v1"/><path d="M9.5 17h5"/>',
    "pin": '<path d="M12 17v5"/><path d="M8 3h8l-1 7 3 3v2H6v-2l3-3z"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "trash": '<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/>',
    "refresh": '<path d="M21 12a9 9 0 1 1-3-6.7"/><path d="M21 3v6h-6"/>',
    "save": '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><path d="M17 21v-8H7v8"/><path d="M7 3v5h8"/>',
    "play": '<path d="M7 5v14l11-7z"/>',
    # Plan a change: a fix, which the code brackets used for Code Factory's
    # own tab did not say on a button.
    "wrench": '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.8-3.8a6 6 0 0 1-7.9 7.9l-6.9 6.9a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9z"/>',
    "send": '<path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4z"/>',
    "publish": '<path d="M12 19V5"/><path d="m5 12 7-7 7 7"/>',
    "external": '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M21 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5"/>',
    "arrow-right": '<path d="M5 12h13"/><path d="m12 5 7 7-7 7"/>',
    "arrow-left": '<path d="M19 12H6"/><path d="m12 19-7-7 7-7"/>',
    "arrow-up": '<path d="M12 19V6"/><path d="m5 12 7-7 7 7"/>',
    "arrow-down": '<path d="M12 5v13"/><path d="m19 12-7 7-7-7"/>',
    # A column that can be sorted but is not: both ways, drawn faint.
    "arrows-up-down": '<path d="m21 16-4 4-4-4"/><path d="M17 20V4"/><path d="m3 8 4-4 4 4"/><path d="M7 4v16"/>',
    # Status. "check" and "cross" are the bare glyphs, with no circle of their
    # own, for painting white inside a filled badge; "success" and "error" are
    # the standalone stroked versions that sit beside a label.
    "check": '<path d="m5 12.5 4.5 4.5L19 7"/>',
    "cross": '<path d="M6 6 18 18"/><path d="M18 6 6 18"/>',
    "minus": '<path d="M6 12h12"/>',
    "success": '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.5 2.5 4.5-5"/>',
    "error": '<circle cx="12" cy="12" r="9"/><path d="M12 7v6"/><path d="M12 16.5v.5"/>',
    "warning": '<path d="M10.3 3.9 2.5 17.2A2 2 0 0 0 4.2 20h15.6a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4"/><path d="M12 16.5v.5"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 7.5v.5"/>',
    "empty": '<path d="M3 7l9-4 9 4v10l-9 4-9-4z"/><path d="m3 7 9 4 9-4"/><path d="M12 11v10"/>',
    "lock": '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    # Connector systems. GitHub's own mark is a filled path; Jira and ServiceNow
    # get marks that describe what they are - an issue board and a service
    # platform - rather than approximations of trademarks drawn from memory.
    "github": '<path d="M12 2a10 10 0 0 0-3.2 19.5c.5.1.7-.2.7-.5v-1.8c-2.8.6-3.4-1.3-3.4-1.3-.5-1.2-1.1-1.5-1.1-1.5-.9-.6.1-.6.1-.6 1 .1 1.5 1 1.5 1 .9 1.5 2.3 1.1 2.9.8.1-.6.3-1.1.6-1.3-2.2-.3-4.6-1.1-4.6-5 0-1.1.4-2 1-2.7-.1-.3-.4-1.3.1-2.7 0 0 .8-.3 2.7 1a9.4 9.4 0 0 1 5 0c1.9-1.3 2.7-1 2.7-1 .5 1.4.2 2.4.1 2.7.6.7 1 1.6 1 2.7 0 3.9-2.4 4.7-4.6 5 .3.3.7 1 .7 2v3c0 .3.2.6.7.5A10 10 0 0 0 12 2z"/>',
    "jira": '<rect x="3" y="4" width="18" height="16" rx="2"/><rect x="6.5" y="7.5" width="4" height="5" rx="1"/><rect x="13.5" y="7.5" width="4" height="8" rx="1"/>',
    "servicenow": '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01"/><path d="M7 16.5h.01"/><path d="M11 7.5h3"/><path d="M11 16.5h3"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "document": '<path d="M14 3v5h5"/><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9l5 5v11a2 2 0 0 1-2 2z"/>',
}

#: Which icon announces each Django message level.
MESSAGE_ICONS = {
    "success": "success",
    "error": "error",
    "warning": "warning",
    "info": "info",
    "debug": "info",
}


#: Icons drawn as solid shapes rather than strokes. A brand mark is a filled
#: path; rendering it stroked produces an outline of the silhouette.
FILLED = {"github"}


@register.simple_tag
def icon(name, size=15):
    """One registry icon, decorative by default.

    Icons here always sit beside their own text label, so they are hidden from
    assistive technology rather than being given a duplicate name to read out.
    """
    try:
        paths = ICONS[name]
    except KeyError:
        raise template.TemplateSyntaxError(
            f"Unknown icon {name!r}. Add it to platform_core/templatetags/icons.py."
        ) from None
    if name in FILLED:
        style = 'fill="currentColor" stroke="none"'
    else:
        style = (
            'fill="none" stroke="currentColor" stroke-width="1.7" '
            'stroke-linecap="round" stroke-linejoin="round"'
        )
    return format_html(
        '<svg xmlns="http://www.w3.org/2000/svg" width="{}" height="{}" viewBox="0 0 24 24" '
        '{} aria-hidden="true">{}</svg>',
        size,
        size,
        mark_safe(style),  # noqa: S308 - one of the two literals above
        mark_safe(paths),  # noqa: S308 - literals from the registry above, never user input
    )


@register.simple_tag
def message_icon(tags):
    """The icon for a Django message's level, defaulting to informational."""
    for tag in (tags or "").split():
        if tag in MESSAGE_ICONS:
            return icon(MESSAGE_ICONS[tag])
    return icon("info")
