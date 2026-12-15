"""
Vector store backends. ONE small interface, two implementations:

    PgVectorStore  - PostgreSQL + pgvector. Hybrid search = vector ranking + full-text ranking, merged with
                     Reciprocal Rank Fusion (RRF). This is the production backend.
    LocalStore     - in-memory keyword search (demo mode, no database needed).

Pick one with VECTOR_BACKEND in .env. The rest of the app only talks to `search.py`, never to these classes.

Row format used everywhere (one row = one text chunk):
    {id, doc_id, project_id, text, source, page, section, doc_type, category, embedding}

Design notes (pgvector)
  * One table per logical index (see INDEXES). Text lives in `content`; `tsv` is a generated full-text column.
  * Customer isolation: `project_id` is filtered in SQL on every customer-index query.
  * Company knowledge and customer RFPs are filtered by project_id. Project-scoped vector reads use exact scans because an
    ANN index combined with a WHERE project_id filter can silently return too few rows.
  * Embeddings are optional. If no embedding deployment is configured, rows are stored without a vector and search is full-text only.
  * Table names come from the fixed INDEXES tuple (validated in _table), never from user input.
"""
import logging, re
from . import config

log = logging.getLogger(__name__)

COMPANY = "company-knowledge-index"        # global knowledge base (past proposals, client docs ...)
CUSTOMER = "customer-rfp-index"            # the client RFP of ONE project (always filtered by project_id)
INDEXES = (COMPANY, CUSTOMER, "proposal-evidence-index")
ANN_MAX_DIMS = 2000                        # pgvector's HNSW / IVFFlat limit for the `vector` type


def _tok(s):
    return set(re.findall(r"[a-z0-9]{3,}", s.lower()))


def _hit(row, score, backend):
    """Common shape returned to the agents."""
    return {"chunk_id": row.get("chunk_id") or row.get("id"), "text": row["text"], "source": row["source"],
            "section": row.get("section"), "page": row.get("page"),
            "doc_type": row.get("doc_type"), "category": row.get("category"), "doc_id": row.get("doc_id"),
            "project_id": row.get("project_id"), "project_name": row.get("project_name"),
            "score": round(score, 4), "backend": backend}


# ----------------------------------------------------------------------------------------------
class LocalStore:
    uses_embeddings = False                 # keyword only, so no embedding call is made

    def __init__(self):
        self.rows: dict[str, list[dict]] = {i: [] for i in INDEXES}

    def create(self): pass

    def drop_all(self):
        self.rows = {i: [] for i in INDEXES}

    def health(self): return {"ok": True, "backend": "local"}

    def add(self, index, rows):
        self.rows[index] += rows

    def delete(self, index, doc_id=None, project_id=None):
        self.rows[index] = [r for r in self.rows[index]
                            if not ((doc_id and r.get("doc_id") == doc_id) or (project_id and r.get("project_id") == project_id))]

    def search(self, index, query, qvec, top, project_id=None, project_ids=None):
        q = _tok(query)
        if project_ids is not None:
            allowed = set(project_ids)
            pool = [r for r in self.rows[index] if r.get("project_id") in allowed]
        else:
            pool = [r for r in self.rows[index] if not project_id or r.get("project_id") == project_id]
        scored = sorted(((len(q & _tok(r["text"])) / (len(q) or 1), r) for r in pool), key=lambda x: -x[0])
        return [_hit(r, s, "local-keyword") for s, r in scored[:top] if s > 0]

    def filter_by_doc_type(self, index, doc_type, project_ids):
        allowed = set(project_ids)
        rows = [r for r in self.rows[index]
                if r.get("project_id") in allowed and r.get("doc_type") == doc_type]
        rows.sort(key=lambda r: (r.get("project_id") or "", r.get("source") or "", r.get("id") or ""))
        return [_hit(row, 0, "local-keyword") for row in rows]


# ----------------------------------------------------------------------------------------------
def vec_literal(v) -> str:
    """Python list of floats -> pgvector text literal '[0.1,0.2,...]' (sent as a parameter and cast with ::vector)."""
    return "[" + ",".join(f"{float(x):.8g}" for x in v) + "]"


def or_tsquery(query: str, max_terms: int = 32) -> str:
    """Natural-language text -> an OR tsquery string ('foo | bar | baz').
    websearch_to_tsquery / plainto_tsquery AND every word together, so a long RFP sentence matches nothing; OR + ts_rank
    keeps recall high and lets ranking decide. Only [a-z0-9] tokens are emitted, so the string is safe for to_tsquery."""
    two_letter_terms = {"ai", "ml", "bi", "it", "hr", "ui", "db", "id", "qa", "ap", "ar"}
    seen, out = set(), []
    for t in re.findall(r"[a-z0-9]{2,}", query.lower()):
        if len(t) == 2 and t not in two_letter_terms:
            continue
        if t not in seen:
            seen.add(t); out.append(t)
    return " | ".join(out[:max_terms])


