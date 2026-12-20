"""Non-secret TOML configuration and mounted secrets; no dotenv secret loading."""

import os
import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.views.decorators.debug import sensitive_variables

ROOT = Path(__file__).resolve().parent.parent
GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


#: The AI gateway's limits (`platform_core/gateway.py`), each overridable in an
#: `[ai_gateway]` table: paid calls in flight per application and per provider
#: across the deployment, how long a caller waits for a slot, and when a slot a
#: dead process left is given back.
AI_GATEWAY_DEFAULTS = {
    "max_calls_per_application": 4,
    "max_calls_per_provider": 16,
    "slot_wait_seconds": 30,
    "admission_minutes": 15,
}


#: The longest a source-system permission check stands before it is asked again,
#: and before the record is closed to everyone (platform_core/permissions.py).
#: Also the defaults. What the data owner agrees is written in `[permissions]`
#: and can only be shorter.
PERMISSION_HOURS = {"recheck_hours": 24, "expires_hours": 72}

#: The least a retention window may be, in days (platform_core/retention.py):
#: six years of audit trail, leap days included, for HIPAA's documentation rule
#: (164.316(b)(2)), and 400 days of usage receipts - the budget's month, a
#: year's comparison and a late invoice. 0 keeps everything, the default.
RETENTION_FLOORS = {"audit_days": 2192, "usage_days": 400}


