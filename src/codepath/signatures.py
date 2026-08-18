"""Catalog that turns a dotted call name into a labelled side effect.

Two lookups happen for every unresolved (non-project) call:

1. ``root_kind`` maps the import root — ``requests``, ``openai``, ``boto3`` — to a
   coarse effect kind. This catches the long tail without enumerating methods.
2. ``EXACT`` pins specific names that matter regardless of root, such as
   ``os.system`` or the builtin ``eval``.

Keep entries cheap: this table is consulted once per unresolved call site.
"""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

# root module -> (kind, provider)
LIBRARY_ROOTS: Dict[str, Tuple[str, str]] = {
    # --- outbound HTTP -----------------------------------------------------
    "requests": ("http", "requests"),
    "httpx": ("http", "httpx"),
    "aiohttp": ("http", "aiohttp"),
    "urllib": ("http", "urllib"),
    "urllib3": ("http", "urllib3"),
    "http": ("http", "http.client"),
    "websockets": ("http", "websockets"),
    "websocket": ("http", "websocket"),
    "grpc": ("http", "grpc"),
    "requests_oauthlib": ("http", "oauth"),
    # --- model providers ---------------------------------------------------
    "openai": ("llm", "openai"),
    "anthropic": ("llm", "anthropic"),
    "cohere": ("llm", "cohere"),
    "mistralai": ("llm", "mistral"),
    "groq": ("llm", "groq"),
    "together": ("llm", "together"),
    "ollama": ("llm", "ollama"),
    "replicate": ("llm", "replicate"),
    "google": ("cloud", "google"),  # refined below by EXACT/PREFIX rules
    "vertexai": ("llm", "vertex"),
    "langchain": ("llm", "langchain"),
    "langchain_core": ("llm", "langchain"),
    "langchain_community": ("llm", "langchain"),
    "langchain_openai": ("llm", "langchain"),
    "langchain_anthropic": ("llm", "langchain"),
    "langgraph": ("llm", "langgraph"),
    "llama_index": ("llm", "llamaindex"),
    "haystack": ("llm", "haystack"),
    "instructor": ("llm", "instructor"),
    "litellm": ("llm", "litellm"),
    "dspy": ("llm", "dspy"),
    "crewai": ("llm", "crewai"),
    "autogen": ("llm", "autogen"),
    "mcp": ("llm", "mcp"),
    # --- ML ---------------------------------------------------------------
    "torch": ("ml", "torch"),
    "tensorflow": ("ml", "tensorflow"),
    "transformers": ("ml", "transformers"),
    "sentence_transformers": ("ml", "sentence-transformers"),
    "sklearn": ("ml", "scikit-learn"),
    "onnxruntime": ("ml", "onnx"),
    # --- datastores --------------------------------------------------------
    "sqlalchemy": ("db", "sqlalchemy"),
    "sqlite3": ("db", "sqlite"),
    "psycopg": ("db", "postgres"),
    "psycopg2": ("db", "postgres"),
    "asyncpg": ("db", "postgres"),
    "pymysql": ("db", "mysql"),
    "MySQLdb": ("db", "mysql"),
    "pymongo": ("db", "mongodb"),
    "motor": ("db", "mongodb"),
    "redis": ("cache", "redis"),
    "aioredis": ("cache", "redis"),
    "memcache": ("cache", "memcached"),
    "elasticsearch": ("db", "elasticsearch"),
    "opensearchpy": ("db", "opensearch"),
    "peewee": ("db", "peewee"),
    "tortoise": ("db", "tortoise"),
    "duckdb": ("db", "duckdb"),
    "chromadb": ("db", "chroma"),
    "pinecone": ("db", "pinecone"),
    "qdrant_client": ("db", "qdrant"),
    "weaviate": ("db", "weaviate"),
    "lancedb": ("db", "lancedb"),
    "faiss": ("db", "faiss"),
    "supabase": ("db", "supabase"),
    # --- cloud -------------------------------------------------------------
    "boto3": ("cloud", "aws"),
    "botocore": ("cloud", "aws"),
    "aioboto3": ("cloud", "aws"),
    "azure": ("cloud", "azure"),
    "firebase_admin": ("cloud", "firebase"),
    "kubernetes": ("cloud", "kubernetes"),
    "docker": ("cloud", "docker"),
    # --- queues / streaming ------------------------------------------------
    "celery": ("queue", "celery"),
    "kafka": ("queue", "kafka"),
    "confluent_kafka": ("queue", "kafka"),
    "pika": ("queue", "rabbitmq"),
    "kombu": ("queue", "kombu"),
    "rq": ("queue", "rq"),
    "dramatiq": ("queue", "dramatiq"),
    # --- third-party product APIs -----------------------------------------
    "stripe": ("api", "stripe"),
    "twilio": ("api", "twilio"),
    "sendgrid": ("api", "sendgrid"),
    "slack_sdk": ("api", "slack"),
    "slack": ("api", "slack"),
    "discord": ("api", "discord"),
    "github": ("api", "github"),
    "gitlab": ("api", "gitlab"),
    "jira": ("api", "jira"),
    "notion_client": ("api", "notion"),
    "shopify": ("api", "shopify"),
    "plaid": ("api", "plaid"),
    "algolia": ("api", "algolia"),
    "posthog": ("api", "posthog"),
    "sentry_sdk": ("api", "sentry"),
    "segment": ("api", "segment"),
    # --- process / filesystem / net ---------------------------------------
    "subprocess": ("process", "subprocess"),
    "multiprocessing": ("process", "multiprocessing"),
    "shutil": ("fs", "shutil"),
    "socket": ("net", "socket"),
    "smtplib": ("net", "smtp"),
    "ftplib": ("net", "ftp"),
    "paramiko": ("net", "ssh"),
    # --- crypto / secrets --------------------------------------------------
    "hashlib": ("crypto", "hashlib"),
    "hmac": ("crypto", "hmac"),
    "secrets": ("crypto", "secrets"),
    "cryptography": ("crypto", "cryptography"),
    "jwt": ("crypto", "jwt"),
    "nacl": ("crypto", "nacl"),
    "bcrypt": ("crypto", "bcrypt"),
}

