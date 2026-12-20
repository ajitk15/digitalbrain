from datetime import timedelta
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .configuration import (
    AI_GATEWAY_DEFAULTS,
    PERMISSION_HOURS,
    ROOT,
    admin_identity,
    load_config,
    read_secret,
    self_approval_allowed,
    web_processes,
    web_server,
)

BASE_DIR = ROOT
CONFIG = load_config()
PRODUCTION = CONFIG["mode"] == "production"
DOCUMENT_AUTO_CONVERT = True
DOCUMENT_SCAN_REQUIRED = PRODUCTION or CONFIG.get("scan_documents", False)
#: Keep an uploaded file after it converts. On unless written down as false; when
#: off, the original is deleted once its text is stored and only its name, size,
#: SHA-256 and conversion report remain. A failed conversion always keeps its
#: file, so Retry works; a link can be fetched again. Accepted in production.
KEEP_ORIGINAL_DOCUMENTS = bool(CONFIG.get("keep_original_documents", True))
#: Read scanned PDF pages and images with a local Tesseract. Off unless written
#: down; `tesseract_path` names the binary when it is not on PATH. Conversion
#: stays offline: Tesseract is handed a file and makes no network call.
OCR_ENABLED = bool(CONFIG.get("ocr", False))
TESSERACT_PATH = CONFIG.get("tesseract_path", "")
# Development only: let the bundled CLI use the operator's own Claude Code login
# instead of a mounted per-application credential. Never true in production.
CLAUDE_USE_HOST_LOGIN = bool(CONFIG.get("claude_use_host_login", False)) and not PRODUCTION
#: One-shot Claude calls with an API key go to the Messages API rather than the
#: CLI (`platform_core/claude_messages.py`); false sends every call to the CLI.
CLAUDE_MESSAGES_API = bool(CONFIG.get("claude_messages_api", True))
#: What `scripts/serve.py` runs: waitress for everything, or uvicorn with the
#: stream endpoints on its event loop and the rest as WSGI (`digitalbrain/asgi.py`).
#: Uvicorn wherever Redis is configured, unless `web_server` says otherwise.
WEB_SERVER = web_server(CONFIG)
#: Processes answering requests, beside the one running the background lanes.
WEB_PROCESSES = web_processes(CONFIG)
#: Let one person both write and approve a change plan. A single-operator
#: instance cannot otherwise run the pipeline end to end, because whoever starts
#: a run authors its plan and may not review their own work. Honoured in every
#: mode, production included - unlike its neighbours here, it is a deployment's
#: decision rather than a development-only concession. **On unless written
#: down as false**: most instances are run by one person, who would otherwise
#: deadlock at the review gate. Every plan approved this way records that its
#: author approved it; write `allow_self_approval = false` where two people
#: really do review every change.
ALLOW_SELF_APPROVAL = self_approval_allowed(CONFIG)
#: A deployment that declares itself a demonstration instance (`demonstration =
#: true`): production in every other respect, but it may offer the reset, and
#: Code Factory's local write and tests, which production otherwise refuses.
DEMONSTRATION = bool(CONFIG.get("demonstration", False))
#: Where the demonstration powers below may be honoured: development, or a
#: production deployment that declared itself a demonstration instance.
DEMONSTRATION_ALLOWED = DEMONSTRATION or not PRODUCTION
SERVICEOPS_TEST_AUTOMATION = DEMONSTRATION_ALLOWED
#: Let a platform administrator empty an organization between demonstrations.
#: Off unless written down, and `load_config` has already refused it under
#: production unless the instance is a demonstration; forced off here as well.
ALLOW_DEMO_RESET = bool(CONFIG.get("allow_demo_reset", False)) and DEMONSTRATION_ALLOWED
#: Offer "Create my workspace" and "Try the sample workspace" to somebody who may
#: create an organization (platform_core/personal.py). Off unless written down, and
#: an offer only: no workspace is made, or drawn simply, until a person asks.
PERSONAL_WORKSPACES = bool(CONFIG.get("personal_workspaces", False))
# Internal hosts an operator permits link import to reach. Everything else is
# held to the public-internet rule in platform_core/fetching.py.
FETCH_ALLOW_HOSTS = [h.strip().lower() for h in CONFIG.get("fetch_allow_hosts", [])]
# Outside MCP servers whose named tools agents may call (agent_runtime/outside_tools.py).
MCP_SERVERS = CONFIG.get("mcp_servers", [])
# Embeddings on this machine (embeddings.py): a fastembed model in a folder.
LOCAL_EMBEDDINGS = CONFIG.get("local_embeddings", {})
# Folders on this server that Code Graph may read a repository from, typed in
# as a path by an owner or contributor. Empty means the option is not offered:
# a browser user naming server paths is something an operator opts into, the
# same way fetch_allow_hosts opens internal hosts. See code_graph_local.py.
CODE_GRAPH_LOCAL_ROOTS = [r.strip() for r in CONFIG.get("code_graph_local_roots", [])]
# Let Code Factory write an approved, prepared change into the server folder a
# local Code Graph repository was read from. Off unless written down, and
# refused under production (unless a demonstration) by load_config; forced off
# there as well.
CODE_FACTORY_LOCAL_WRITE = (
    bool(CONFIG.get("code_factory_local_write", False)) and DEMONSTRATION_ALLOWED
)
# Let a person run a folder's own test suite after Code Factory wrote into it,
# with the folder's own .venv. That executes code on this server, so it is off
# unless written down and refused under production unless a demonstration;
# forced off there as well.
CODE_FACTORY_LOCAL_TESTS = (
    bool(CONFIG.get("code_factory_local_tests", False)) and DEMONSTRATION_ALLOWED
)
# Let Code Factory's implementation, test and review agents read the run's pinned
# code snapshot with tools (`agent_runtime/code_tools.py`) instead of only the
# files chosen for them beforehand. Off unless written down, until the paid
# factory pack (`manage.py factory_pack`) shows it beats the one-shot path; see
# documentation/engineering/agentic-ai-plan.md, Phase 1.
CODE_FACTORY_AGENT_TOOLS = bool(CONFIG.get("code_factory_agent_tools", False))
# One revise round: files the change review rejected go back to the
# implementation once, with its reasons (code_factory_build.revise).
CODE_FACTORY_REVISE = bool(CONFIG.get("code_factory_revise", False))
# Let ServiceOps triage look further than its evidence pack with read-only tools
# (`agent_runtime/ops_tools.py`): another incident's neighbourhood, the published
# knowledge, sources. Off unless written down, until the paid triage pack
# (`manage.py triage_pack`) shows it beats the one-shot call; Phase 3 of
# documentation/engineering/agentic-ai-plan.md.
SERVICEOPS_TRIAGE_AGENT_TOOLS = bool(CONFIG.get("serviceops_triage_agent_tools", False))
# Let a code review's AI step read the base snapshot, the whole of each changed
# file's diff and the published requirements with tools, instead of only the
# excerpts chosen for it. Off unless written down, until the paid review pack
# (`manage.py review_pack`) shows it finds more; Phase 4 of the agentic plan.
CODE_REVIEW_AGENT_TOOLS = bool(CONFIG.get("code_review_agent_tools", False))
#: Code documentation's AI step reads the documented snapshot with tools instead of
#: only the opening lines of a few files per component. Off unless written down,
#: until the paid docs pack (`manage.py docs_pack`) shows it describes more.
CODE_DOCS_AGENT_TOOLS = bool(CONFIG.get("code_docs_agent_tools", False))
#: A document's AI review searches this application's other sources for what the
#: document contradicts, and reads past its opening, instead of reading the opening
#: alone. Off unless written down, until the paid document review pack
#: (`manage.py document_review_pack`) shows it finds more.
DOCUMENT_REVIEW_AGENT_TOOLS = bool(CONFIG.get("document_review_agent_tools", False))
#: Code Factory's gap analysis searches the application's sources and reads the
#: run's code snapshot with tools (`code_factory_analysis.analyse`), instead of one
#: call over the evidence retrieval chose. Off unless written down, until the paid
#: analysis pack (`manage.py analysis_pack`) shows its plans rest on more.
GAP_ANALYSIS_AGENT_TOOLS = bool(CONFIG.get("gap_analysis_agent_tools", False))
#: A Claude agent run with an API key goes through the Messages API in this
#: process (`agent_runtime.messages_runtime`) instead of the CLI subprocess: no
#: start-up per run, and a receipt per turn under the provider's message id. Off
#: unless written down until `chat_pack` and `llm_drift` show it answers as well.
CLAUDE_MESSAGES_AGENTS = bool(CONFIG.get("claude_messages_agents", False))
#: Such a run marks what it sends again on every turn - its tools, instructions
#: and the turns so far - for Anthropic's prompt cache (`messages_runtime.cached`),
#: so a later turn reads it at the cache rate. Off unless written down until
#: `chat_pack` shows the cost fall.
CLAUDE_PROMPT_CACHING = bool(CONFIG.get("claude_prompt_caching", False))
#: More than one server process: chat streams register in the database so Stop
#: and "is this answer still being written?" reach every process. See
#: platform_core/agent_runtime/streaming.py.
SHARED_STREAMS = bool(CONFIG.get("shared_streams", False))
#: Where keyword search finds its candidate passages: "sources" cuts the best
#: hundred sources into passages per question, "chunks" asks the database for
#: stored passages (`platform_core/chunks.py`), and "auto" - the default since
#: the scorecard's Passage answers matched its Keyword answers exactly - takes
#: passages for an application only while every active source has current ones
#: (`chunks.complete`), and sources otherwise.
RETRIEVAL_CANDIDATES = CONFIG.get("retrieval_candidates", "auto")
#: "auto" searches embeddings by pgvector's index where it is installed and
#: holds them all (`vector_index`), else in memory; "memory" never uses it.
VECTOR_SEARCH = CONFIG.get("vector_search", "auto")
#: Where graph answers find their candidates: the published version's rows
#: (`graph_store.RowsGraph`, the default since the scorecard held them to
#: identical citations), or its JSON prepared in memory. A version not yet
#: recorded as rows, and a question with an embedding, still answer in memory.
GRAPH_CANDIDATES = CONFIG.get("graph_candidates", "rows")
#: Redis, when configured: chat answers stream through it so any process can
#: replay and follow them, and Stop and the API rate limit reach every process
#: (`platform_core/broker.py`). Its password is the mounted `redis_password`.
REDIS = CONFIG.get("redis", {})
# Where originals are kept: disk unless [originals] store = "s3" (originals.py).
ORIGINALS = CONFIG.get("originals", {})
# Traces to an OTLP collector; off without an [otel] table (telemetry.py).
OTEL = CONFIG.get("otel", {})
#: How long audit events and usage receipts are kept (platform_core/retention.py).
#: Empty keeps everything, which is the default.
RETENTION = CONFIG.get("retention", {})
#: How long a source-system permission check stands (platform_core/permissions.py).
PERMISSION_CHECKS = {**PERMISSION_HOURS, **CONFIG.get("permissions", {})}
#: Limits on paid model calls in flight (`platform_core/gateway.py`).
AI_GATEWAY = {**AI_GATEWAY_DEFAULTS, **CONFIG.get("ai_gateway", {})}
# How many files one import may take from a directory - a GitHub /tree/ link or
# a SharePoint folder. A knowledge base is not a mirror of a repository, so the
# walk stays bounded; the bound is configurable because what counts as a
# reasonable documentation set differs per deployment. Reaching it is reported,
# never silent.
IMPORT_MAX_FILES = CONFIG.get("import_max_files", 100)
# Non-secret identifiers for the SharePoint app registration. The client secret
# itself is mounted per application as sharepoint_APPLICATION_UUID.
SHAREPOINT_TENANT = CONFIG.get("sharepoint_tenant", "")
SHAREPOINT_CLIENT_ID = CONFIG.get("sharepoint_client_id", "")
#: Sign in with Microsoft Entra ID (OpenID Connect), pinned to one tenant. Empty
#: means the button is not offered. The client secret is mounted as
#: `entra_client_secret`. Signing in proves who someone is and grants nothing:
#: access still comes only from application grants. See platform_core/sso.py.
ENTRA_TENANT = CONFIG.get("entra_tenant", "").lower()
ENTRA_CLIENT_ID = CONFIG.get("entra_client_id", "").lower()
#: Give someone the tenant knows, but this platform does not, an account with no
#: access at all on their first sign-in. Off unless written down: by default an
#: administrator creates the account first and the first sign-in links to it.
ENTRA_CREATE_USERS = bool(CONFIG.get("entra_create_users", False))
#: Let the directory create, update and deactivate accounts over SCIM 2.0
#: (platform_core/scim.py), with the bearer token mounted as `scim_token`. Off
#: unless written down. It creates accounts and grants nothing.
SCIM_PROVISIONING = bool(CONFIG.get("scim_provisioning", False))
DEBUG = False
SECRET_DIRECTORY = CONFIG["secret_directory"]
#: Where a credential set in the browser is written. Empty means an operator has
#: provisioned no writable volume for it, and the Credentials screen says so
#: rather than offering a control that cannot work.
MANAGED_SECRET_DIRECTORY = CONFIG.get("managed_secret_directory", "")
#: One shared set of connector credentials, named only by connector (`jira`,
#: `git_read`, `git_write`, `servicenow`) and read by every application that has
#: no credential of its own. A demonstration convenience, deliberately trading
#: per-application isolation for one place to put them. Empty means unused.
CONNECTOR_SECRET_DIRECTORY = CONFIG.get("connector_secret_directory", "")
SECRET_KEY = read_secret(SECRET_DIRECTORY, "django_secret_key")
if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("The signing key must contain at least 50 random characters.")
#: The signing key before the current one, while sessions, reset links and
#: authenticator seeds (`platform_core/authenticator.py`) sealed under it are
#: still in use: mount it as `django_secret_key_previous` when rotating, and
#: remove it once they have been replaced. Absent, the usual case, means none.
SECRET_KEY_FALLBACKS = (
    [read_secret(SECRET_DIRECTORY, "django_secret_key_previous")]
    if (Path(SECRET_DIRECTORY) / "django_secret_key_previous").exists()
    else []
)
SITE_ADMIN_USER_ID = admin_identity()
ALLOWED_HOSTS = CONFIG["hosts"]
CSRF_TRUSTED_ORIGINS = CONFIG.get("csrf_origins", [])
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "axes",
    "platform_core",
]
MIDDLEWARE = [
    # First, so its span covers every other middleware; does nothing without [otel].
    "platform_core.telemetry.TelemetryMiddleware",
    "platform_core.middleware.RequestContextMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Binds a request under applications/<pk>/ to that application for row
    # security, and clears whatever was bound on the way out (tenancy.py).
    "platform_core.tenancy.TenantMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # Directly inside it, so it decides before what was shown is cleared.
    "platform_core.middleware.PopupMessagesMiddleware",
    # A platform administrator signed in by password with no authenticator app
    # reaches only the screen that adds one (authenticator.py).
    "platform_core.authenticator.RequireAuthenticatorMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "axes.middleware.AxesMiddleware",
    "platform_core.middleware.ResponsePolicyMiddleware",
    # While a presenter shows the sample workspace, nothing else of theirs can be
    # reached in that session (platform_core/presenting.py).
    "platform_core.presenting.PresentingMiddleware",
    # Remembers the application a page just opened, for the switcher's recents
    # (shortcuts.py). Last, so it only sees what the view itself answered.
    "platform_core.shortcuts.VisitMiddleware",
]
ROOT_URLCONF = "digitalbrain.urls"
WSGI_APPLICATION = "digitalbrain.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [ROOT / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
#: The role the migrate step creates for everything else to connect as
#: (platform_core/database_roles.py). Set only in the configuration that step
#: reads, which connects as the owner.
DATABASE_RUNTIME_USER = CONFIG.get("database", {}).get("runtime_user", "")
#: Which mounted file holds the password of the role this process connects as.
DATABASE_PASSWORD_SECRET = CONFIG.get("database", {}).get("password_secret", "database_password")
if PRODUCTION:
    db = CONFIG["database"]
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": db["name"],
            "USER": db["user"],
            "HOST": db["host"],
            "PORT": db.get("port", 5432),
            "PASSWORD": read_secret(SECRET_DIRECTORY, DATABASE_PASSWORD_SECRET),
            "OPTIONS": {
                "sslmode": "verify-full",
                "sslrootcert": db["sslrootcert"],
                "connect_timeout": 5,
                "options": "-c statement_timeout=10000 -c lock_timeout=5000",
            },
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
    }