def load_config():
    path = Path(os.environ.get("DIGITAL_BRAIN_CONFIG", ROOT / "config/local.toml"))
    if not path.is_file():
        raise ImproperlyConfigured("Configuration missing. Run scripts/init_local.py first.")
    with path.open("rb") as source:
        config = tomllib.load(source)
    allowed = {
        "mode",
        "hosts",
        "csrf_origins",
        "secret_directory",
        "managed_secret_directory",
        "connector_secret_directory",
        "database",
        "trust_proxy",
        "scanner",
        "clamd",
        "scan_documents",
        "keep_original_documents",
        "ocr",
        "tesseract_path",
        "claude_use_host_login",
        "claude_messages_api",
        "web_server",
        "web_processes",
        "allow_self_approval",
        "allow_demo_reset",
        "demonstration",
        "personal_workspaces",
        "fetch_allow_hosts",
        "mcp_servers",
        "local_embeddings",
        "code_graph_local_roots",
        "code_factory_local_write",
        "code_factory_local_tests",
        "code_factory_agent_tools",
        "code_factory_revise",
        "serviceops_triage_agent_tools",
        "code_review_agent_tools",
        "code_docs_agent_tools",
        "document_review_agent_tools",
        "gap_analysis_agent_tools",
        "claude_messages_agents",
        "claude_prompt_caching",
        "import_max_files",
        "sharepoint_tenant",
        "sharepoint_client_id",
        "shared_streams",
        "retrieval_candidates",
        "graph_candidates",
        "vector_search",
        "ai_gateway",
        "redis",
        "originals",
        "otel",
        "retention",
        "permissions",
        "entra_tenant",
        "entra_client_id",
        "entra_create_users",
        "scim_provisioning",
    }
    if set(config) - allowed:
        raise ImproperlyConfigured("Unknown configuration fields; secrets belong in mounted files.")
    if config.get("mode") not in {"development", "production"}:
        raise ImproperlyConfigured("mode must be development or production.")
    if type(config.get("scan_documents", False)) is not bool:
        raise ImproperlyConfigured("scan_documents must be a boolean.")
    if type(config.get("keep_original_documents", True)) is not bool:
        raise ImproperlyConfigured("keep_original_documents must be a boolean.")
    if type(config.get("ocr", False)) is not bool:
        raise ImproperlyConfigured("ocr must be a boolean.")
    if not isinstance(config.get("tesseract_path", ""), str):
        raise ImproperlyConfigured("tesseract_path must be a string.")
    if config.get("tesseract_path") and not Path(config["tesseract_path"]).is_absolute():
        # Like `scanner`: a relative name would be looked up wherever the
        # process happens to run, which is not a decision about which program
        # reads every scanned document.
        raise ImproperlyConfigured("tesseract_path must be an absolute path.")
    clamd = config.get("clamd", "")
    if not isinstance(clamd, str):
        raise ImproperlyConfigured("clamd must be a string.")
    if clamd and not (
        re.fullmatch(r"/[^\0]+", clamd)
        or re.fullmatch(r"[A-Za-z0-9.-]{1,253}:\d{1,5}", clamd)
        and 0 < int(clamd.rsplit(":", 1)[1]) < 65536
    ):
        # The daemon every document is handed to: an absolute socket path or
        # host:port, like `scanner` an absolute path, never something resolved
        # relative to wherever the process happens to run.
        raise ImproperlyConfigured(
            "clamd must be an absolute socket path or host:port, such as clamd:3310."
        )
    if type(config.get("shared_streams", False)) is not bool:
        raise ImproperlyConfigured("shared_streams must be a boolean.")
    if config.get("retrieval_candidates", "auto") not in {"auto", "sources", "chunks"}:
        raise ImproperlyConfigured('retrieval_candidates must be "auto", "sources" or "chunks".')
    if config.get("graph_candidates", "rows") not in {"memory", "rows"}:
        raise ImproperlyConfigured('graph_candidates must be "memory" or "rows".')
    if config.get("vector_search", "auto") not in {"auto", "memory"}:
        raise ImproperlyConfigured('vector_search must be "auto" or "memory".')
    gateway = config.get("ai_gateway", {})
    if not isinstance(gateway, dict) or set(gateway) - set(AI_GATEWAY_DEFAULTS):
        raise ImproperlyConfigured(
            "ai_gateway takes only " + ", ".join(sorted(AI_GATEWAY_DEFAULTS)) + "."
        )
    for key, value in gateway.items():
        # Limits on paid calls in flight: a zero would refuse every call, and a
        # string would compare as nonsense, so only a positive whole number.
        if type(value) is not int or value < (0 if key == "slot_wait_seconds" else 1):
            raise ImproperlyConfigured(f"ai_gateway.{key} must be a positive whole number.")
    if type(config.get("claude_use_host_login", False)) is not bool:
        raise ImproperlyConfigured("claude_use_host_login must be a boolean.")
    if type(config.get("claude_messages_api", True)) is not bool:
        raise ImproperlyConfigured("claude_messages_api must be a boolean.")
    if type(config.get("code_factory_revise", False)) is not bool:
        # Accepted in production: one more implementation and review call on a
        # run whose review rejected a file, through the same budget and receipts.
        raise ImproperlyConfigured("code_factory_revise must be a boolean.")
    if type(config.get("code_factory_agent_tools", False)) is not bool:
        # Accepted in production: it spends more on a run, through the same
        # budget and receipts, and reads only the run's own snapshot.
        raise ImproperlyConfigured("code_factory_agent_tools must be a boolean.")
    if type(config.get("serviceops_triage_agent_tools", False)) is not bool:
        # Accepted in production for the same reason: more turns through the
        # same budget and receipts, reading only this application's records.
        raise ImproperlyConfigured("serviceops_triage_agent_tools must be a boolean.")
    if type(config.get("code_review_agent_tools", False)) is not bool:
        # Accepted in production too: it reads only the review's own snapshot
        # and change, and spends through the same budget and receipts.
        raise ImproperlyConfigured("code_review_agent_tools must be a boolean.")
    if type(config.get("code_docs_agent_tools", False)) is not bool:
        # Accepted in production too: it reads only the documented snapshot and
        # spends through the same budget and receipts.
        raise ImproperlyConfigured("code_docs_agent_tools must be a boolean.")
    if type(config.get("document_review_agent_tools", False)) is not bool:
        # Accepted in production too: it reads only this application's sources,
        # as the person who asked may, through the same budget and receipts.
        raise ImproperlyConfigured("document_review_agent_tools must be a boolean.")
    if type(config.get("gap_analysis_agent_tools", False)) is not bool:
        # Accepted in production too: it reads this application's sources and the
        # run's own snapshot, through the same budget and receipts.
        raise ImproperlyConfigured("gap_analysis_agent_tools must be a boolean.")
    if type(config.get("claude_messages_agents", False)) is not bool:
        # Accepted in production: the same model, prompt and tools without a
        # subprocess, receipted per turn; switched on once measured.
        raise ImproperlyConfigured("claude_messages_agents must be a boolean.")
    if type(config.get("claude_prompt_caching", False)) is not bool:
        # Accepted in production: the model reads the same request; what changes
        # is that its repeated prefix is billed at the cache rates, receipted.
        raise ImproperlyConfigured("claude_prompt_caching must be a boolean.")
    if web_server(config) not in {"waitress", "uvicorn"}:
        raise ImproperlyConfigured('web_server must be "waitress" or "uvicorn".')
    named = config.get("web_processes", 1)
    if type(named) is not int or not 1 <= named <= MAX_WEB_PROCESSES:
        raise ImproperlyConfigured(
            f"web_processes must be a whole number from 1 to {MAX_WEB_PROCESSES}."
        )
    if named > 1 and (
        web_server(config) != "uvicorn"
        or not (config.get("redis") or config.get("shared_streams"))
    ):
        # Stop, and following an answer, must reach the process writing it.
        raise ImproperlyConfigured(
            "web_processes over 1 needs uvicorn, and redis or shared_streams so that "
            "every process can reach an answer another one is writing."
        )
    if type(config.get("allow_self_approval", False)) is not bool:
        raise ImproperlyConfigured("allow_self_approval must be a boolean.")
    if type(config.get("demonstration", False)) is not bool:
        raise ImproperlyConfigured("demonstration must be a boolean.")
    # A production deployment that says it is a demonstration instance: every
    # production rule still holds (TLS, the runtime role, secure cookies), but
    # the three demonstration powers below are accepted, because a public demo
    # of Code Factory and of resetting between tellings needs them. Real work
    # never runs on such an instance - that is what declaring it means.
    # claude_use_host_login is not one of them: it spends someone else's account.
    production = config.get("mode") == "production" and not config.get("demonstration")
    if type(config.get("code_factory_local_write", False)) is not bool:
        raise ImproperlyConfigured("code_factory_local_write must be a boolean.")
    if config.get("code_factory_local_write") and production:
        # Reading a folder is opted into by naming roots; writing source files
        # into one is a stronger power, and a production server's disk is not
        # where a reviewed change belongs - a pull request is.
        raise ImproperlyConfigured(
            "code_factory_local_write is for development and demonstration instances "
            "and cannot be set in production unless demonstration = true. Deliver "
            "through a pull request instead."
        )
    if type(config.get("code_factory_local_tests", False)) is not bool:
        raise ImproperlyConfigured("code_factory_local_tests must be a boolean.")
    if config.get("code_factory_local_tests") and production:
        # Running a folder's tests runs its code - here, code a model just
        # wrote - with this server's privileges. A pull request's CI runs it in
        # somebody else's sandbox, which is where it belongs in production.
        raise ImproperlyConfigured(
            "code_factory_local_tests is for development and demonstration instances "
            "and cannot be set in production unless demonstration = true. Let the "
            "repository's CI run the tests."
        )
    if type(config.get("personal_workspaces", False)) is not bool:
        raise ImproperlyConfigured("personal_workspaces must be a boolean.")
    if type(config.get("allow_demo_reset", False)) is not bool:
        raise ImproperlyConfigured("allow_demo_reset must be a boolean.")
    limit = config.get("import_max_files", 100)
    # Bounded on both sides. A walk that cannot terminate is the thing the limit
    # exists to prevent, and an operator who sets it to something enormous has
    # removed the bound without removing the setting that claims to impose one.
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ImproperlyConfigured("import_max_files must be a whole number between 1 and 1000.")
    managed = config.get("managed_secret_directory", "")
    if not isinstance(managed, str):
        raise ImproperlyConfigured("managed_secret_directory must be a path.")
    if managed and Path(managed).resolve() == Path(config["secret_directory"]).resolve():
        # Separate directories is what makes "an operator mount wins" decidable.
        # One directory for both would let a value typed in the browser overwrite
        # a credential the deployment projected from its secret manager.
        raise ImproperlyConfigured(
            "managed_secret_directory must differ from secret_directory."
        )
    shared = config.get("connector_secret_directory", "")
    if not isinstance(shared, str):
        raise ImproperlyConfigured("connector_secret_directory must be a path.")
    if shared and managed and Path(shared).resolve() == Path(managed).resolve():
        # The browser writes per-application files into the managed directory;
        # letting it write into the shared folder too would let one application's
        # owner replace the credential every other application reads.
        raise ImproperlyConfigured(
            "connector_secret_directory must differ from managed_secret_directory."
        )
    for field in ("sharepoint_tenant", "sharepoint_client_id"):
        value = config.get(field, "")
        if not isinstance(value, str):
            raise ImproperlyConfigured(f"{field} must be a string.")
        if value and not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", value):
            raise ImproperlyConfigured(f"{field} contains unexpected characters.")
    entra = [config.get(field, "") for field in ("entra_tenant", "entra_client_id")]
    if any(not isinstance(value, str) for value in entra):
        raise ImproperlyConfigured("entra_tenant and entra_client_id must be strings.")
    if any(entra) and not all(entra):
        raise ImproperlyConfigured("Set both entra_tenant and entra_client_id, or neither.")
    if any(entra) and not all(GUID.fullmatch(value) for value in entra):
        # A tenant id rather than "common" or "organizations": signing in is
        # pinned to one directory, so a token another tenant issued - where
        # anyone can name themselves anything - never reaches account linking.
        raise ImproperlyConfigured(
            "entra_tenant and entra_client_id must be the directory (tenant) id and the "
            "application (client) id, each a GUID. Multi-tenant names such as common or "
            "organizations are refused."
        )
    if type(config.get("entra_create_users", False)) is not bool:
        raise ImproperlyConfigured("entra_create_users must be a boolean.")
    if type(config.get("scim_provisioning", False)) is not bool:
        raise ImproperlyConfigured("scim_provisioning must be a boolean.")
    if config.get("scim_provisioning") and not any(entra):
        # Provisioning makes accounts with no password: without Microsoft
        # sign-in nobody could ever use one.
        raise ImproperlyConfigured("scim_provisioning needs entra_tenant and entra_client_id.")
    hosts = config.get("fetch_allow_hosts", [])
    if not isinstance(hosts, list) or any(not isinstance(h, str) or not h.strip() for h in hosts):
        raise ImproperlyConfigured("fetch_allow_hosts must be a list of hostnames.")
    if any(h.strip() in {"*", "0.0.0.0", "::"} or h.strip().startswith("*") for h in hosts):
        # An allow-list that allows everything is not an allow-list. Naming each
        # internal host is the whole point of the setting.
        raise ImproperlyConfigured("fetch_allow_hosts cannot contain a wildcard.")
    check_mcp_servers(config)
    local = config.get("local_embeddings", {})
    if not isinstance(local, dict) or set(local) - {"model", "path"} or (
        local and not (
            isinstance(local.get("model"), str) and local["model"].strip()
            and isinstance(local.get("path"), str) and Path(local["path"]).is_absolute()
        )
    ):
        # The folder the model was downloaded into, absolute like every path an
        # operator names: the model is read from it and never fetched.
        raise ImproperlyConfigured(
            "local_embeddings takes a model name and the absolute path it was downloaded to."
        )
    roots = config.get("code_graph_local_roots", [])
    if not isinstance(roots, list) or any(not isinstance(r, str) or not r.strip() for r in roots):
        raise ImproperlyConfigured("code_graph_local_roots must be a list of folder paths.")
    for root in roots:
        folder = Path(root.strip())
        if not folder.is_absolute():
            raise ImproperlyConfigured("code_graph_local_roots must be absolute paths.")
        if folder.resolve() == Path(folder.resolve().anchor):
            # The same rule as a wildcard host: a drive root lets anyone with a
            # contributor grant read the whole disk, which is not a choice of
            # folders at all.
            raise ImproperlyConfigured("code_graph_local_roots cannot name a drive root.")
    if config.get("claude_use_host_login") and config.get("mode") == "production":
        # Refused outright rather than quietly ignored: a production deployment that
        # believes it is using per-application credentials must not be silently
        # spending one shared identity.
        raise ImproperlyConfigured(
            "claude_use_host_login is a development convenience and cannot be set in "
            "production. Mount a per-application API key or OAuth token instead."
        )
    if config.get("allow_demo_reset") and production:
        # Nothing else in this platform deletes an application, and a button
        # that empties a workspace has no business on a deployment holding work
        # somebody depends on.
        raise ImproperlyConfigured(
            "allow_demo_reset is for demonstration instances and cannot be set in "
            "production unless demonstration = true. Disable an application instead; "
            "nothing here deletes one."
        )
    # `allow_self_approval` is deliberately NOT refused under production, unlike
    # its neighbours above. A single-operator deployment has nobody to ask, and
    # refusing it there left the pipeline unrunnable on exactly the instances
    # this product is first used on. It is on unless written down as false
    # (settings.ALLOW_SELF_APPROVAL), and every plan it lets through still
    # records that its author approved it - so what was traded is the
    # guarantee, not the visibility. Write `allow_self_approval = false` where
    # two people really do review every change.
    kept = config.get("retention", {})
    if not isinstance(kept, dict) or set(kept) - set(RETENTION_FLOORS):
        raise ImproperlyConfigured(
            "retention takes " + " and ".join(sorted(RETENTION_FLOORS)) + " only."
        )
    for name, days in kept.items():
        if type(days) is not int or days < 0 or 0 < days < RETENTION_FLOORS[name]:
            raise ImproperlyConfigured(
                f"retention.{name} must be 0 (keep everything) or at least "
                f"{RETENTION_FLOORS[name]} days."
            )
    checked = config.get("permissions", {})
    if not isinstance(checked, dict) or set(checked) - set(PERMISSION_HOURS):
        raise ImproperlyConfigured(
            "permissions takes " + " and ".join(sorted(PERMISSION_HOURS)) + " only."
        )
    for name, hours in checked.items():
        if type(hours) is not int or not 1 <= hours <= PERMISSION_HOURS[name]:
            raise ImproperlyConfigured(
                f"permissions.{name} must be a whole number of hours from 1 to "
                f"{PERMISSION_HOURS[name]}: a deployment may ask for a shorter delay than "
                "the default, never a longer one."
            )
    hours = {**PERMISSION_HOURS, **checked}
    if hours["expires_hours"] < 2 * hours["recheck_hours"]:
        raise ImproperlyConfigured(
            "permissions.expires_hours must be at least twice recheck_hours, or one missed "
            "import would close every checked record to everyone."
        )
    redis = config.get("redis", {})
    if not isinstance(redis, dict) or set(redis) - {
        "host", "port", "db", "tls", "ca_certificate", "username"
    }:
        # The password is the mounted file `redis_password`, like the database's.
        raise ImproperlyConfigured("Redis configuration cannot contain credentials.")
    if redis:
        if not isinstance(redis.get("host"), str) or not re.fullmatch(
            r"[A-Za-z0-9.-]{1,253}", redis["host"]
        ):
            raise ImproperlyConfigured("redis.host must be a host name, such as redis.")
        port = redis.get("port", 6379)
        if type(port) is not int or not 0 < port < 65536:
            raise ImproperlyConfigured("redis.port must be a port number.")
        if type(redis.get("db", 0)) is not int or redis.get("db", 0) < 0:
            raise ImproperlyConfigured("redis.db must be a database number.")
        if type(redis.get("tls", False)) is not bool:
            raise ImproperlyConfigured("redis.tls must be a boolean.")
        ca = redis.get("ca_certificate", "")
        if not isinstance(ca, str) or (ca and not Path(ca).is_absolute()):
            raise ImproperlyConfigured("redis.ca_certificate must be an absolute path.")
        if not isinstance(redis.get("username", ""), str):
            raise ImproperlyConfigured("redis.username must be a string.")
        if config.get("mode") == "production" and not (redis.get("tls") and ca):
            # Streamed answers carry what the sources say. Same rule as the
            # database: verified TLS in production, never plaintext.
            raise ImproperlyConfigured(
                "redis needs tls = true and a ca_certificate in production."
            )
        if config.get("shared_streams"):
            # Two answers to "which process is streaming this?" would disagree.
            raise ImproperlyConfigured(
                "Set redis or shared_streams, not both: with redis, streams are shared "
                "through it."
            )
    check_originals(config)
    check_otel(config)
    db = config.get("database", {})
    if set(db) - {"name", "user", "host", "port", "sslrootcert", "runtime_user", "password_secret"}:
        raise ImproperlyConfigured("Database configuration cannot contain credentials.")
    # `runtime_user` is read by the migrate step, which runs as `user` (the
    # owner) and creates that role for everything else to run as
    # (platform_core/database_roles.py). `password_secret` names which mounted
    # file holds `user`'s password - a choice between two names, never a path.
    if "runtime_user" in db and (
        not isinstance(db["runtime_user"], str)
        or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", db["runtime_user"])
        or db["runtime_user"] == db.get("user")
    ):
        raise ImproperlyConfigured(
            "database.runtime_user must be a lower-case role name other than database.user."
        )
    if db.get("password_secret", "database_password") not in DATABASE_PASSWORDS:
        raise ImproperlyConfigured(
            "database.password_secret must be one of: " + ", ".join(sorted(DATABASE_PASSWORDS))
        )
    if not config.get("hosts") or "*" in config["hosts"]:
        raise ImproperlyConfigured("Explicit allowed hosts are required.")
    return config


