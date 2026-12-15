"""Search embeddings by an index in PostgreSQL, where pgvector is installed.

`embeddings.py` searches by exact cosine in this process: every question reads
the application's whole matrix of stored vectors. That is fast for thousands
and costs memory for each process past `graph_scale.MAX_VECTORS`. Where the
database has the pgvector extension, the same vectors are also kept in a
`vector` column on `platform_core_embedding` with an HNSW index per vector size
(`ensure`), and a question asks the database for its nearest rows instead
(`nearest`): the result is what `embeddings.nearest` would choose, from an
approximate index, so near the top it can differ by a row.

Nothing else changes. A vector still only chooses starting points; every hit
is re-read and verified against its live source as before. The column and its
indexes are DDL, which the runtime role cannot run, so `ensure` runs as the
owner - in `apply_migrations` on every deploy and `manage.py vector_index` -
and does nothing where pgvector is not installed, on SQLite, or with
`vector_search = "memory"`. A search falls back to memory whenever the index
cannot answer exactly that question: no column, no index for the vector's
size, or a row of the application's not yet copied into the column (`fill`
copies new rows as they are stored; `fill_step` catches up older ones a batch
at a time in the maintenance lane). Row security applies to the query as to
any other: it runs on the request's connection, bound to its application.

The column is outside Django's models, like `search_vector`: Django neither
reads nor writes it, and deleting a row deletes its copy.
"""

import logging
import threading

from django.conf import settings
from django.db import connection, transaction

logger = logging.getLogger(__name__)

TABLE = "platform_core_embedding"
COLUMN = "embedding"
#: HNSW indexes vectors up to 2,000 dimensions; larger ones stay in memory.
MAX_DIMENSIONS = 2000
#: Sizes indexed even before a row of them is stored: the provider's size
#: (`embeddings.DIMENSIONS`) and the common local models'.
DEFAULT_DIMENSIONS = (384, 512, 768, 1024)
#: Candidates the index considers a query; more is closer to exact and slower.
EF_SEARCH = 200
#: Rows copied into the column a maintenance step.
BATCH = 500
#: Rows copied a statement.
CHUNK = 200

_state = {}
_lock = threading.Lock()


def enabled():
    return getattr(settings, "VECTOR_SEARCH", "auto") != "memory"


def _index_name(dimensions):
    return f"platform_core_embedding_hnsw_{int(dimensions)}"


def _literal(vector):
    """pgvector's text form of a vector: [0.1,0.2,...]."""
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"


def status(using=None):
    """(column present, extension version, indexed sizes) - read once a process.

    Never raises: a database that cannot answer reads as no index.
    """
    conn = using or connection
    if conn.vendor != "postgresql":
        return False, None, frozenset()
    key = conn.alias
    with _lock:
        if key in _state:
            return _state[key]
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            row = cursor.fetchone()
            version = row[0] if row else None
            cursor.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_name = %s "
                "AND column_name = %s",
                [TABLE, COLUMN],
            )
            column = cursor.fetchone() is not None
            cursor.execute(
                "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE i.indisvalid AND c.relname LIKE %s",
                ["platform_core_embedding_hnsw_%"],
            )
            sizes = frozenset(int(name.rsplit("_", 1)[1]) for (name,) in cursor.fetchall())
    except Exception as failure:  # an index that cannot be read is no index
        logger.warning(
            "vector_index_unreadable",
            extra={"event": "vector_index_unreadable", "exception_type": type(failure).__name__},
        )
        return False, None, frozenset()
    found = (column and version is not None, version, sizes)
    with _lock:
        _state[key] = found
    return found


def forget():
    """Read the index's state again on the next search (after `ensure`, in tests)."""
    with _lock:
        _state.clear()


def ensure(using=None, concurrently=False):
    """Create the extension, the column and an index for each size. Owner only.

    Returns lines saying what was done or why nothing was. Idempotent; never
    drops anything.
    """
    conn = using or connection
    if conn.vendor != "postgresql":
        return ["Vector index: not PostgreSQL, embeddings are searched in memory."]
    if not enabled():
        return ['Vector index: vector_search = "memory", nothing made.']
    done = []
    # CONCURRENTLY cannot run inside a transaction (a test's, or a caller's).
    concurrently = concurrently and not conn.in_atomic_block
    with conn.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
        if cursor.fetchone() is None:
            forget()
            return ["Vector index: pgvector is not installed here; searching in memory."]
        if not _extension_ready(cursor):
            # An owner that is not a superuser cannot create an untrusted
            # extension: say so and make nothing, as with no pgvector at all,
            # rather than fail every migration after it.
            forget()
            return [
                "Vector index: pgvector is available but not created in this database, "
                "and this owner cannot create it; searching in memory. A superuser "
                "runs CREATE EXTENSION vector once."
            ]
        cursor.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} vector")
        cursor.execute(f"SELECT DISTINCT dimensions FROM {TABLE}")
        sizes = {int(size) for (size,) in cursor.fetchall()} | set(DEFAULT_DIMENSIONS)
        for size in sorted(size for size in sizes if 0 < size <= MAX_DIMENSIONS):
            name = _index_name(size)
            cursor.execute(
                "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relname = %s",
                [name],
            )
            found = cursor.fetchone()
            if found and found[0]:
                continue
            if found:
                # A concurrent build that failed leaves an invalid index behind,
                # which answers nothing: drop it and build it again.
                cursor.execute(f"DROP INDEX {'CONCURRENTLY ' if concurrently else ''}{name}")
            # A partial expression index per size: the column holds vectors of
            # every size, and HNSW needs one. Its expression and predicate must
            # be written exactly as `nearest` writes them, or it is not used.
            cursor.execute(
                f"CREATE INDEX {'CONCURRENTLY ' if concurrently else ''}{name} ON {TABLE} "
                f"USING hnsw (({COLUMN}::vector({size})) vector_ip_ops) "
                f"WHERE dimensions = {size}"
            )
            done.append(size)
    forget()
    copied = fill_all(using=conn)
    lines = [f"Vector index: pgvector {status(conn)[1]}, sizes indexed "
             f"{', '.join(str(size) for size in sorted(status(conn)[2])) or 'none'}."]
    if done:
        lines.append(f"Vector index: made {', '.join(str(size) for size in done)}.")
    if copied:
        lines.append(f"Vector index: copied {copied} stored vectors into the column.")
    if conn.in_atomic_block:
        # Made inside the caller's transaction (a test's, or a command's), which
        # may still roll the column and indexes back: keep no reading of them,
        # so the next search asks the catalogue again rather than for a column
        # that is gone.
        forget()
    return lines