def rrf_merge(rankings: list[list[tuple]], top: int, k: int = 60) -> list[tuple]:
    """Reciprocal Rank Fusion. Each ranking is an ordered list of row tuples whose first item is the id.
    Returns [(score, row)] best first. k=60 is the constant from the original RRF paper."""
    scores, rows = {}, {}
    for ranking in rankings:
        for rank, r in enumerate(ranking):
            scores[r[0]] = scores.get(r[0], 0.0) + 1.0 / (k + rank + 1)
            rows.setdefault(r[0], r)
    best = sorted(scores, key=lambda i: (-scores[i], i))[:top]
    return [(scores[i], rows[i]) for i in best]


class PgVectorStore:
    """PostgreSQL + pgvector. Needs the `psycopg[binary,pool]` package and a Postgres with the pgvector extension
    (the `pgvector/pgvector` Docker image has it; see docker-compose.yml)."""

    def __init__(self, pool=None):
        self._pool = pool                   # injectable for tests

    # -- connection handling ------------------------------------------------------------------
    @property
    def uses_embeddings(self) -> bool:
        return config.EMBEDDINGS_ENABLED

    def _get_pool(self):
        if self._pool is None:
            import psycopg
            from psycopg_pool import ConnectionPool
            try:                            # the extension must exist before connections are used
                with psycopg.connect(config.PG_DSN, autocommit=True) as c:
                    c.execute("CREATE EXTENSION IF NOT EXISTS vector")
            except psycopg.errors.InsufficientPrivilege as e:
                raise RuntimeError("The database user may not CREATE EXTENSION vector. Ask a DBA to run "
                                   "'CREATE EXTENSION vector;' once, or use a superuser / the pgvector Docker image.") from e
            self._pool = ConnectionPool(config.PG_DSN, min_size=1, max_size=config.PG_POOL_MAX, open=True,
                                        kwargs={"autocommit": False})
        return self._pool

    @staticmethod
    def _table(index: str) -> str:
        if index not in INDEXES:
            raise ValueError(f"Unknown index '{index}'")
        return index.replace("-", "_")      # "company-knowledge-index" -> company_knowledge_index

    # -- schema ------------------------------------------------------------------------------
    @staticmethod
    def _table_dims(c, table):
        """Embedding dimension of an existing table, or None when the table does not exist."""
        row = c.execute("SELECT a.atttypmod FROM pg_attribute a WHERE a.attrelid = to_regclass(%s) AND a.attname = 'embedding' "
                        "AND NOT a.attisdropped", (table,)).fetchone()
        return row[0] if row else None

    def create(self):
        """Create the tables and indexes (safe to run again). Refuses to continue if an existing table was built for a
        different EMBEDDING_DIMENSIONS - run `python -m app.reindex --rebuild` in that case."""
        dims = config.EMBED_DIMS
        with self._get_pool().connection() as c:
            for idx in INDEXES:
                t = self._table(idx)
                have = self._table_dims(c, t)
                if have is not None and have != dims:
                    raise RuntimeError(f"Table {t} stores {have}-dimension vectors but EMBEDDING_DIMENSIONS={dims}. "
                                       "Run: python -m app.reindex --rebuild")
                c.execute(f"""CREATE TABLE IF NOT EXISTS {t} (
                    id text PRIMARY KEY,
                    doc_id text NOT NULL DEFAULT '',
                    project_id text NOT NULL DEFAULT '',
                    content text NOT NULL,
                    source text, page int, section text, doc_type text,
                    category text NOT NULL DEFAULT '',
                    embedding vector({dims}),
                    tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED)""")
                c.execute(f"CREATE INDEX IF NOT EXISTS {t}_tsv ON {t} USING gin (tsv)")          # keyword search
                c.execute(f"CREATE INDEX IF NOT EXISTS {t}_doc ON {t} (doc_id)")                 # delete one document
                c.execute(f"CREATE INDEX IF NOT EXISTS {t}_proj ON {t} (project_id)")            # customer isolation
                if idx == COMPANY:
                    if dims <= ANN_MAX_DIMS:
                        c.execute(f"CREATE INDEX IF NOT EXISTS {t}_vec ON {t} USING hnsw (embedding vector_cosine_ops)")
                    else:
                        log.warning("EMBEDDING_DIMENSIONS=%s is above pgvector's %s-dimension ANN limit: using exact vector scans "
                                    "(fine for a few 100k chunks; use a smaller embedding size to get the HNSW index).", dims, ANN_MAX_DIMS)

    def drop_all(self):
        """Drop every index table (used by `reindex --rebuild` when the embedding size changes)."""
        with self._get_pool().connection() as c:
            for idx in INDEXES:
                c.execute(f"DROP TABLE IF EXISTS {self._table(idx)}")

    def health(self) -> dict:
        try:
            with self._get_pool().connection() as c:
                ver = c.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
            return {"ok": bool(ver), "backend": "pgvector", "pgvector_version": ver[0] if ver else None,
                    "embeddings": self.uses_embeddings, "dimensions": config.EMBED_DIMS}
        except Exception as e:
            return {"ok": False, "backend": "pgvector", "error": str(e)[:200]}

    # -- writes ------------------------------------------------------------------------------
    def add(self, index, rows):
        t = self._table(index)
        params = []
        for r in rows:
            emb = r.get("embedding")
            if emb is not None and len(emb) != config.EMBED_DIMS:
                raise ValueError(f"Embedding has {len(emb)} dimensions but EMBEDDING_DIMENSIONS={config.EMBED_DIMS}")
            clean = lambda v: v.replace("\x00", "") if isinstance(v, str) else v       # Postgres text cannot hold NUL bytes
            params.append((r["id"], r.get("doc_id") or "", r.get("project_id") or "", clean(r["text"]), clean(r.get("source")),
                           r.get("page"), clean(r.get("section")), r.get("doc_type"), r.get("category") or "",
                           vec_literal(emb) if emb is not None else None))
        if not params:
            return
        sql = (f"INSERT INTO {t} (id, doc_id, project_id, content, source, page, section, doc_type, category, embedding) "
               f"VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector) "
               f"ON CONFLICT (id) DO UPDATE SET doc_id = EXCLUDED.doc_id, project_id = EXCLUDED.project_id, content = EXCLUDED.content, source = EXCLUDED.source, page = EXCLUDED.page, "
               f"section = EXCLUDED.section, doc_type = EXCLUDED.doc_type, category = EXCLUDED.category, embedding = EXCLUDED.embedding")
        with self._get_pool().connection() as c, c.cursor() as cur:
            cur.executemany(sql, params)

    def delete(self, index, doc_id=None, project_id=None):
        if not doc_id and not project_id:
            raise ValueError("delete needs doc_id or project_id")          # never wipe a whole table by accident
        col, val = ("doc_id", doc_id) if doc_id else ("project_id", project_id)
        with self._get_pool().connection() as c:
            c.execute(f"DELETE FROM {self._table(index)} WHERE {col} = %s", (val,))

    # -- reads -------------------------------------------------------------------------------
    def search(self, index, query, qvec, top, project_id=None, project_ids=None):
        """Hybrid search: vector ranking + full-text ranking merged with RRF. With qvec=None only the full-text ranking is used."""
        t, n = self._table(index), max(top * 4, 20)
        if project_ids is not None:
            if not project_ids:
                return []
            flt, fargs = "AND project_id = ANY(%s)", [project_ids]
        else:
            flt, fargs = ("AND project_id = %s", [project_id]) if project_id else ("", [])
        cols = "id, doc_id, project_id, content, source, section, page, doc_type, category"
        rankings = []
        with self._get_pool().connection() as c:
            if qvec is not None:
                if index == COMPANY and project_id is None and project_ids is None:  # global, unscoped compatibility reads only
                    c.execute("SELECT set_config('hnsw.ef_search', %s, true)", (str(min(max(n, 40), 1000)),))
                elif project_id or project_ids is not None:
                    c.execute("SET LOCAL enable_indexscan = off")
                rankings.append(c.execute(
                    f"SELECT {cols} FROM {t} WHERE embedding IS NOT NULL {flt} ORDER BY embedding <=> %s::vector LIMIT %s",
                    fargs + [vec_literal(qvec), n]).fetchall())
            tsq = or_tsquery(query)
            if tsq:
                rankings.append(c.execute(
                    f"SELECT {cols} FROM {t} WHERE tsv @@ to_tsquery('english', %s) {flt} "
                    f"ORDER BY ts_rank(tsv, to_tsquery('english', %s)) DESC LIMIT %s",
                    [tsq] + fargs + [tsq, n]).fetchall())
        return [_hit({"id": r[0], "text": r[3], "source": r[4], "section": r[5], "page": r[6], "doc_type": r[7],
                      "doc_id": r[1], "project_id": r[2], "category": r[8]}, score, "pgvector")
                for score, r in rrf_merge(rankings, top)]

    def filter_by_doc_type(self, index, doc_type, project_ids):
        if not project_ids:
            return []
        t = self._table(index)
        cols = "id, doc_id, project_id, content, source, section, page, doc_type, category"
        with self._get_pool().connection() as c:
            rows = c.execute(
                f"SELECT {cols} FROM {t} WHERE doc_type = %s AND project_id = ANY(%s) "
                "ORDER BY project_id, source, id",
                (doc_type, project_ids),
            ).fetchall()
        return [
            _hit({"id": row[0], "text": row[3], "source": row[4], "section": row[5], "page": row[6],
                  "doc_type": row[7], "doc_id": row[1], "project_id": row[2], "category": row[8]},
                 0, "pgvector")
            for row in rows
        ]


# ----------------------------------------------------------------------------------------------
_store = None


def get_store():
    """One shared store instance chosen by VECTOR_BACKEND."""
    global _store
    if _store is None:
        _store = {"local": LocalStore, "pgvector": PgVectorStore}[config.VECTOR_BACKEND]()
    return _store
