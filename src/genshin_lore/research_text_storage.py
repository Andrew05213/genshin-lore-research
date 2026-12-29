"""Physical text storage for complete Research indexes.

Only repeated adapter, run and file metadata is interned. Each occurrence
retains its original ID, parent, physical key, coordinates and raw text.
The public read view has the same column order as the flat index.
"""
from __future__ import annotations

import sqlite3


# The same schema contract is checked when reading a compact image.
TEXT_VIEW = """CREATE VIEW research_text AS
SELECT d.id,d.container_id,s.source_key,c.adapter_id,c.evidence_family,c.evidence_contract,
       c.evidence_parser,c.evidence_run,d.occurrence_id,c.child_kind,
       coalesce(d.child_id,d.pk_value) AS child_id,s.source_table,c.pk_column,d.pk_value,
       s.text_column,d.locale,d.owner_field,d.ordinal,coalesce(d.pointer,d.text_source_pointer) AS pointer,
       c.text_source_path,d.text_source_pointer,c.text_source_file_sha256,c.text_source_git_blob,
       d.physical_pair_ordinal,d.raw_text,lower(hex(d.text_sha256_bytes)) AS text_sha256
FROM research_text_data d JOIN research_text_source s ON s.id=d.source_id
JOIN research_text_context c ON c.id=d.context_id"""

TEXT_SCHEMA = """
CREATE TABLE research_text_source(
    id INTEGER PRIMARY KEY, source_key TEXT NOT NULL REFERENCES source_artifact(source_key),
    source_table TEXT NOT NULL, text_column TEXT NOT NULL,
    UNIQUE(source_key,source_table,text_column)
);
CREATE TABLE research_text_context(
    id INTEGER PRIMARY KEY, source_key TEXT NOT NULL REFERENCES source_artifact(source_key),
    adapter_id TEXT NOT NULL, evidence_family TEXT NOT NULL, evidence_contract TEXT NOT NULL,
    evidence_parser TEXT NOT NULL, evidence_run TEXT NOT NULL, child_kind TEXT NOT NULL,
    pk_column TEXT NOT NULL, text_source_path TEXT NOT NULL, text_source_file_sha256 TEXT NOT NULL,
    text_source_git_blob TEXT
);
CREATE TABLE research_text_data(
    id INTEGER PRIMARY KEY, container_id INTEGER NOT NULL REFERENCES research_container(id),
    source_id INTEGER NOT NULL REFERENCES research_text_source(id),
    context_id INTEGER NOT NULL REFERENCES research_text_context(id),
    occurrence_id TEXT NOT NULL, child_id TEXT, pk_value TEXT NOT NULL,
    locale TEXT, owner_field TEXT, ordinal INTEGER, pointer TEXT,
    text_source_pointer TEXT NOT NULL, physical_pair_ordinal INTEGER, raw_text TEXT NOT NULL,
    text_sha256_bytes BLOB NOT NULL CHECK(typeof(text_sha256_bytes)='blob' AND length(text_sha256_bytes)=32),
    UNIQUE(source_id,pk_value)
);
""" + TEXT_VIEW + """;
CREATE VIRTUAL TABLE research_text_fts USING fts5(
    raw_text,content='research_text_data',content_rowid='id',
    tokenize='trigram case_sensitive 1',columnsize=0,detail=none
);
"""


