"""Hardened retrieval of a user-supplied URL.

Fetching an address a user typed means this server makes an outbound request to a
destination they choose, which is the classic server-side request forgery shape.
Everything in this module exists to bound that:

* Only http and https. No file:, ftp:, gopher:, data: or anything else.
* The hostname is resolved first and **every** resolved address is checked. A name
  that resolves to loopback, a private range, link-local (which is where the cloud
  metadata endpoint 169.254.169.254 lives), multicast or any reserved block is
  refused unless an operator has explicitly allow-listed that host.
* The connection is then **pinned to the address that was validated**. Resolving
  and connecting separately would leave a window in which DNS could answer
  differently the second time, which is how rebinding attacks work. TLS still
  validates against the hostname, so pinning costs no certificate safety.
* Redirects are never followed. A redirect is an unvalidated second destination;
  the caller is told where it pointed instead.
* Responses are bounded in bytes and in time, and nothing is streamed to disk
  until the size is known to be acceptable. The time is one deadline for the
  whole request - connect, headers and body - not a limit on each socket read:
  per read, a server sending a byte every nineteen seconds could hold a worker
  for as long as it liked.
* No credential, cookie or authorization header is ever attached by this module.
  Callers that need one pass it explicitly.

The bytes this returns are stored and converted exactly like an uploaded file, by
the existing offline pipeline. MarkItDown still never sees a URL.
"""

import http.client
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import unquote, urlparse

MAX_BYTES = 8 * 1024 * 1024
#: Per address: a dead one in a rotation should cost seconds, not the whole budget.
CONNECT_TIMEOUT = 5
#: The whole request, from the first connect to the last byte of the body.
TIMEOUT = 20
#: How much of the body one read asks for, so the deadline is checked between reads.
READ_CHUNK = 64 * 1024
USER_AGENT = "Digital-Brain"

#: Extensions MarkItDown handles, chosen from the content type when the URL path
#: does not already carry one.
CONTENT_SUFFIXES = {
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "application/pdf": ".pdf",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
}

#: What an import may take from a directory listing - a GitHub `/tree/` link or a
#: SharePoint folder.
#:
#: Derived from the table above rather than written out again, because the two
#: had drifted: GitHub imported text only, on the reasoning that anything else in
#: a repository is code or binary. That holds for a repository at large and not
#: for a documentation folder, where a .docx is documentation - and the upload
#: box on the same screen already accepted one. SharePoint meanwhile took Office
#: files all along, so the same file could be imported from one source and not
#: the other.
#:
#: The extras are text formats that carry no content type of their own but are
#: readable as plain text.
DOCUMENT_SUFFIXES = tuple(
    sorted({*CONTENT_SUFFIXES.values(), ".markdown", ".rst", ".adoc", ".yaml", ".yml", ".htm"})
)


class FetchError(Exception):
    """A URL could not be retrieved. The message is safe to show a user."""

    def __init__(self, message, status=None):
        super().__init__(message)
        #: The HTTP status, when the failure was one. A caller that has to tell
        #: "there is nothing there" from "that could not be read" needs the code
        #: rather than the sentence. Everything refused before the response --
        #: resolution, a private address, a redirect, the size caps -- leaves it
        #: None, so a missing status never reads as a successful 404.
        self.status = status


