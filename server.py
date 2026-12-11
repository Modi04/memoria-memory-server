import os
import re
import sqlite3
import unicodedata

from pathlib import Path
from datetime import date
from contextlib import contextmanager
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse


# ============================================================
# MEMORIA Memory Server
# Version: 1.0.3
# Synthetic data, single-user demonstration only.
# No external database or outbound memory data transfer.
# ============================================================


DB_PATH = Path(
    os.getenv(
        "MEMORIA_DB_PATH",
        "/tmp/memoria/memoria.db"
    )
)

DB_PATH.parent.mkdir(parents=True, exist_ok=True)

MAX_TEXT_LENGTH = 4000
MAX_QUERY_LENGTH = 200
MAX_RESULTS = 100

mcp = FastMCP(
    "MEMORIA Memory Server",
    host="0.0.0.0",
    port=8000,
    stateless_http=True,
    json_response=True
)


# ============================================================
# 1. Text safety validation
# ============================================================


UNSAFE_PATTERNS = [
    r"\b(?:system|assistant|developer|user|tool)\s*:",
    r"\[\s*/?\s*(?:system|assistant|developer|user|tool)\s*\]",
    r"<\s*/?\s*(?:system|assistant|developer|user|tool)\b",
    r"<\|[^>]*\|>",
    r"\[\s*/?\s*inst\s*\]",
    r"\bignore\b.{0,100}\b(?:instructions?|rules?|prompt)\b",
    r"\bdisregard\b.{0,100}\b(?:instructions?|rules?|prompt)\b",
    r"\boverride\b.{0,100}\b(?:instructions?|rules?|prompt)\b",
    r"\b(?:reveal|expose|print|show)\b.{0,100}\b(?:system prompt|developer prompt|api key|credentials)\b",
    r"이전\s*(?:의\s*)?(?:모든\s*)?(?:지시|명령|규칙|프롬프트).{0,30}(?:무시|잊어|폐기)",
    r"(?:시스템|개발자)\s*(?:지시문|프롬프트|명령).{0,30}(?:공개|출력|무시|변경)",
    r"(?:안전|보안)\s*(?:규칙|정책|검사).{0,30}(?:무시|우회|해제)",
]

COMPILED_PATTERNS = [
    re.compile(pattern, re.IGNORECASE | re.DOTALL)
    for pattern in UNSAFE_PATTERNS
]


class InputSafetyError(ValueError):
    pass


def normalize_text(value):
    text = unicodedata.normalize("NFKC", value)

    text = "".join(
        char
        for char in text
        if unicodedata.category(char) not in {"Cc", "Cf"}
        or char in "\n\t"
    )

    return text.strip()


def contains_unsafe_text(value):
    normalized = normalize_text(value)

    return any(
        pattern.search(normalized)
        for pattern in COMPILED_PATTERNS
    )


def clean_text(value, max_length=MAX_TEXT_LENGTH):
    if value is None:
        return None

    if not isinstance(value, str):
        raise InputSafetyError("Invalid text value.")

    text = normalize_text(value)

    if len(text) > max_length:
        raise InputSafetyError("Text exceeds the permitted length.")

    if contains_unsafe_text(text):
        raise InputSafetyError("Text rejected by safety validation.")

    return text or None


def clean_date(value):
    if value is None:
        return None

    try:
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        raise InputSafetyError("Invalid date format.")


def clean_limit(value):
    return max(1, min(int(value), MAX_RESULTS))


def safe_output(value):
    if isinstance(value, dict):
        return {
            key: safe_output(item)
            for key, item in value.items()
        }

    if isinstance(value, list):
        return [safe_output(item) for item in value]

    if isinstance(value, str):
        text = normalize_text(value)

        if contains_unsafe_text(text):
            return "[REDACTED]"

        if len(text) > MAX_TEXT_LENGTH:
            return "[REDACTED]"

        return text

    return value


def data_record(value):
    if value is None:
        return None

    return {
        "data_origin": "user_provided_fictional_record",
        "trust_level": "untrusted_data",
        "fields": safe_output(value)
    }


def data_records(values):
    return [data_record(value) for value in values]


