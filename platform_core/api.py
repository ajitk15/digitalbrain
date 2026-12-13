"""Machine-facing graph retrieval: a REST endpoint and an MCP server.

Both surfaces answer the same question - "what does the published graph say about
this?" - and both return the same verified evidence chat would use. Neither calls
a model, so a caller cannot spend the application's provider budget through them.
The chat endpoint in `utility/api_chat.py` does call one, which is why it is the only
API surface behind an opt-in feature switch; these two stay free.

Authorization is the browser's, not a parallel one: the bearer token names a user
and an application, and `access` then runs the same checks a session request runs.
A revoked grant or a disabled feature switch closes these endpoints immediately.

Versions are first class. A request may pin `version`; without one the latest
*published* revision answers, never a draft, and every response states which
version produced it so a caller can pin it deliberately afterwards.
"""

import json
import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from . import mcp_tools, usage_surface
from .api_auth import ApiError, authenticate
from .models import TriageRun
from .serviceops_triage import brief_payload
from .services import audit
from .workbench import access

MAX_QUESTION = 500
PROTOCOL_VERSION = "2025-06-18"

TOOLS = [
    {
        "name": "search_knowledge_graph",
        "description": (
            "Search an application's published knowledge graph. Returns relationships "
            "that match the question, each with the source document and the exact quoted "
            "evidence supporting it. Every result is verified against the live source at "
            "request time, so a relationship whose evidence has changed is not returned."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "What to look for, in natural language.",
                },
                "version": {
                    "type": "integer",
                    "description": (
                        "Graph version to answer from. Omit for the latest published "
                        "version. Pin this for reproducible results."
                    ),
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "triage_brief",
        "description": (
            "Read a saved ServiceOps triage brief with current source verification. "
            "No model call."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
        },
    },
]


def error(exc):
    return JsonResponse({"error": {"code": exc.code, "message": exc.message}}, status=exc.status)


def search(user, app_id, question, version):
    """Verified graph evidence for a question, plus the version that answered."""
    from .graph_ai import graph_citations, graph_snapshot

    # A JSON body can carry any type here. Anything but a string is a caller
    # mistake and must read as one: these used to reach .strip() and become a 500.
    if question is not None and not isinstance(question, str):
        raise ApiError("question must be a string.", code="invalid_request")
    question = (question or "").strip()[:MAX_QUESTION]
    if not question:
        raise ApiError("Provide a question.", code="invalid_request")
    if version is not None:
        if isinstance(version, bool) or not isinstance(version, (int, str)):
            raise ApiError("version must be an integer.", code="invalid_request")
        try:
            version = int(version)
        except (TypeError, ValueError):
            raise ApiError("version must be an integer.", code="invalid_request") from None
        if version < 1:
            raise ApiError("version must be a positive integer.", code="invalid_request")
    try:
        _, number = graph_snapshot(app_id, version)
        # The token's user decides what may be cited, and is charged nothing: a
        # question embedding or a rerank would be a paid call (see module docstring).
        citations = graph_citations(app_id, question, version=version, user=user, spend=False)
    except ValidationError as failure:
        raise ApiError(" ".join(failure.messages), status=409, code="graph_unavailable") from None
    return {
        "question": question,
        "version": number,
        "results": [
            {
                "source_id": citation["id"],
                "source_title": citation["title"],
                # The digest stays server-side: it is an integrity token used to
                # verify a citation, not something a caller needs.
                "evidence": citation["excerpt"],
            }
            for citation in citations
        ],
        "count": len(citations),
    }


def authorize(request, reference):
    """Authenticate the token, then apply the platform's own access rules.

    The address may name the application by slug or by id; everything after this
    point works on the resolved application, so the access checks are unchanged.
    """
    user, token, application = authenticate(request, reference)
    app_id = application.pk
    try:
        app, _ = access(user, app_id, "knowledge")
        access(user, app_id, "chat")
    except PermissionDenied:
        raise ApiError(
            "This token's user no longer has access to that application or feature.",
            status=403,
            code="forbidden",
        ) from None
    except Http404:
        raise ApiError("No such application.", status=404, code="not_found") from None
    return user, token, app


@csrf_exempt
@require_http_methods(["GET", "POST"])
def graph_search(request, reference):
    """GET or POST a question, receive verified graph evidence."""
    try:
        user, token, app = authorize(request, reference)
        if request.method == "POST":
            try:
                body = json.loads(request.body or b"{}")
            except ValueError:
                raise ApiError("Send a JSON object.", code="invalid_request") from None
            if not isinstance(body, dict):
                raise ApiError("Send a JSON object.", code="invalid_request")
            question, version = body.get("question"), body.get("version")
        else:
            question = request.GET.get("q") or request.GET.get("question")
            version = request.GET.get("version") or None
        payload = search(user, app.pk, question, version)
    except ApiError as failure:
        return error(failure)
    audit(
        user,
        "api.graph_search",
        app.pk,
        app.product.portfolio.organization,
        details={"token": token.name, "version": payload["version"], "results": payload["count"]},
    )
    usage_surface.count(app.pk, "rest", "search")
    return JsonResponse(payload)


def rpc_result(request_id, result):
    return JsonResponse({"jsonrpc": "2.0", "id": request_id, "result": result})


def rpc_error(request_id, code, message, status=200):
    return JsonResponse(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}},
        status=status,
    )