def trigram_candidates(query: str) -> str:
    """Necessary terms for a literal match. Always check instr() before LIMIT.

    The compact FTS index stores document IDs without token positions. Each
    selected triplet occurs in every true match, but they need not be in order
    in a candidate. Bound expression size even for very long input.
    """
    last = len(query) - 3
    if last < 0:
        raise ValueError("a trigram requires three characters")
    terms = dict.fromkeys(query[i:i + 3] for i in (0, last // 3, 2 * last // 3, last))
    return " AND ".join('"' + term.replace('"', '""') + '"' for term in terms)


# INTEGER PRIMARY KEY already supplies the final rowid in secondary indexes.
TEXT_INDEXES = """
CREATE INDEX research_text_scope ON research_text_context(evidence_family,evidence_run);
CREATE INDEX research_text_context_rows ON research_text_data(context_id);
CREATE INDEX research_text_container ON research_text_data(container_id,ordinal);
-- A source-scoped lookup should never visit every row of a common locale.
-- Include both join keys so row and locale counts need no body-page reads.
CREATE INDEX research_text_locale ON research_text_data(source_id,locale,context_id);
"""

# The versioned adapters emit this one prepared statement for both layouts.
# Keep the statement and adapter bytes stable for existing sealed manifests.
TEXT_INSERT = 'insert into research_text values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)'
_INSERT = "INSERT INTO research_text_data VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
_CONTEXT_LIMIT = 32768  # A source may revisit tens of thousands of files in child-ID order.

# Previously installed profiles seal the unified adapter's exact bytes. Its
# four legacy reads (including the story view) name flat-table SQLite indexes,
# which SQLite does not allow on a view. Only translate these exact statements
# on compact images. Never rewrite arbitrary SQL, parameters or text literals.
_CONTAINER_HINT = " INDEXED BY research_text_container"
_SOURCE_HINT = " INDEXED BY sqlite_autoindex_research_text_1"
_FLAT_READS = (
    "SELECT * FROM research_text INDEXED BY research_text_container "
    "WHERE container_id=? AND locale='CHS' ORDER BY pointer,owner_field,id",
    "SELECT * FROM research_text INDEXED BY research_text_container "
    "WHERE container_id=? AND locale='CHS'",
    "SELECT t.* FROM research_text t INDEXED BY sqlite_autoindex_research_text_1 "
    "WHERE t.source_key=? AND t.locale='CHS' AND instr(t.raw_text,?)>0 AND t.id>? ORDER BY t.id",
    "SELECT t.* FROM research_text t WHERE t.id IN (SELECT MIN(m.id) FROM research_text m "
    "INDEXED BY sqlite_autoindex_research_text_1 WHERE m.source_key=? AND m.locale='CHS' "
    "AND instr(m.raw_text,?)>0 GROUP BY m.container_id HAVING MIN(m.id)>?) ORDER BY t.id",
)
_COMPACT_READS = {
    sql: sql.replace(_CONTAINER_HINT, "").replace(_SOURCE_HINT, "") for sql in _FLAT_READS
}


class IndexReader(sqlite3.Connection):
    """Read both the flat release and compact view through the same sealed adapters."""

    compact = False

    def execute(self, sql, parameters=(), /):
        if self.compact:
            sql = _COMPACT_READS.get(sql, sql)
        return super().execute(sql, parameters)


class CompactIndex(sqlite3.Connection):
    """Bounded writer for an unpublished index. No state is shared across builds."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._sources = {}
        self._contexts = {}

    def _pack(self, row):
        (n, parent, key, adapter, family, contract, parser, run, occurrence, kind, child,
         table, column, pk, field, locale, owner, ordinal, pointer, path, source_pointer,
         file_sha, blob, pair, raw, digest) = row
        # One ID per declared source table and field, independent of file
        # metadata. UNIQUE(source_id, pk_value) therefore enforces the same
        # four-part physical key even across context-cache evictions.
        source = (key, table, field)
        source_id = self._sources.get(source)
        if source_id is None:
            source_id = self.execute(
                "INSERT INTO research_text_source VALUES(NULL,?,?,?)", source
            ).lastrowid
            self._sources[source] = source_id
        context = (key, adapter, family, contract, parser, run, kind, column, path, file_sha, blob)
        context_id = self._contexts.get(context)
        if context_id is None:
            context_id = self.execute(
                "INSERT INTO research_text_context VALUES(NULL,?,?,?,?,?,?,?,?,?,?,?)", context
            ).lastrowid
            # Eviction can repeat metadata but can never coalesce occurrences.
            if len(self._contexts) >= _CONTEXT_LIMIT:
                self._contexts.clear()
            self._contexts[context] = context_id
        # The flat contract requires non-null strings. Null in either optional
        # backing column means byte-for-byte equality to its sibling field.
        if child is None or pointer is None:
            raise ValueError("missing physical text coordinate")
        return (n, parent, source_id, context_id, occurrence, None if child == pk else child,
                pk, locale, owner, ordinal, None if pointer == source_pointer else pointer,
                source_pointer, pair, raw, bytes.fromhex(digest))

    def execute(self, sql, parameters=(), /):
        if sql == TEXT_INSERT:
            return super().execute(_INSERT, self._pack(parameters))
        return super().execute(sql, parameters)

    def executemany(self, sql, parameters, /):
        if sql == TEXT_INSERT:
            return super().executemany(_INSERT, map(self._pack, parameters))
        return super().executemany(sql, parameters)
