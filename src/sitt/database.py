"""Practice databases: definition, loading from Excel, and sandboxed copies.

SITT has two practice databases:

    swissdata   an IT & consulting company     -> practice tasks  (P1, P2, ...)
                data/sql_practice_tasks.xlsx
    awards      fund manager awards            -> exam-style tasks (E1, E2, ...)
                data/sql_evaluation_set_combined.xlsx

How it fits together:

* The table *structure* (columns, keys, constraints) is defined in this file as
  SQL `CREATE TABLE` statements. Constraints matter: some wrong answers in the
  evaluation set are wrong precisely because they violate one.
* The table *rows* are read from the Excel workbooks (one sheet per table, first
  row = column names). To change the data, edit the Excel file.
* Every query runs on its own fresh in-memory copy of the database, so a
  student can never change or break the data for anyone else.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sitt.paths import DATA_DIR

#: Stop a query after roughly this many SQLite VM steps (catches accidental
#: cross joins and endless recursive queries).
MAX_VM_STEPS = 50_000_000


# --------------------------------------------------------------------------- #
# Database definitions
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class DatabaseSpec:
    """Everything needed to build one practice database."""

    id: str                     # short key used by tasks, e.g. "awards"
    title: str                  # human-readable name
    xlsx: Path                  # workbook that holds the rows
    ddl: str                    # CREATE TABLE statements
    tables: tuple[str, ...]     # table names == sheet names, in load order (parents first)
    schema_sheet: str = "Schema"  # sheet with human-written table descriptions


SWISSDATA_DDL = """
CREATE TABLE employees (
    emp_id      INTEGER PRIMARY KEY,
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    department  TEXT,
    job_title   TEXT,
    manager_id  INTEGER REFERENCES employees(emp_id),
    hire_date   TEXT,
    salary_chf  INTEGER
);
CREATE TABLE customers (
    customer_id        INTEGER PRIMARY KEY,
    company_name       TEXT NOT NULL,
    industry           TEXT,
    city               TEXT,
    country            TEXT,
    account_manager_id INTEGER REFERENCES employees(emp_id),
    credit_limit_chf   INTEGER
);
CREATE TABLE suppliers (
    supplier_id   INTEGER PRIMARY KEY,
    supplier_name TEXT NOT NULL,
    country       TEXT,
    iban          TEXT
);
CREATE TABLE products (
    product_id     INTEGER PRIMARY KEY,
    product_name   TEXT NOT NULL,
    category       TEXT,
    unit_price_chf REAL,
    supplier_id    INTEGER REFERENCES suppliers(supplier_id)
);
CREATE TABLE orders (
    order_id    INTEGER PRIMARY KEY,
    customer_id INTEGER REFERENCES customers(customer_id),
    emp_id      INTEGER REFERENCES employees(emp_id),
    order_date  TEXT,
    status      TEXT
);
CREATE TABLE order_items (
    order_id     INTEGER REFERENCES orders(order_id),
    product_id   INTEGER REFERENCES products(product_id),
    quantity     INTEGER NOT NULL,
    discount_pct REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (order_id, product_id)
);
CREATE TABLE invoices (
    invoice_id   INTEGER PRIMARY KEY,
    order_id     INTEGER,   -- no foreign key on purpose: audit tasks look for orphan invoices
    supplier_id  INTEGER,
    invoice_date TEXT,
    amount_chf   REAL,
    paid         INTEGER
);
"""

AWARDS_DDL = """
CREATE TABLE Bank (
    BID   INTEGER PRIMARY KEY,
    BName TEXT NOT NULL
);
CREATE TABLE Manager (
    MID   INTEGER PRIMARY KEY,
    MName TEXT NOT NULL,
    MYob  INTEGER NOT NULL          -- year of birth
);
CREATE TABLE Ceremony (
    CerID   INTEGER PRIMARY KEY,
    CYear   INTEGER NOT NULL UNIQUE, -- at most one ceremony per year
    Segment TEXT NOT NULL CHECK (Segment IN ('Retail', 'Institutional')),
    City    TEXT NOT NULL,
    BID     INTEGER NOT NULL REFERENCES Bank(BID)   -- sponsoring bank
);
CREATE TABLE Category (
    CatID      INTEGER PRIMARY KEY,
    CatName    TEXT NOT NULL,        -- fund category
    AssetClass TEXT NOT NULL
);
CREATE TABLE Ranking (
    MID   INTEGER NOT NULL REFERENCES Manager(MID),
    CatID INTEGER NOT NULL REFERENCES Category(CatID),
    CerID INTEGER NOT NULL REFERENCES Ceremony(CerID),
    BID   INTEGER NOT NULL REFERENCES Bank(BID),     -- bank the manager worked for
    Award TEXT    NOT NULL CHECK (Award IN ('NoAward', 'Gold', 'Silver', 'Bronze')),
    PRIMARY KEY (MID, CatID, CerID, BID)
);
"""

DATABASES: dict[str, DatabaseSpec] = {
    "swissdata": DatabaseSpec(
        id="swissdata",
        title="SwissData Solutions AG (IT & consulting company)",
        xlsx=DATA_DIR / "sql_practice_tasks.xlsx",
        ddl=SWISSDATA_DDL,
        tables=("employees", "customers", "suppliers", "products",
                "orders", "order_items", "invoices"),
    ),
    "awards": DatabaseSpec(
        id="awards",
        title="Fund Manager Awards",
        xlsx=DATA_DIR / "sql_evaluation_set_combined.xlsx",
        ddl=AWARDS_DDL,
        tables=("Bank", "Manager", "Ceremony", "Category", "Ranking"),
    ),
}


# --------------------------------------------------------------------------- #
# Reading Excel
# --------------------------------------------------------------------------- #

@lru_cache(maxsize=None)
def _open_workbook(path: Path):
    """Open a workbook once and keep it cached (opening is the slow part)."""
    import openpyxl  # imported lazily so `import sitt` stays fast

    if not path.exists():
        raise FileNotFoundError(f"Workbook not found: {path}")
    return openpyxl.load_workbook(path, data_only=True, read_only=True)


def _clean_cell(value):
    """Turn an Excel cell value into a plain SQLite value.

    Empty cells become NULL, dates become ISO text ('2025-01-15'), and
    whole-number floats become ints.
    """
    if isinstance(value, str):
        value = value.strip()
        return value or None
    if isinstance(value, dt.datetime):
        if value.time() == dt.time():
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def sheet_rows(xlsx: Path, sheet: str) -> list[tuple]:
    """Return all non-empty rows of a sheet, with cleaned cell values."""
    worksheet = _open_workbook(xlsx)[sheet]
    rows = []
    for row in worksheet.iter_rows(values_only=True):
        cleaned = tuple(_clean_cell(v) for v in row)
        if any(v is not None for v in cleaned):
            rows.append(cleaned)
    return rows


# --------------------------------------------------------------------------- #
# Building the databases
# --------------------------------------------------------------------------- #

def _column_names(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]


def _load_table(conn: sqlite3.Connection, spec: DatabaseSpec, table: str) -> None:
    """Copy one sheet into its table, checking that the headers match the DDL."""
    rows = sheet_rows(spec.xlsx, table)
    if not rows:
        raise ValueError(f"{spec.xlsx.name}: sheet '{table}' is empty.")

    header = [h for h in rows[0] if h is not None]
    expected = _column_names(conn, table)
    if [str(h).lower() for h in header] != [c.lower() for c in expected]:
        raise ValueError(
            f"{spec.xlsx.name}: sheet '{table}' has columns {header}, but the database "
            f"expects {expected}. Fix the sheet header or the CREATE TABLE in sitt/database.py."
        )

    width = len(expected)
    data = [tuple(r[:width]) + (None,) * (width - len(r[:width])) for r in rows[1:]]
    placeholders = ", ".join("?" * width)
    try:
        conn.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', data)
    except sqlite3.Error as error:
        raise ValueError(f"{spec.xlsx.name}: could not load sheet '{table}': {error}") from error


@lru_cache(maxsize=None)
def _template(db_id: str) -> sqlite3.Connection:
    """Build a database once from Excel. It is only ever *copied*, never queried by students."""
    if db_id not in DATABASES:
        raise KeyError(f"Unknown database '{db_id}'. Known: {', '.join(DATABASES)}")
    spec = DATABASES[db_id]
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.executescript(spec.ddl)
    for table in spec.tables:
        _load_table(conn, spec, table)
    conn.commit()
    return conn


# --------------------------------------------------------------------------- #
# Sandboxed copies
# --------------------------------------------------------------------------- #

# Actions a read-only query may perform (see SQLite's authorizer action codes).
_READ_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,     # WITH RECURSIVE ...
}

# Extra actions allowed for tasks that ask for INSERT / UPDATE / DELETE.
_WRITE_ACTIONS = {
    sqlite3.SQLITE_INSERT,
    sqlite3.SQLITE_UPDATE,
    sqlite3.SQLITE_DELETE,
    sqlite3.SQLITE_TRANSACTION,   # Python opens a transaction before DML
}


class QueryError(Exception):
    """A query failed. The message is written for students and safe to show."""


def new_database(db_id: str, allow_dml: bool = False, setup_sql: str | None = None) -> sqlite3.Connection:
    """Return a fresh in-memory copy of a practice database.

    Args:
        db_id: key in DATABASES, e.g. "swissdata".
        allow_dml: also allow INSERT, UPDATE and DELETE on existing tables.
        setup_sql: optional SQL run *before* the restrictions apply, e.g. a
            CREATE TABLE that a task needs.

    Schema changes (CREATE/DROP/ALTER), ATTACH and PRAGMA are never allowed.
    """
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    _template(db_id).backup(conn)
    if setup_sql:
        conn.executescript(setup_sql)

    allowed = _READ_ACTIONS | (_WRITE_ACTIONS if allow_dml else set())
    conn.set_authorizer(lambda action, *_: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY)

    # The handler is called every 1000 VM steps; returning non-zero aborts the query.
    steps = {"count": 0}

    def stop_runaway_queries() -> int:
        steps["count"] += 1000
        return int(steps["count"] > MAX_VM_STEPS)

    conn.set_progress_handler(stop_runaway_queries, 1000)
    return conn


def friendly_error(error: Exception, sql: str = "") -> str:
    """Translate SQLite error messages that confuse students into plain language.

    sql: the statement that failed, for messages that depend on it (e.g. a missing FROM).
    """
    text = str(error)
    if "not authorized" in text:
        return "This command is not allowed here (the practice database is read-only for this task)."
    if "interrupted" in text:
        return "The query took too long and was stopped. Is a join condition missing?"
    if "You can only execute one statement" in text:
        return "Please submit exactly one SQL statement."
    missing = re.match(r"no such column: (\S+)$", text)
    if missing and re.match(r"\s*SELECT\b", sql, re.I) and not re.search(r"\bFROM\b", sql, re.I):
        return (f"Your query has no FROM, so SQL doesn't know which table {missing.group(1)} comes from. "
                f"Name the table after FROM.")
    if missing:
        name = missing.group(1)
        return (f"There is no column called {name}. Is it a text value? Then it needs single quotes. "
                f"Otherwise check the spelling of the column name.")
    near = re.match(r'near "(.*)": syntax error$', text, re.S)
    if near:
        word = near.group(1)
        extra = " Is there a comma right before it?" if word.upper() == "FROM" else ""
        return (f"SQL could not read your query near \"{word}\". Look just before that spot: a missing or extra "
                f"comma, a bracket, a quote, or a misspelled keyword?{extra}")
    if "incomplete input" in text:
        return "The query ends too early: is a closing bracket or quote missing, or a part after the last keyword?"
    if text.startswith("unrecognized token"):
        return "SQL found a character it can't read. Often a quote that is opened but never closed."
    ambiguous = re.match(r"ambiguous column name: (\S+)$", text)
    if ambiguous:
        return (f"The column {ambiguous.group(1)} exists in more than one of your tables. Write the table "
                f"(or its alias) in front of it, with a dot.")
    table = re.match(r"no such table: (\S+)$", text)
    if table:
        return f"There is no table called {table.group(1)}. Check the spelling against the schema."
    if text.startswith("misuse of aggregate"):
        return ("An aggregate function (COUNT, SUM, AVG, ...) is used where it isn't allowed, for example in "
                "WHERE. Conditions on aggregates go into HAVING.")
    function = re.match(r"no such function: (\S+)$", text)
    if function:
        return f"SQLite doesn't know a function called {function.group(1)}. Check the spelling."
    return text


def execute(conn: sqlite3.Connection, sql: str) -> tuple[list[str], list[tuple]]:
    """Run one statement on a connection. Returns (column names, rows) or raises QueryError."""
    try:
        cursor = conn.execute(sql)
        rows = cursor.fetchall()
        columns = [d[0] for d in cursor.description] if cursor.description else []
        return columns, rows
    except (sqlite3.Error, sqlite3.Warning) as error:
        raise QueryError(friendly_error(error, sql)) from error


def run_query(db_id: str, sql: str, allow_dml: bool = False,
              setup_sql: str | None = None) -> tuple[list[str], list[tuple]]:
    """Run one statement on a fresh copy and return (column names, rows)."""
    conn = new_database(db_id, allow_dml=allow_dml, setup_sql=setup_sql)
    try:
        return execute(conn, sql)
    finally:
        conn.close()


def dump_tables(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    """All rows of all tables on a connection (used to compare DML results)."""
    conn.set_authorizer(None)
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {name: conn.execute(f'SELECT * FROM "{name}"').fetchall() for name in names}


# --------------------------------------------------------------------------- #
# Schema information (for prompts and the terminal tutor)
# --------------------------------------------------------------------------- #

def table_columns(db_id: str) -> dict[str, list[str]]:
    """{table name: [column names]} for one database."""
    conn = _template(db_id)
    return {table: _column_names(conn, table) for table in DATABASES[db_id].tables}


@dataclass(frozen=True)
class ColumnInfo:
    """One column, with its key information (for drawing the schema)."""

    name: str
    is_key: bool                    # part of the primary key
    references: str | None = None   # "table.column" if it is a foreign key


@lru_cache(maxsize=None)
def table_schema(db_id: str) -> dict[str, tuple[ColumnInfo, ...]]:
    """{table name: columns with key and foreign-key information}."""
    conn = _template(db_id)
    schema = {}
    for table in DATABASES[db_id].tables:
        # PRAGMA foreign_key_list rows: (id, seq, table, from, to, ...)
        fks = {row[3]: f"{row[2]}.{row[4]}"
               for row in conn.execute(f'PRAGMA foreign_key_list("{table}")')}
        # PRAGMA table_info rows: (cid, name, type, notnull, default, pk)
        schema[table] = tuple(
            ColumnInfo(name=row[1], is_key=row[5] > 0, references=fks.get(row[1]))
            for row in conn.execute(f'PRAGMA table_info("{table}")')
        )
    return schema


def table_preview(db_id: str, table: str, limit: int = 20) -> tuple[list[str], list[tuple]]:
    """First rows of a table: (column names, rows)."""
    if table not in DATABASES[db_id].tables:
        raise KeyError(f"No table '{table}' in database '{db_id}'.")
    return run_query(db_id, f'SELECT * FROM "{table}" LIMIT {int(limit)}')


@lru_cache(maxsize=None)
def schema_text(db_id: str) -> str:
    """Plain-text description of a database: the workbook's notes plus the DDL.

    This is what the LLM sees as "the schema" in every hint prompt.
    """
    spec = DATABASES[db_id]
    lines = [f"Database: {spec.title}", ""]
    try:
        notes = sheet_rows(spec.xlsx, spec.schema_sheet)
        for row in notes[1:]:   # skip the sheet title
            text = " | ".join(str(v) for v in row if v is not None)
            if text:
                lines.append(text)
        lines.append("")
    except KeyError:
        pass  # workbook has no schema sheet; the DDL alone is enough
    lines.append(re.sub(r"\n\s*\n", "\n", spec.ddl.strip()))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Compact schema (saves tokens in prompts)
# --------------------------------------------------------------------------- #

_COLUMN_LINE = re.compile(r"^\s*(\w+)\s+[A-Z]+\b(.*?)(?:--\s*(.*))?$")
_CHECK_IN = re.compile(r"CHECK\s*\(\s*\w+\s+IN\s*\(([^)]*)\)\s*\)", re.I)


@lru_cache(maxsize=None)
def _column_notes(db_id: str) -> dict[tuple[str, str], str]:
    """Short notes per (table, column) taken from the DDL: allowed values and `--` comments."""
    notes: dict[tuple[str, str], str] = {}
    table = None
    for line in DATABASES[db_id].ddl.splitlines():
        start = re.match(r"\s*CREATE TABLE (\w+)", line, re.I)
        if start:
            table = start.group(1)
            continue
        match = _COLUMN_LINE.match(line)
        if not table or not match or match.group(1).upper() in ("PRIMARY", "FOREIGN", "UNIQUE", "CHECK"):
            continue
        column, rest, comment = match.group(1), match.group(2), match.group(3)
        parts = []
        allowed = _CHECK_IN.search(rest)
        if allowed:
            parts.append("values: " + allowed.group(1).replace("'", "").replace(" ", ""))
        if comment:
            parts.append(comment.strip())
        if parts:
            notes[(table, column)] = "; ".join(parts)
    return notes


def tables_in(db_id: str, *sql: str) -> list[str]:
    """Tables of a database that are mentioned in any of the given SQL texts (in schema order)."""
    text = " ".join(sql)
    return [t for t in DATABASES[db_id].tables if re.search(rf"\b{re.escape(t)}\b", text, re.I)]


def compact_schema(db_id: str, tables: list[str] | None = None) -> str:
    """The schema in about a quarter of the tokens: one line per table.

    Example line:
        Ceremony(CerID* , CYear [at most one ceremony per year], ..., BID -> Bank.BID [sponsoring bank])

    `*` marks primary-key columns. Pass `tables` to include only some tables
    (all tables if None or empty).
    """
    notes = _column_notes(db_id)
    lines = []
    for table, columns in table_schema(db_id).items():
        if tables and table not in tables:
            continue
        cols = []
        for col in columns:
            text = col.name + ("*" if col.is_key else "")
            if col.references:
                text += f" -> {col.references}"
            if (table, col.name) in notes:
                text += f" [{notes[(table, col.name)]}]"
            cols.append(text)
        lines.append(f"{table}({', '.join(cols)})")
    return "\n".join(lines) + "\n(* = primary key, -> = foreign key)"