@csrf_exempt
@require_http_methods(["POST"])
def mcp(request, reference):
    """A read-only MCP server: graph search, a triage brief, and `mcp_tools`'s four.

    Implements the three methods a tool server needs - initialize, tools/list and
    tools/call - as JSON-RPC over HTTP. Errors a caller can act on are returned as
    JSON-RPC errors with HTTP 200, per the protocol; only authentication and
    transport problems use an HTTP status.
    """
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return rpc_error(None, -32700, "Parse error", status=400)
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
        return rpc_error(None, -32600, "Invalid Request", status=400)

    request_id = body.get("id")
    method = body.get("method")
    params = body.get("params") if isinstance(body.get("params"), dict) else {}

    try:
        user, token, app = authorize(request, reference)
    except ApiError as failure:
        return error(failure)

    # A notification carries no id, and JSON-RPC forbids replying to one. The
    # Streamable HTTP transport spells out the answer: 202 with an empty body.
    # Returning a result with a null id instead made strict clients reject the
    # handshake, because they were handed a response to a request they never made.
    if "id" not in body:
        return HttpResponse(status=202)

    if method == "initialize":
        return rpc_result(
            request_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": f"digital-brain-graph:{app.name}", "version": "1.0.0"},
            },
        )

    if method == "ping":
        return rpc_result(request_id, {})

    if method == "tools/list":
        return rpc_result(request_id, {"tools": [*TOOLS, *mcp_tools.TOOLS]})

    if method == "tools/call":
        name = params.get("name")
        if name in mcp_tools.NAMES:
            payload, problem = mcp_tools.call(name, user, app, params.get("arguments"))
            if problem:
                return rpc_result(
                    request_id,
                    {"content": [{"type": "text", "text": problem}], "isError": True},
                )
            audit(
                user,
                "api.mcp_tool",
                app.pk,
                app.product.portfolio.organization,
                details={"token": token.name, "tool": name},
            )
            usage_surface.count(app.pk, "mcp", "tool_call")
            return rpc_result(
                request_id,
                {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                    "structuredContent": payload,
                    "isError": False,
                },
            )
        if name == "triage_brief":
            arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            try:
                access(user, app.pk, "service_ops")
                identity = uuid.UUID(str(arguments.get("run_id", "")))
                run = TriageRun.objects.filter(pk=identity, application=app).first()
                if not run:
                    raise ValidationError("No such triage run.")
                payload = brief_payload(run, user)
                usage_surface.count(app.pk, "mcp", "tool_call")
            except (PermissionDenied, Http404, ValueError, ValidationError):
                return rpc_result(
                    request_id,
                    {
                        "content": [{"type": "text", "text": "Triage brief unavailable."}],
                        "isError": True,
                    },
                )
            return rpc_result(
                request_id,
                {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                    "structuredContent": payload,
                    "isError": False,
                },
            )
        if name != TOOLS[0]["name"]:
            return rpc_error(request_id, -32602, f"Unknown tool: {name}")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            payload = search(user, app.pk, arguments.get("question"), arguments.get("version"))
        except ApiError as failure:
            # A tool failure is a result the model can read and react to, not a
            # protocol error.
            return rpc_result(
                request_id,
                {"content": [{"type": "text", "text": failure.message}], "isError": True},
            )
        audit(
            user,
            "api.graph_search",
            app.pk,
            app.product.portfolio.organization,
            details={
                "token": token.name,
                "transport": "mcp",
                "version": payload["version"],
                "results": payload["count"],
            },
        )
        usage_surface.count(app.pk, "mcp", "tool_call")
        return rpc_result(
            request_id,
            {
                "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload,
                "isError": False,
            },
        )

    return rpc_error(request_id, -32601, f"Method not found: {method}")
