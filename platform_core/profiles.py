"""Agent profiles: an owner's named variant of chat's agent.

The reference architecture lets a team define its own agents. Here an owner
may name a **profile** of chat's own agent (`AgentProfile`, AI settings →
Agent profiles): a name, instructions of their own, and a **subset** of the
tools chat's agent is already given (`registry.for_scope` for `chat`). A person
picks one when starting a conversation (`ChatConversation.profile`).

What a profile cannot change is everything else: it runs through `run_agent`
like every agent, under chat's purpose, rule, budget, receipts and citation
checks; its tools can only narrow (`ToolScope.allowed`), never add; its
instructions are given to the model as the owner's, framed beside the question
(`framed`), so chat's own prompt, numbering and checks are untouched. A profile
whose tools are all gone answers with none - from the evidence, as one turn does.
"""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

MAX_PROFILES = 12
MAX_INSTRUCTIONS = 2000


def chat_tools():
    """The tools chat's agent is given, by name: what a profile may choose from."""
    from .agent_runtime.registry import TOOLS

    return [name for name, spec in TOOLS.items() if "chat" in spec.purposes]


def framed(profile, question):
    """The question as the model reads it under this profile."""
    if profile is None or not profile.instructions.strip():
        return question
    return (
        f'An owner of this application set these instructions for the agent "{profile.name}". '
        "Follow them where they do not conflict with answering only from the evidence and "
        f"citing it:\n{profile.instructions.strip()}\n\nQuestion: {question}"
    )


def allowed(profile):
    """The tool names a run under this profile may use, or None for chat's own."""
    if profile is None:
        return None
    return frozenset(name for name in profile.tools if name in chat_tools())


def for_application(app):
    from .models import AgentProfile

    return list(AgentProfile.objects.filter(application=app).order_by("name"))


def chosen(app, value):
    """The profile a form names, or None: an id of another application's is none."""
    import uuid

    from .models import AgentProfile

    try:
        identity = uuid.UUID(str(value or ""))
    except ValueError:
        return None
    return AgentProfile.objects.filter(application=app, pk=identity).first()


def add(user, app, name, instructions, tools):
    from .models import AgentProfile
    from .sensitivity import scan
    from .services import audit

    name = (name or "").strip()[:60]
    instructions = (instructions or "").strip()
    if not name:
        raise ValidationError("Name the profile.")
    if len(instructions) > MAX_INSTRUCTIONS:
        raise ValidationError(f"Instructions are at most {MAX_INSTRUCTIONS} characters.")
    if scan(instructions):
        raise ValidationError("The instructions hold what looks like personal data.")
    unknown = set(tools) - set(chat_tools())
    if unknown:
        raise ValidationError("A profile may use only the tools chat's agent is given.")
    if AgentProfile.objects.filter(application=app).count() >= MAX_PROFILES:
        raise ValidationError(f"An application has at most {MAX_PROFILES} profiles.")
    try:
        with transaction.atomic():
            profile = AgentProfile.objects.create(
                application=app, name=name, instructions=instructions,
                tools=sorted(set(tools)), created_by=user,
            )
    except IntegrityError:
        raise ValidationError("A profile with that name already exists.") from None
    audit(user, "agent_profile.added", profile.pk, app.product.portfolio.organization,
          details={"tools": profile.tools, "instructions_characters": len(instructions)})
    return profile


def remove(user, app, profile_id):
    from .services import audit

    profile = chosen(app, profile_id)
    if profile is None:
        raise ValidationError("No such profile.")
    profile.delete()
    audit(user, "agent_profile.removed", profile_id, app.product.portfolio.organization)