elif CONFIG.get("database"):
    # Development against PostgreSQL: what CI runs the suite and the scorecard
    # on, because the advisory lane locks, SKIP LOCKED claims and full-text
    # indexes exist only there. The password is still a mounted file, never an
    # environment variable. The timeouts match production so a query that would
    # be cut off there fails here too; TLS is verified only when a CA is named,
    # since a local or CI server has none.
    db = CONFIG["database"]
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": db["name"],
            "USER": db["user"],
            "HOST": db["host"],
            "PORT": db.get("port", 5432),
            "PASSWORD": read_secret(SECRET_DIRECTORY, DATABASE_PASSWORD_SECRET),
            "OPTIONS": {
                **(
                    {"sslmode": "verify-full", "sslrootcert": db["sslrootcert"]}
                    if db.get("sslrootcert")
                    else {"sslmode": "prefer"}
                ),
                "connect_timeout": 5,
                "options": "-c statement_timeout=10000 -c lock_timeout=5000",
            },
            # As in production. Without them every request opened a connection of
            # its own, which is not what is deployed and not what CI should
            # measure. The test runner sets both back: a test's threads would
            # leave connections open on the database it has to drop.
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ROOT / ".runtime/local.sqlite3",
            # IMMEDIATE takes the write lock when a transaction begins. Deferred,
            # a transaction that reads first (every grant re-check does) and
            # then writes is refused at once with "database is locked" whenever
            # a worker lane committed in between: under WAL its snapshot is
            # stale, and SQLite will not apply the busy timeout to that upgrade.
            # A 27-file folder upload failed on its twelfth file this way while
            # the first eleven were already converting.
            "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE"},
        }
    }