#: The mounted files a database password may be read from: the owner's, and
#: the runtime role's. Closed, so a configuration cannot point at any other
#: secret - or anywhere else - and have it sent to the database as a password.
DATABASE_PASSWORDS = {"database_password", "database_runtime_password"}


def self_approval_allowed(config):
    """Whether a plan's author may approve it. Absent means yes.

    Most instances are run by one person, who would otherwise deadlock at the
    review gate. `allow_self_approval = false` restores two-person review.
    """
    return bool(config.get("allow_self_approval", True))


def admin_identity():
    """Only the non-secret bootstrap username is accepted in .env."""
    value = os.environ.get("SITE_ADMIN_USER_ID", "")
    path = ROOT / ".env"
    if path.exists():
        seen = False
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            raw = raw.strip()
            if not raw or raw.startswith("#"):
                continue
            key, separator, entry = raw.partition("=")
            if not separator or key.strip() != "SITE_ADMIN_USER_ID" or seen:
                raise ImproperlyConfigured(".env may contain only SITE_ADMIN_USER_ID once.")
            seen = True
            value = value or entry.strip().strip("\"'")
    return value.strip()


def check_otel(config):
    """`[otel]`: an OTLP/HTTP collector for traces and metrics. Absent, nothing is sent."""
    otel = config.get("otel", {})
    if not isinstance(otel, dict) or set(otel) - {
        "endpoint", "service_name", "sample_ratio", "ca_certificate", "authorization",
        "metrics", "metric_interval_seconds",
    }:
        raise ImproperlyConfigured(
            "otel configuration cannot contain credentials; a collector's credential is "
            "the mounted file otel_authorization (authorization = true)."
        )
    if not otel:
        return
    endpoint = otel.get("endpoint")
    parsed = urlsplit(endpoint) if isinstance(endpoint, str) else None
    allowed = {"https"} if config.get("mode") == "production" else {"https", "http"}
    if (
        parsed is None
        or parsed.scheme not in allowed
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ImproperlyConfigured(
            "otel.endpoint must be a collector's scheme and host, such as "
            "https://collector:4318 - https in production."
        )
    if not isinstance(otel.get("service_name", "digital-brain"), str) or not re.fullmatch(
        r"[A-Za-z0-9._-]{1,64}", otel.get("service_name", "digital-brain")
    ):
        raise ImproperlyConfigured("otel.service_name must be a short name.")
    ratio = otel.get("sample_ratio", 1.0)
    if type(ratio) not in {int, float} or not 0 < ratio <= 1:
        raise ImproperlyConfigured("otel.sample_ratio must be above 0 and at most 1.")
    if type(otel.get("authorization", False)) is not bool:
        raise ImproperlyConfigured("otel.authorization must be a boolean.")
    if type(otel.get("metrics", True)) is not bool:
        raise ImproperlyConfigured("otel.metrics must be a boolean.")
    interval = otel.get("metric_interval_seconds", 60)
    if type(interval) is not int or not 10 <= interval <= 3600:
        raise ImproperlyConfigured(
            "otel.metric_interval_seconds must be a whole number from 10 to 3600."
        )
    ca = otel.get("ca_certificate", "")
    if not isinstance(ca, str) or (ca and not Path(ca).is_absolute()):
        raise ImproperlyConfigured("otel.ca_certificate must be an absolute path.")


#: What `[originals]` may say. The keys are the mounted files
#: `originals_access_key_id` and `originals_secret_access_key`.
ORIGINALS_FIELDS = frozenset({
    "store", "bucket", "region", "endpoint", "prefix", "server_side_encryption",
    "ca_certificate",
})


def check_originals(config):
    """`[originals]`: disk (the default) or an S3-compatible bucket."""
    originals = config.get("originals", {})
    if not isinstance(originals, dict) or set(originals) - ORIGINALS_FIELDS:
        raise ImproperlyConfigured(
            "originals configuration cannot contain credentials; the bucket's keys are "
            "the mounted files originals_access_key_id and originals_secret_access_key."
        )
    store = originals.get("store", "disk")
    if store not in {"disk", "s3"}:
        raise ImproperlyConfigured('originals.store must be "disk" or "s3".')
    if store == "disk":
        if set(originals) - {"store"}:
            raise ImproperlyConfigured('originals settings other than store need store = "s3".')
        return
    if not isinstance(originals.get("bucket"), str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", originals["bucket"]
    ):
        raise ImproperlyConfigured("originals.bucket must be an S3 bucket name.")
    if not isinstance(originals.get("region"), str) or not re.fullmatch(
        r"[a-z0-9-]{1,32}", originals["region"]
    ):
        raise ImproperlyConfigured("originals.region must be a region name, such as eu-west-2.")
    endpoint = originals.get("endpoint", "")
    if not isinstance(endpoint, str):
        raise ImproperlyConfigured("originals.endpoint must be a URL.")
    if endpoint:
        parsed = urlsplit(endpoint)
        allowed = {"https"} if config.get("mode") == "production" else {"https", "http"}
        if (
            parsed.scheme not in allowed
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            # Originals are what people uploaded; never plaintext in production.
            raise ImproperlyConfigured(
                "originals.endpoint must be a scheme and host only - https in production."
            )
    prefix = originals.get("prefix", "")
    if not isinstance(prefix, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{0,200}", prefix) or (
        ".." in prefix.split("/")
    ):
        raise ImproperlyConfigured("originals.prefix may hold letters, digits, . _ - and /.")
    if originals.get("server_side_encryption", "") not in {"", "AES256", "aws:kms"}:
        raise ImproperlyConfigured(
            'originals.server_side_encryption must be "AES256" or "aws:kms".'
        )
    ca = originals.get("ca_certificate", "")
    if not isinstance(ca, str) or (ca and not Path(ca).is_absolute()):
        raise ImproperlyConfigured("originals.ca_certificate must be an absolute path.")


def web_server(config):
    """What `scripts/serve.py` runs: the one named, else uvicorn where Redis is set.

    Uvicorn's readers hold no thread only when they follow an answer through
    Redis; without it a process follows `MAX_ACTIVE_STREAMS` answers either way,
    so waitress, which has served longer, stays the default there.
    """
    return config.get("web_server") or ("uvicorn" if config.get("redis") else "waitress")


#: Each process holds database connections of its own (`digitalbrain/servers.py`
#: shares the threads out between them), and an answer it is writing holds one
#: more. Past four they would not fit PostgreSQL's hundred; run replicas with a
#: larger server instead.
MAX_WEB_PROCESSES = 4


def web_processes(config):
    """How many processes answer requests: the number named, else two where Redis is set.

    One Python process runs one thing at a time however many threads and cores
    it has. With the background lanes in it as well, it was asked for more than
    it can do at about thirteen requests a second, and every page then waited
    its turn for seconds (`manage.py load_mixed`, tracker G7). With more than
    one, `scripts/serve.py` answers no request itself: it runs the lanes and
    keeps the web processes up.
    """
    named = config.get("web_processes")
    if named:
        return named
    return 2 if web_server(config) == "uvicorn" and config.get("redis") else 1


#: Purposes an outside MCP server's tools may serve: those that already read
#: sources (`agent_runtime.tools.SOURCE_PURPOSES`), written out here because the
#: configuration is loaded before Django.
MCP_PURPOSES = frozenset({
    "chat", "graph_retrieval", "serviceops_triage", "knowledge_upkeep", "document_review",
    "gap_analysis",
})


def check_mcp_servers(config):
    """`[[mcp_servers]]`: each a name, an http(s) URL (https in production), the
    tools it may call and the purposes given them. See `agent_runtime.outside_tools`."""
    servers = config.get("mcp_servers", [])
    if not isinstance(servers, list):
        raise ImproperlyConfigured("mcp_servers must be a list of tables.")
    names = set()
    for server in servers:
        if not isinstance(server, dict) or set(server) - {
            "name", "url", "tools", "purposes", "argument"
        }:
            raise ImproperlyConfigured(
                "Each mcp_servers entry takes name, url, tools, purposes and argument; "
                "its credential belongs in the mounted file mcp_<name>."
            )
        name = server.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,23}", name):
            raise ImproperlyConfigured("An mcp_servers name is a short lower-case word.")
        if name in names:
            raise ImproperlyConfigured("mcp_servers names must be different.")
        names.add(name)
        url = server.get("url")
        scheme = "https://" if config.get("mode") == "production" else ("https://", "http://")
        if not isinstance(url, str) or not url.startswith(scheme):
            raise ImproperlyConfigured(
                "An mcp_servers url must be https (http only in development)."
            )
        tools = server.get("tools")
        if not isinstance(tools, list) or not tools or any(
            not isinstance(tool, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,31}", tool)
            for tool in tools
        ):
            raise ImproperlyConfigured(
                "An mcp_servers entry lists the tools it may call, by name; none means none."
            )
        purposes = server.get("purposes")
        if not isinstance(purposes, list) or not purposes or set(purposes) - MCP_PURPOSES:
            raise ImproperlyConfigured(
                "An mcp_servers entry names its purposes, from: "
                + ", ".join(sorted(MCP_PURPOSES)) + "."
            )
        argument = server.get("argument", "query")
        if not isinstance(argument, str) or not re.fullmatch(r"[a-z_]{1,24}", argument):
            raise ImproperlyConfigured("An mcp_servers argument is a short lower-case name.")


@sensitive_variables()
def read_secret(directory, name):
    path = Path(directory) / name
    try:
        if os.name != "nt" and path.stat().st_mode & 0o077:
            raise ImproperlyConfigured("Secret files must have owner-only permissions (0600).")
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        raise ImproperlyConfigured(f"Required mounted secret is unavailable: {name}") from None
    if not value:
        raise ImproperlyConfigured(f"Required mounted secret is empty: {name}")
    return value