# dotted prefixes that override the coarse root mapping
PREFIX_OVERRIDES: Dict[str, Tuple[str, str]] = {
    "google.generativeai": ("llm", "gemini"),
    "google.genai": ("llm", "gemini"),
    "google.cloud": ("cloud", "gcp"),
    "google.auth": ("cloud", "gcp"),
    "django.db": ("db", "django-orm"),
    "django.core.mail": ("net", "smtp"),
    "os.environ": ("env", "os.environ"),
    "os.path": ("", ""),  # pure path math, not an effect
    "http.client": ("http", "http.client"),
    "urllib.parse": ("", ""),  # string munging, not a network call
    # constructing a Path is not I/O; only the operations below are
    "pathlib": ("", ""),
    "tempfile": ("", ""),
}

# exact dotted names, checked before roots
EXACT: Dict[str, Tuple[str, str]] = {
    "os.system": ("process", "os"),
    "os.popen": ("process", "os"),
    "os.execv": ("process", "os"),
    "os.execve": ("process", "os"),
    "os.spawnl": ("process", "os"),
    "os.fork": ("process", "os"),
    "os.remove": ("fs", "os"),
    "os.unlink": ("fs", "os"),
    "os.rmdir": ("fs", "os"),
    "os.makedirs": ("fs", "os"),
    "os.mkdir": ("fs", "os"),
    "os.rename": ("fs", "os"),
    "os.walk": ("fs", "os"),
    "os.listdir": ("fs", "os"),
    "os.getenv": ("env", "os"),
    "os.environ.get": ("env", "os"),
    "os.putenv": ("env", "os"),
    "dotenv.load_dotenv": ("env", "dotenv"),
    "load_dotenv": ("env", "dotenv"),
    "open": ("fs", "builtin"),
    "input": ("io", "builtin"),
    "print": ("", ""),  # noise
    # the Path operations that actually touch a disk
    "pathlib.Path.write_text": ("fs", "pathlib"),
    "pathlib.Path.write_bytes": ("fs", "pathlib"),
    "pathlib.Path.read_text": ("fs", "pathlib"),
    "pathlib.Path.read_bytes": ("fs", "pathlib"),
    "pathlib.Path.open": ("fs", "pathlib"),
    "pathlib.Path.mkdir": ("fs", "pathlib"),
    "pathlib.Path.unlink": ("fs", "pathlib"),
    "pathlib.Path.rmdir": ("fs", "pathlib"),
    "pathlib.Path.rename": ("fs", "pathlib"),
    "pathlib.Path.touch": ("fs", "pathlib"),
    "tempfile.mkstemp": ("fs", "tempfile"),
    "tempfile.mkdtemp": ("fs", "tempfile"),
    "tempfile.NamedTemporaryFile": ("fs", "tempfile"),
    "tempfile.TemporaryDirectory": ("fs", "tempfile"),
}