AUTH_USER_MODEL = "platform_core.User"
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 14},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=15)
AXES_LOCKOUT_PARAMETERS = ["username", "ip_address"]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = "registration/locked.html"
AXES_SENSITIVE_PARAMETERS = ["username", "password", "ip_address"]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 1800
#: A reset link a platform administrator issues works once, for a day.
PASSWORD_RESET_TIMEOUT = 86400
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_SECURE = PRODUCTION
CSRF_COOKIE_SECURE = PRODUCTION
SECURE_SSL_REDIRECT = PRODUCTION
SECURE_HSTS_SECONDS = 31536000 if PRODUCTION else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = PRODUCTION
SECURE_HSTS_PRELOAD = PRODUCTION
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
if CONFIG.get("trust_proxy", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
DATA_UPLOAD_MAX_MEMORY_SIZE = 22 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
# Django refuses a request with more than 100 files before any form sees it. A
# folder upload may carry up to documents.MAX_FOLDER_FILES; the forms enforce
# their own, smaller caps.
DATA_UPLOAD_MAX_NUMBER_FILES = 210
FILE_UPLOAD_PERMISSIONS = 0o600
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o700
# Tests must not read the operator's shared connector folder: a file there
# would make every "not set" assertion depend on the machine running them.
TEST_RUNNER = "digitalbrain.test_runner.HermeticRunner"
STATIC_URL = "/static/"
STATIC_ROOT = ROOT / "staticfiles"
STATICFILES_DIRS = [ROOT / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        "OPTIONS": {"file_permissions_mode": 0o644, "directory_permissions_mode": 0o755},
    },
}
WHITENOISE_USE_FINDERS = not PRODUCTION
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"safe_json": {"()": "platform_core.observability.SafeJsonFormatter"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "safe_json"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "digitalbrain.requests": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "axes": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

if not PRODUCTION:
    # The database, secrets and logs of a development checkout live here.
    #
    # A fresh clone has no .runtime, and neither does a Docker build context:
    # it holds uploaded documents and the local database, so it is correctly
    # excluded from both git and the image. Created here because this is where
    # the dependency is introduced. Production configures no file handler at
    # all and reaches none of this, which is why a read-only root filesystem is
    # still fine there.
    (ROOT / ".runtime/logs").mkdir(parents=True, exist_ok=True)
    LOGGING["handlers"]["rotating"] = {
        # One set of files a process: see the module for what sharing one lost.
        "class": "digitalbrain.local_logging.ProcessLogHandler",
        "formatter": "safe_json",
        "filename": str(ROOT / ".runtime/logs/events.jsonl"),
        "maxBytes": 5 * 1024 * 1024,
        "backupCount": 3,
        "encoding": "utf-8",
    }
    LOGGING["loggers"]["digitalbrain.requests"]["handlers"] = ["rotating"]