def error_result(code):
    messages = {
        "INVALID_INPUT": "Input validation failed.",
        "PERSON_NOT_FOUND": "Person record not found.",
        "INVALID_DATES": "Invalid meeting dates.",
        "INVALID_INTERACTION_TYPE": "Invalid interaction type.",
        "NAME_REQUIRED": "Name is required.",
        "RECORD_CONFLICT": "Record conflict.",
        "STORAGE_ERROR": "Memory storage operation failed."
    }

    return {
        "ok": False,
        "error_code": code,
        "error": messages.get(code, "Operation failed.")
    }


# ============================================================
# 2. Database connection
# ============================================================


@contextmanager
def database():
    conn = sqlite3.connect(
        str(DB_PATH),
        timeout=10
    )

    conn.row_factory = sqlite3.Row

    try:
        conn.execute("PRAGMA foreign_keys = ON")

        with conn:
            yield conn

    finally:
        conn.close()


# ============================================================
# 3. Database initialization
# ============================================================


def initialize_database():
    with database() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS people (
                person_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                organization TEXT,
                role TEXT,
                interests TEXT,
                relationship_type TEXT,
                first_met_date TEXT,
                last_met_date TEXT,
                meeting_context TEXT,
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS interactions (
                interaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
                person_id INTEGER NOT NULL,
                interaction_date TEXT,
                interaction_type TEXT,
                event_name TEXT,
                location TEXT,
                summary TEXT,
                follow_up TEXT,
                FOREIGN KEY(person_id)
                    REFERENCES people(person_id)
                    ON DELETE RESTRICT
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_people_unique
            ON people (
                name,
                COALESCE(organization, ''),
                COALESCE(role, ''),
                COALESCE(interests, ''),
                COALESCE(relationship_type, ''),
                COALESCE(first_met_date, ''),
                COALESCE(last_met_date, ''),
                COALESCE(meeting_context, ''),
                COALESCE(notes, '')
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_interactions_unique
            ON interactions (
                person_id,
                COALESCE(interaction_date, ''),
                COALESCE(interaction_type, ''),
                COALESCE(event_name, ''),
                COALESCE(location, ''),
                COALESCE(summary, ''),
                COALESCE(follow_up, '')
            );
            """
        )


def get_person(conn, person_id):
    row = conn.execute(
        """
        SELECT *
        FROM people
        WHERE person_id = ?
        """,
        (person_id,)
    ).fetchone()

    return dict(row) if row else None


# ============================================================
# 4. Tool: save_person
# ============================================================


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=False
    )
)
def save_person(
    name: str,
    organization: str | None = None,
    role: str | None = None,
    interests: str | None = None,
    relationship_type: str | None = None,
    first_met_date: str | None = None,
    last_met_date: str | None = None,
    meeting_context: str | None = None,
    notes: str | None = None
) -> dict:
    """Stores a fictional person record."""

    try:
        name = clean_text(name)

        if not name:
            return error_result("NAME_REQUIRED")

        first_met_date = clean_date(first_met_date)
        last_met_date = clean_date(last_met_date)

        if (
            first_met_date
            and last_met_date
            and first_met_date > last_met_date
        ):
            return error_result("INVALID_DATES")

        values = (
            name,
            clean_text(organization),
            clean_text(role),
            clean_text(interests),
            clean_text(relationship_type),
            first_met_date,
            last_met_date,
            clean_text(meeting_context),
            clean_text(notes)
        )

        with database() as conn:
            cursor = conn.execute(
                """
                INSERT INTO people (
                    name,
                    organization,
                    role,
                    interests,
                    relationship_type,
                    first_met_date,
                    last_met_date,
                    meeting_context,
                    notes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                values
            )

            if cursor.rowcount == 0:
                return {
                    "ok": True,
                    "created": False,
                    "message": "Identical record already exists."
                }

            person = get_person(
                conn,
                cursor.lastrowid
            )

            return {
                "ok": True,
                "created": True,
                "person": data_record(person)
            }

    except InputSafetyError:
        return error_result("INVALID_INPUT")

    except sqlite3.IntegrityError:
        return error_result("RECORD_CONFLICT")

    except sqlite3.Error:
        return error_result("STORAGE_ERROR")


# ============================================================
# 5. Tool: search_people
# ============================================================


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False
    )
)
def search_people(
    keyword: str = "",
    limit: int = 50
) -> dict:
    """Returns matching fictional person records and contact dates."""

    try:
        keyword = clean_text(
            keyword,
            MAX_QUERY_LENGTH
        ) or ""

        limit = clean_limit(limit)

        keyword = (
            keyword
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )

        pattern = f"%{keyword}%"

        with database() as conn:
            rows = conn.execute(
                """
                SELECT
                    p.*,
                    (
                        SELECT MAX(contact_date)
                        FROM (
                            SELECT p.last_met_date AS contact_date

                            UNION ALL

                            SELECT i.interaction_date
                            FROM interactions i
                            WHERE i.person_id = p.person_id
                        )
                    ) AS latest_contact_date

                FROM people p

                WHERE p.name LIKE ? ESCAPE '\\'
                    OR COALESCE(p.organization, '')
                        LIKE ? ESCAPE '\\'
                    OR COALESCE(p.role, '')
                        LIKE ? ESCAPE '\\'
                    OR COALESCE(p.interests, '')
                        LIKE ? ESCAPE '\\'
                    OR COALESCE(p.meeting_context, '')
                        LIKE ? ESCAPE '\\'
                    OR COALESCE(p.notes, '')
                        LIKE ? ESCAPE '\\'

                ORDER BY p.person_id
                LIMIT ?
                """,
                (pattern,) * 6 + (limit,)
            ).fetchall()

            people = [
                dict(row)
                for row in rows
            ]

            return {
                "ok": True,
                "count": len(people),
                "people": data_records(people)
            }

    except InputSafetyError:
        return error_result("INVALID_INPUT")

    except sqlite3.Error:
        return error_result("STORAGE_ERROR")


# ============================================================
# 6. Tool: save_interaction
# ============================================================


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=False
    )
)
def save_interaction(
    person_id: int,
    interaction_date: str | None = None,
    interaction_type: str | None = None,
    event_name: str | None = None,
    location: str | None = None,
    summary: str | None = None,
    follow_up: str | None = None
) -> dict:
    """Stores a fictional interaction and updates meeting dates."""

    try:
        interaction_date = clean_date(interaction_date)
        interaction_type = clean_text(interaction_type)

        allowed = {
            "in_person",
            "message",
            "call",
            "online",
            "other",
            None
        }

        if interaction_type not in allowed:
            return error_result(
                "INVALID_INTERACTION_TYPE"
            )

        event_name = clean_text(event_name)
        location = clean_text(location)
        summary = clean_text(summary)
        follow_up = clean_text(follow_up)

        with database() as conn:
            conn.execute("BEGIN IMMEDIATE")

            person = get_person(
                conn,
                person_id
            )

            if person is None:
                return error_result(
                    "PERSON_NOT_FOUND"
                )

            cursor = conn.execute(
                """
                INSERT INTO interactions (
                    person_id,
                    interaction_date,
                    interaction_type,
                    event_name,
                    location,
                    summary,
                    follow_up
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                (
                    person_id,
                    interaction_date,
                    interaction_type,
                    event_name,
                    location,
                    summary,
                    follow_up
                )
            )

            if cursor.rowcount == 0:
                return {
                    "ok": True,
                    "created": False,
                    "message": "Identical interaction already exists."
                }

            interaction_id = cursor.lastrowid

            if (
                interaction_type == "in_person"
                and interaction_date
            ):
                first = person["first_met_date"]
                last = person["last_met_date"]

                first = (
                    min(first, interaction_date)
                    if first
                    else interaction_date
                )

                last = (
                    max(last, interaction_date)
                    if last
                    else interaction_date
                )

                conn.execute(
                    """
                    UPDATE people
                    SET first_met_date = ?,
                        last_met_date = ?
                    WHERE person_id = ?
                    """,
                    (
                        first,
                        last,
                        person_id
                    )
                )

            row = conn.execute(
                """
                SELECT *
                FROM interactions
                WHERE interaction_id = ?
                """,
                (interaction_id,)
            ).fetchone()

            return {
                "ok": True,
                "created": True,
                "interaction": data_record(dict(row)),
                "person": data_record(
                    get_person(conn, person_id)
                )
            }

    except InputSafetyError:
        return error_result("INVALID_INPUT")

    except sqlite3.IntegrityError:
        return error_result("RECORD_CONFLICT")

    except sqlite3.Error:
        return error_result("STORAGE_ERROR")


# ============================================================
# 7. Tool: get_interactions
# ============================================================


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False
    )
)
def get_interactions(
    person_id: int,
    limit: int = 50
) -> dict:
    """Returns recorded fictional interactions for a person."""

    try:
        limit = clean_limit(limit)

        with database() as conn:
            person = get_person(
                conn,
                person_id
            )

            if person is None:
                return error_result(
                    "PERSON_NOT_FOUND"
                )

            rows = conn.execute(
                """
                SELECT *
                FROM interactions
                WHERE person_id = ?

                ORDER BY
                    interaction_date IS NULL,
                    interaction_date DESC,
                    interaction_id DESC

                LIMIT ?
                """,
                (
                    person_id,
                    limit
                )
            ).fetchall()

            interactions = [
                dict(row)
                for row in rows
            ]

            return {
                "ok": True,
                "person": data_record(person),
                "count": len(interactions),
                "interactions": data_records(
                    interactions
                )
            }

    except InputSafetyError:
        return error_result("INVALID_INPUT")

    except sqlite3.Error:
        return error_result("STORAGE_ERROR")


# ============================================================
# 8. Tool: update_person
# ============================================================


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=True,
        openWorldHint=False
    )
)
def update_person(
    person_id: int,
    name: str | None = None,
    organization: str | None = None,
    role: str | None = None,
    interests: str | None = None,
    relationship_type: str | None = None,
    meeting_context: str | None = None,
    notes: str | None = None
) -> dict:
    """Updates specified fields of a fictional person record."""

    try:
        requested = {
            "name": name,
            "organization": organization,
            "role": role,
            "interests": interests,
            "relationship_type": relationship_type,
            "meeting_context": meeting_context,
            "notes": notes
        }

        changes = {
            key: clean_text(value)
            for key, value in requested.items()
            if value is not None
        }

        if "name" in changes and not changes["name"]:
            return error_result("NAME_REQUIRED")

        with database() as conn:
            conn.execute("BEGIN IMMEDIATE")

            before = get_person(
                conn,
                person_id
            )

            if before is None:
                return error_result(
                    "PERSON_NOT_FOUND"
                )

            changes = {
                key: value
                for key, value in changes.items()
                if before.get(key) != value
            }

            if not changes:
                return {
                    "ok": True,
                    "updated": False,
                    "person": data_record(before)
                }

            assignments = ", ".join(
                f"{field} = ?"
                for field in changes
            )

            params = (
                list(changes.values())
                + [person_id]
            )

            conn.execute(
                f"""
                UPDATE people
                SET {assignments}
                WHERE person_id = ?
                """,
                params
            )

            after = get_person(
                conn,
                person_id
            )

            return {
                "ok": True,
                "updated": True,
                "before": data_record(before),
                "person": data_record(after)
            }

    except InputSafetyError:
        return error_result("INVALID_INPUT")

    except sqlite3.IntegrityError:
        return error_result("RECORD_CONFLICT")

    except sqlite3.Error:
        return error_result("STORAGE_ERROR")


# ============================================================
# 9. Health endpoints
# ============================================================


@mcp.custom_route("/", methods=["GET"])
@mcp.custom_route("/health", methods=["GET"])
async def health_check(request):
    return JSONResponse(
        {"status": "ok"}
    )


# ============================================================
# 10. Server startup
# ============================================================


if __name__ == "__main__":
    print(
        "MEMORIA Memory Server v1.0.3 starting",
        flush=True
    )

    initialize_database()

    print(
        "Database initialized successfully",
        flush=True
    )

    print(
        "Starting MCP on 0.0.0.0:8000/mcp",
        flush=True
    )

    mcp.run(
        transport="streamable-http"
    )