def _blocked(address):
    """True for any address a user must not be able to aim this server at.

    Anything not globally routable, as well as the named ranges: `is_private`
    leaves out shared address space (100.64.0.0/10), which carrier NAT, Tailscale
    and Alibaba Cloud's metadata service at 100.100.100.200 all live in.
    """
    return (
        not address.is_global
        or address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def allowed_hosts():
    """Internal hosts an operator has explicitly permitted, lower-cased."""
    from django.conf import settings

    return {host.lower() for host in getattr(settings, "FETCH_ALLOW_HOSTS", [])}


def resolve(host, port):
    """Every address `host` resolves to, refusing the ones a user must not reach.

    Returns the list of addresses so the caller can pin to one of them.
    """
    try:
        records = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        raise FetchError(f"{host} could not be resolved.") from None
    if not records:
        raise FetchError(f"{host} could not be resolved.")

    permitted = host.lower() in allowed_hosts()
    addresses = []
    for record in records:
        literal = record[4][0]
        try:
            address = ipaddress.ip_address(literal)
        except ValueError:
            continue
        if _blocked(address) and not permitted:
            raise FetchError(
                f"{host} resolves to a private or reserved address. An operator can "
                "allow specific internal hosts in the deployment configuration."
            )
        addresses.append((record[0], literal))
    if not addresses:
        raise FetchError(f"{host} could not be resolved.")
    return addresses


class Deadline:
    """What is left of one request's `TIMEOUT`, for each socket operation in turn."""

    def __init__(self, host, seconds=None):
        self.host = host
        self.seconds = TIMEOUT if seconds is None else seconds
        self.ends = time.monotonic() + self.seconds

    def left(self, most=None):
        remaining = self.ends - time.monotonic()
        if remaining <= 0:
            raise FetchError(
                f"{self.host} took longer than {self.seconds:g} seconds to answer."
            )
        return remaining if most is None else min(most, remaining)


def _connection(parsed, family, literal, deadline=None):
    """A connection pinned to one already-validated address.

    The host header and TLS server name stay the real hostname, so certificate
    verification is unaffected; only the address dialled is fixed.
    """
    deadline = deadline or Deadline(parsed.hostname)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if parsed.scheme == "https":
        connection = http.client.HTTPSConnection(
            parsed.hostname, port, timeout=TIMEOUT, context=ssl.create_default_context()
        )
    else:
        connection = http.client.HTTPConnection(parsed.hostname, port, timeout=TIMEOUT)

    def connect():
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(deadline.left(CONNECT_TIMEOUT))
        try:
            sock.connect((literal, port))
        except OSError:
            sock.close()
            raise
        sock.settimeout(deadline.left())
        if parsed.scheme == "https":
            sock = connection._context.wrap_socket(sock, server_hostname=parsed.hostname)
        connection.sock = sock

    connection.connect = connect
    return connection


def _connected(parsed, addresses, deadline=None):
    """A connection to the first of `addresses` that answers.

    Every one of them already passed `resolve`, so moving to the next keeps the
    pin: DNS is still never consulted again. Only the connect is retried - the
    request goes out once, on whichever connection this returns, so a POST is
    never sent twice. Without this, one unreachable address in a CDN's rotation
    failed every download whenever the resolver happened to list it first.
    """
    failure = None
    for family, literal in dict.fromkeys(addresses):
        connection = _connection(parsed, family, literal, deadline)
        try:
            connection.connect()
        except (OSError, ssl.SSLError) as error:
            connection.close()
            failure = error
            continue
        return connection
    # Unreachable, whatever the last address said - a connect that timed out is
    # not the request's deadline passing, and must not read as one.
    raise ConnectionError(str(failure)) from failure


def normalise(raw):
    """Validate a user-supplied URL and return its parsed form."""
    value = (raw or "").strip()
    if not value:
        raise FetchError("Enter a link.")
    if len(value) > 2000:
        raise FetchError("That link is too long.")
    # Detect a scheme before assuming https, or "data:text/html,..." becomes
    # "https://data:text/html,..." and slips past the scheme check entirely.
    # Dots are excluded from the pattern so "example.com:8080/x" still reads as a
    # bare host and port rather than a scheme named "example.com".
    scheme = re.match(r"^([a-zA-Z][a-zA-Z0-9+\-]*):", value)
    if scheme:
        if scheme.group(1).lower() not in {"http", "https"}:
            raise FetchError("Only http and https links can be imported.")
    else:
        value = "https://" + value
    # urlparse raises on some shapes (an unmatched IPv6 bracket) and defers others
    # until .hostname or .port is read (a port outside the valid range). Left
    # uncaught, either turned a mistyped link into a 500 rather than a message.
    try:
        parsed = urlparse(value)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise FetchError("That link is not a valid address.") from None
    if parsed.scheme not in {"http", "https"}:
        raise FetchError("Only http and https links can be imported.")
    if not host:
        raise FetchError("That link has no host.")
    if port is not None and not 1 <= port <= 65535:
        raise FetchError("That link has an invalid port.")
    if parsed.username or parsed.password:
        raise FetchError("Links containing credentials are not accepted.")
    return parsed


def suggested_name(parsed, content_type):
    """A filename for the stored copy, carrying a suffix MarkItDown understands."""
    path = unquote(parsed.path or "").rstrip("/")
    name = path.rsplit("/", 1)[-1] if path else ""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or parsed.hostname
    if "." not in name:
        suffix = CONTENT_SUFFIXES.get((content_type or "").split(";")[0].strip().lower(), ".html")
        name += suffix
    return name[:180]


def fetch(raw, *, headers=None, method="GET", body=None):
    """Retrieve a URL. Returns (bytes, content_type, filename, final_url).

    `method`/`body` exist for the exchanges that cannot be a GET: trading OAuth
    client credentials for an access token, the GitHub calls that open a pull
    request, and the one that moves a mirror's branch to its new commit (PATCH).
    They change nothing about the address checks - resolution, the
    private-address refusal, the pinned connection and the no-redirect rule all
    still apply, which is the whole reason nothing here opens its own socket.
    """
    if method not in {"GET", "POST", "PUT", "PATCH"}:
        raise FetchError("Unsupported request method.")
    parsed = normalise(raw)
    addresses = resolve(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query

    request_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    request_headers.update(headers or {})

    connection = None
    deadline = Deadline(parsed.hostname)
    try:
        connection = _connected(parsed, addresses, deadline)
        if body is not None:
            request_headers.setdefault("Content-Length", str(len(body)))
        connection.request(method, target, body=body, headers=request_headers)
        # Held here: a response that closes the connection takes `connection.sock`
        # with it, while the socket itself stays open under the response.
        sock = connection.sock
        sock.settimeout(deadline.left())
        response = connection.getresponse()
        if response.status in {301, 302, 303, 307, 308}:
            location = response.getheader("Location", "")
            raise FetchError(
                "That link redirects, which is not followed automatically. "
                + (f"Try {location[:200]} directly." if location else "Use the final address.")
            )
        # 201 is how an API reports something created; it is a success here.
        if response.status not in {200, 201}:
            raise FetchError(
                f"{parsed.hostname} returned HTTP {response.status}.", status=response.status
            )
        declared = response.getheader("Content-Length")
        if declared and declared.isdigit() and int(declared) > MAX_BYTES:
            raise FetchError("That document is larger than 8 MB.")
        received = []
        size = 0
        while size <= MAX_BYTES:
            # Each read gets only what is left of the request's time, so a
            # server that drips a byte at a time cannot outlast the deadline.
            sock.settimeout(deadline.left())
            # read1: what has arrived, up to the size - `read(n)` would wait for
            # all n bytes, one dripped byte at a time, past any deadline.
            chunk = response.read1(min(READ_CHUNK, MAX_BYTES + 1 - size))
            if not chunk:
                break
            received.append(chunk)
            size += len(chunk)
        body = b"".join(received)
        if len(body) > MAX_BYTES:
            raise FetchError("That document is larger than 8 MB.")
        if not body.strip():
            raise FetchError("That link returned nothing to import.")
        content_type = response.getheader("Content-Type", "")
    except FetchError:
        raise
    except TimeoutError:
        raise FetchError(
            f"{parsed.hostname} took longer than {deadline.seconds:g} seconds to answer."
        ) from None
    except (OSError, http.client.HTTPException, ssl.SSLError, ValueError):
        raise FetchError(
            f"{parsed.hostname} could not be reached. Check the link and connectivity."
        ) from None
    finally:
        if connection is not None:
            connection.close()

    return body, content_type, suggested_name(parsed, content_type), parsed.geturl()
