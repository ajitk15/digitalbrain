"""Where agents are, on the screens they serve. See `platform_core/agent_catalog.py`.

`{% agent_badge application "code-review" %}` sits beside the control that starts an
agent and says whether its next run will be one. `{% agent_tag application
"code-review" calls %}` sits on what an agent made - an answer, a draft, a finding,
a Code Factory step, a triage run - when it made `calls` tool calls to make it, and
renders nothing otherwise: a single call to the model is not an agent at work.
Both open that agent's page as a popup (`data-modal`). `agent_badge_for` (AI
settings, by task) and `agent_badges_for_feature` (Features, by switch) find the
agent for a row that names it another way."""

from django import template
from django.template.loader import render_to_string

from ..agent_catalog import by_purpose, for_feature, get, status

register = template.Library()


#: Which state a mixed badge borrows its colour from: the most hopeful one.
MIXED_ORDER = ("on", "one-call", "blocked", "off")


@register.simple_tag
def agent_badge(application, key, *more, calls=0):
    """One badge for one agent, or one for several that start from the same place.

    Two agents under one control used to be two identical "Agent · On" chips side
    by side - Code Factory's gap analysis and its own agent, on its heading, its AI
    settings task and its feature. Several are one "Agents" badge that opens the
    agents index narrowed to them, from which each opens its own page.

    `calls`, for one agent, is what the result beside it took: shown inside the
    badge, where a second "Agent · N steps" chip used to sit next to it.
    """
    from django.urls import reverse
    from django.utils.http import urlencode

    agents = []
    for name in (key, *more):
        agent = get(name)
        if agent is None:
            raise template.TemplateSyntaxError(f"No agent named {name!r}.")
        if agent not in agents:
            agents.append(agent)
    states = [(agent, *status(agent, application)) for agent in agents]
    if len(states) == 1:
        agent, state, label, detail = states[0]
        href = reverse("agent", args=[application.pk, agent.key])
        steps = steps_of(calls)
        title = f"{agent.name}: {detail}"
        if steps:
            title += (f" The result here took {steps} tool call{'s' if steps != 1 else ''}"
                      " to read what it needed.")
        return render_to_string(
            "_agent_badge.html",
            {"href": href, "word": "Agent", "state": state, "label": label,
             "title": title, "steps": steps},
        )
    labels = {label for _, _, label, _ in states}
    if len(labels) == 1:
        state, label = states[0][1], states[0][2]
    else:
        state = min((s for _, s, _, _ in states), key=MIXED_ORDER.index)
        label = "Mixed"
    href = reverse("agents", args=[application.pk]) + "?" + urlencode(
        [("agent", agent.key) for agent in agents]
    )
    return render_to_string(
        "_agent_badge.html",
        {"href": href, "word": "Agents", "state": state, "label": label,
         "title": " ".join(f"{agent.name}: {lab}. {detail}" for agent, _, lab, detail in states)},
    )


def steps_of(calls):
    """A count of tool calls, or 0: `calls` is a count or a row carrying
    `agent_calls`, and anything else - None, "", a bool - is none."""
    if not isinstance(calls, int):
        calls = getattr(calls, "agent_calls", 0)
    if not isinstance(calls, int) or isinstance(calls, bool) or calls <= 0:
        return 0
    return calls


@register.simple_tag
def agent_tag(application, key, calls, link=True):
    """`calls` is a count, or a row carrying `agent_calls` (set by its list view
    in one query). `link=False` inside a row that is itself a link."""
    agent = get(key)
    if agent is None:
        raise template.TemplateSyntaxError(f"No agent named {key!r}.")
    calls = steps_of(calls)
    if not calls:
        return ""
    return render_to_string(
        "_agent_tag.html",
        {"application": application, "agent": agent, "calls": calls, "link": link},
    )


@register.simple_tag
def agent_badge_for(application, purpose):
    """One badge for the agents that run under an AI settings task, or nothing."""
    keys = [agent.key for agent in by_purpose(purpose)]
    return agent_badge(application, *keys) if keys else ""


@register.simple_tag
def agent_badges_for_feature(application, feature):
    """One badge for the agents a feature runs - on Features, beside its switch."""
    keys = [agent.key for agent in for_feature(feature)]
    return agent_badge(application, *keys) if keys else ""