# builtins that are never interesting as effects
IGNORED_CALLS = {
    "len", "range", "print", "str", "int", "float", "bool", "list", "dict", "set",
    "tuple", "sorted", "enumerate", "zip", "map", "filter", "sum", "min", "max",
    "abs", "round", "isinstance", "issubclass", "getattr", "setattr", "hasattr",
    "super", "type", "repr", "format", "any", "all", "next", "iter", "reversed",
    "join", "append", "extend", "get", "items", "keys", "values", "split", "strip",
    "lower", "upper", "replace", "startswith", "endswith", "add", "update", "pop",
    "format_map", "copy", "deepcopy", "dumps", "loads", "dump", "load",
}

# HTTP-ish verbs, used to pick a nicer label for generic clients
HTTP_VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "send"}

URL_RE = re.compile(r"""https?://[^\s'"<>)]+""")


def classify(dotted: str) -> Optional[Tuple[str, str]]:
    """Return ``(kind, provider)`` for an unresolved dotted call, or None."""
    if not dotted:
        return None
    if dotted in EXACT:
        kind, provider = EXACT[dotted]
        return (kind, provider) if kind else None
    for prefix, val in PREFIX_OVERRIDES.items():
        if dotted == prefix or dotted.startswith(prefix + "."):
            return val if val[0] else None
    root = dotted.split(".", 1)[0]
    hit = LIBRARY_ROOTS.get(root)
    if hit:
        return hit
    return None


def find_url(fragments) -> Optional[str]:
    """Pick the first literal URL out of a call's string arguments."""
    for frag in fragments:
        if not frag:
            continue
        m = URL_RE.search(frag)
        if m:
            return m.group(0).rstrip(".,;")
    for frag in fragments:
        if frag and frag.startswith("/") and len(frag) < 120:
            return frag
    return None


# ---------------------------------------------------------------------------
# inbound routes
# ---------------------------------------------------------------------------

# decorator dotted-suffix -> (framework, method)
ROUTE_DECORATORS: Dict[str, Tuple[str, str]] = {
    "route": ("web", "ANY"),
    "get": ("web", "GET"),
    "post": ("web", "POST"),
    "put": ("web", "PUT"),
    "patch": ("web", "PATCH"),
    "delete": ("web", "DELETE"),
    "head": ("web", "HEAD"),
    "options": ("web", "OPTIONS"),
    "websocket": ("web", "WS"),
    "command": ("cli", "CLI"),
    "group": ("cli", "CLI"),
    "task": ("worker", "TASK"),
    "shared_task": ("worker", "TASK"),
    "periodic_task": ("worker", "CRON"),
    "on_event": ("web", "EVENT"),
    "middleware": ("web", "MIDDLEWARE"),
    "exception_handler": ("web", "ERROR"),
    "tool": ("agent", "TOOL"),
    "step": ("worker", "STEP"),
    "callback": ("cli", "CALLBACK"),
    "fixture": ("test", "FIXTURE"),
    "handler": ("worker", "HANDLER"),
    "listener": ("worker", "EVENT"),
    "subscribe": ("worker", "EVENT"),
    "event": ("worker", "EVENT"),
    "cron": ("worker", "CRON"),
    "scheduled": ("worker", "CRON"),
}

