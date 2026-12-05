# ruff: noqa: E501 - SVG path data is one token; wrapping it only makes it unreadable.
"""`{% source_logo system %}`: the small logo of the system a record came from.

`system` is a `source_systems.System` (or None, which draws nothing). Each logo
is named by its system's key and carries the system's name for assistive
technology and as a tooltip, since the logo itself is the only thing saying it.

Jira, GitHub, Ansible (AWX) and Rundeck are their published marks, taken from
Simple Icons (CC0). ServiceNow, SharePoint and Azure have no such published
mark there, so they are drawn as a tile in the brand's colour rather than a
copy of the logo. Records not from a connector use the platform's own icons.
Colours live in the stylesheet (`.source-<key>`): the CSP allows no style here.
"""

from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from .icons import ICONS

register = template.Library()

#: Filled marks, coloured by `currentColor`.
MARKS = {
    "jira": '<path d="M11.571 11.513H0a5.218 5.218 0 0 0 5.232 5.215h2.13v2.057A5.215 5.215 0 0 0 12.575 24V12.518a1.005 1.005 0 0 0-1.005-1.005zm5.723-5.756H5.736a5.215 5.215 0 0 0 5.215 5.214h2.129v2.058a5.218 5.218 0 0 0 5.215 5.214V6.758a1.001 1.001 0 0 0-1.001-1.001zM23.013 0H11.455a5.215 5.215 0 0 0 5.215 5.215h2.129v2.057A5.215 5.215 0 0 0 24 12.483V1.005A1.001 1.001 0 0 0 23.013 0Z"/>',
    "awx": '<path d="M10.617 11.473l4.686 3.695-3.102-7.662zM12 0C5.371 0 0 5.371 0 12s5.371 12 12 12 12-5.371 12-12S18.629 0 12 0zm5.797 17.305c-.011.471-.403.842-.875.83-.236 0-.416-.09-.664-.293l-6.19-5-2.079 5.203H6.191L11.438 5.44c.124-.314.427-.52.764-.506.326-.014.63.189.742.506l4.774 11.494c.045.111.08.234.08.348-.001.009-.001.009-.001.023z"/>',
    "rundeck": '<path d="M19.35 4.8 16.325 0H.115L3.14 4.8h16.21zM.115 24h16.21l3.025-4.8H3.14L.115 24zM6.163 9.6h16.21l1.512 2.4-1.512 2.4H6.163L7.675 12 6.163 9.6z"/>',
    "github": ICONS["github"],
    # Tiles in the brand's colour, the tile and its glyph coloured by the stylesheet.
    "servicenow": '<rect class="logo-tile" width="24" height="24" rx="5"/><circle class="logo-glyph-stroke" cx="12" cy="12.5" r="5.5" fill="none" stroke-width="3"/>',
    "sharepoint": '<rect class="logo-tile" width="24" height="24" rx="5"/><text class="logo-glyph" x="12" y="17.5" text-anchor="middle" font-size="15" font-weight="700">S</text>',
    "azure_automation": '<rect class="logo-tile" width="24" height="24" rx="5"/><text class="logo-glyph" x="12" y="17.5" text-anchor="middle" font-size="15" font-weight="700">A</text>',
}

#: Records not from a connector: the platform's own stroked icons.
OWN = {
    "automation_list": "wrench",
    "upload": "document",
    "folder": "folder",
    "link": "external",
    "learned": "knowledge",
    "code": "code",
    "manual": "application",
}


@register.simple_tag
def source_logo(system, size=14):
    if not system:
        return ""
    if system.key in MARKS:
        drawing = format_html(
            '<svg xmlns="http://www.w3.org/2000/svg" width="{}" height="{}" viewBox="0 0 24 24" '
            'fill="currentColor" aria-hidden="true">{}</svg>',
            size,
            size,
            mark_safe(MARKS[system.key]),  # noqa: S308 - literals above, never user input
        )
    else:
        drawing = format_html(
            '<svg xmlns="http://www.w3.org/2000/svg" width="{}" height="{}" viewBox="0 0 24 24" '
            'fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true">{}</svg>',
            size,
            size,
            mark_safe(ICONS[OWN[system.key]]),  # noqa: S308 - literals from the registry
        )
    return format_html(
        '<span class="source-logo source-{}" role="img" aria-label="From {}" title="From {}">{}</span>',
        system.key,
        system.label,
        system.label,
        drawing,
    )