def _extension_ready(cursor):
    """True once the extension exists here, creating it when this role may."""
    cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
    if cursor.fetchone() is not None:
        return True
    # Asked first, never tried: a refused CREATE would abort the transaction
    # the caller is in. A superuser may; anyone else only a trusted extension,
    # with CREATE on the database.
    cursor.execute(
        "SELECT r.rolsuper OR (COALESCE(v.trusted, false) "
        "AND has_database_privilege(current_database(), 'CREATE')) "
        "FROM pg_roles r LEFT JOIN pg_available_extension_versions v "
        "ON v.name = 'vector' AND v.version = "
        "(SELECT default_version FROM pg_available_extensions WHERE name = 'vector') "
        "WHERE r.rolname = current_user"
    )
    row = cursor.fetchone()
    if not (row and row[0]):
        return False
    cursor.execute("CREATE EXTENSION IF NOT EXISTS vector")
    return True


def fill(ids, using=None):
    """Copy these rows' vectors into the column. Returns how many were copied."""
    conn = using or connection
    if not ids or not status(conn)[0]:
        return 0
    from .models import Embedding

    copied = 0
    ids = list(ids)
    for start in range(0, len(ids), CHUNK):
        rows = list(
            Embedding.objects.using(conn.alias)
            .filter(pk__in=ids[start : start + CHUNK])
            .values_list("pk", "vector")
        )
        copied += _write(conn, rows)
    return copied


def _write(conn, rows):
    import numpy as np

    if not rows:
        return 0
    values = []
    params = []
    for pk, data in rows:
        values.append("(%s::uuid, %s::vector)")
        params += [str(pk), _literal(np.frombuffer(bytes(data), dtype="<f4"))]
    with conn.cursor() as cursor:
        cursor.execute(
            f"UPDATE {TABLE} AS e SET {COLUMN} = v.vec FROM (VALUES {', '.join(values)}) "
            "AS v(id, vec) WHERE e.id = v.id",
            params,
        )
        return cursor.rowcount


def _unfilled(conn, limit):
    with conn.cursor() as cursor:
        cursor.execute(
            f"SELECT id, vector FROM {TABLE} WHERE {COLUMN} IS NULL LIMIT %s", [limit]
        )
        return cursor.fetchall()


def fill_all(using=None):
    conn = using or connection
    if not status(conn)[0]:
        return 0
    copied = 0
    while True:
        rows = _unfilled(conn, BATCH)
        if not rows:
            return copied
        copied += _write(conn, rows)


def fill_step():
    """A maintenance step: copy a batch of stored vectors; True while some were left."""
    if connection.vendor != "postgresql" or not enabled() or not status()[0]:
        return False
    with transaction.atomic():
        copied = _write(connection, _unfilled(connection, BATCH))
    if copied:
        logger.info("vectors indexed", extra={"event": "vectors_indexed", "count": copied})
    return bool(copied)


def nearest(app_id, model, kind, vector, limit, floor):
    """[(digest, entry id, offset, score)] best first above `floor`, or None.

    None means the index cannot answer this exactly as memory would - not
    PostgreSQL, switched off, no column, no index for this size, or a row of
    this application's not yet copied - and the caller searches in memory.
    """
    if connection.vendor != "postgresql" or not enabled():
        return None
    ready, version, sizes = status()
    size = int(len(vector))
    if not ready or size not in sizes:
        return None
    literal = _literal(vector)
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            f"SELECT 1 FROM {TABLE} WHERE application_id = %s AND model = %s AND kind = %s "
            f"AND dimensions = {size} AND {COLUMN} IS NULL LIMIT 1",
            [str(app_id), model, kind],
        )
        if cursor.fetchone():
            return None
        cursor.execute(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}")
        if version and tuple(int(part) for part in version.split(".")[:2]) >= (0, 8):
            # The application filter is applied as the index is read, so a small
            # application among large ones still gets its own nearest rows.
            cursor.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        cursor.execute(
            f"SELECT digest, entry_id, \"offset\", "
            f"-({COLUMN}::vector({size}) <#> %s::vector({size})) AS score "
            f"FROM {TABLE} WHERE application_id = %s AND model = %s AND kind = %s "
            f"AND dimensions = {size} "
            f"ORDER BY {COLUMN}::vector({size}) <#> %s::vector({size}) LIMIT %s",
            [literal, str(app_id), model, kind, literal, int(limit)],
        )
        rows = cursor.fetchall()
    rows.sort(key=lambda row: -row[3])
    return [row for row in rows if row[3] >= floor]


def indexed():
    """Whether searches can use the index at all here (for `graph_scale`)."""
    return connection.vendor == "postgresql" and enabled() and bool(status()[2]) and status()[0]