# decorators that mean "something outside this repo calls it" even without a path
FRAMEWORK_MARKERS = (
    "app.",
    "router.",
    "api.",
    "bp.",
    "blueprint.",
    "cli.",
    "click.",
    "typer.",
    "celery.",
    "flask.",
    "fastapi.",
    "starlette.",
    "django.",
    "pytest.",
    "mcp.",
    "server.",
    "bot.",
    "dp.",
    "scheduler.",
)

# decorators that mark a function as intentionally uncalled
EXEMPT_DECORATORS = {
    "abstractmethod",
    "abc.abstractmethod",
    "overload",
    "typing.overload",
    "singledispatch",
    "singledispatchmethod",
    "register",
    "override",
    "property",
    "setter",
    "getter",
    "deleter",
    "cached_property",
    "staticmethod",
    "classmethod",
    "dataclass",
    "validator",
    "field_validator",
    "model_validator",
    "root_validator",
    "hookimpl",
    "pytest.fixture",
    "fixture",
    "contextmanager",
    "atexit.register",
}

# base classes whose methods are called by a framework, not by this repo
FRAMEWORK_BASES = {
    "BaseModel", "Enum", "IntEnum", "StrEnum", "Protocol", "ABC", "TypedDict",
    "NamedTuple", "Exception", "BaseException", "Thread", "Process", "TestCase",
    "IsolatedAsyncioTestCase", "Model", "Serializer", "Form", "View", "APIView",
    "Command", "Migration", "Config", "Meta", "Node", "Agent", "Tool", "Chain",
    "Callback", "Middleware", "Session", "Base", "Handler",
}

# method names invoked by frameworks / the interpreter
FRAMEWORK_METHODS = {
    "setUp", "tearDown", "setUpClass", "tearDownClass", "run", "handle", "main",
    "execute", "dispatch", "get_queryset", "get_context_data", "validate",
    "clean", "save", "delete", "form_valid", "to_representation", "to_internal_value",
    "default", "on_message", "on_ready", "on_error", "on_close", "on_open",
    "visit", "generic_visit", "emit", "filter", "format", "close", "flush",
    "__enter__", "__exit__", "__aenter__", "__aexit__", "__call__", "__iter__",
}


# ---------------------------------------------------------------------------
# risk patterns
# ---------------------------------------------------------------------------

RISK_CALLS: Dict[str, Tuple[str, str, str]] = {
    # dotted -> (code, severity, message)
    "eval": ("eval-use", "high", "eval() executes arbitrary expressions"),
    "exec": ("exec-use", "high", "exec() executes arbitrary code"),
    "os.system": ("shell-exec", "high", "os.system() runs a shell command string"),
    "os.popen": ("shell-exec", "high", "os.popen() runs a shell command string"),
    "pickle.loads": ("unsafe-deserialize", "high", "pickle.loads() on untrusted bytes is RCE"),
    "pickle.load": ("unsafe-deserialize", "high", "pickle.load() on untrusted data is RCE"),
    "marshal.loads": ("unsafe-deserialize", "high", "marshal.loads() is unsafe on untrusted data"),
    "yaml.load": ("unsafe-yaml", "medium", "yaml.load() without SafeLoader executes tags"),
    "input": ("blocking-input", "low", "input() blocks — surprising inside a library or handler"),
    "tempfile.mktemp": ("insecure-temp", "medium", "mktemp() is racy; use mkstemp()"),
    "random.random": ("weak-random", "low", "random is not cryptographically secure"),
    "hashlib.md5": ("weak-hash", "low", "MD5 is unsuitable for security use"),
    "hashlib.sha1": ("weak-hash", "low", "SHA-1 is unsuitable for security use"),
    "assert": ("assert-guard", "low", "asserts vanish under python -O"),
}

RISK_KWARGS: Dict[str, Tuple[str, str, str]] = {
    # "kwarg=value" -> (code, severity, message)
    "verify=False": ("tls-disabled", "high", "TLS certificate verification disabled"),
    "shell=True": ("shell-injection", "high", "shell=True passes the command through a shell"),
    "check=False": ("ignored-exit", "low", "subprocess exit status ignored"),
    "debug=True": ("debug-on", "medium", "debug mode enabled in source"),
    "ssl_verify=False": ("tls-disabled", "high", "TLS certificate verification disabled"),
}
