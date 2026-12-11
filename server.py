import os
import sqlite3
from pathlib import Path
from datetime import date
from contextlib import contextmanager
from mcp.server.fastmcp import FastMCP
from starlette.responses import JSONResponse

# MEMORIA Memory Server v1.0.0
# Synthetic data, single-user demonstration only.
# No external database or outbound data transfer.

DB_PATH = Path(
    os.getenv("MEMORIA_DB_PATH", "/app/data/memoria.db")
)

DB_PATH.parent.mkdir(parents=True, exist_ok=True)

mcp = FastMCP(
    "MEMORIA Memory Server",
    host="0.0.0.0",
    port=8000,
    stateless_http=True,
    json_response=True,
)


@contextmanager
def database():
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            yield conn
    finally:
        conn.close()


def initialize_database():
    with database() as conn:
        conn.executescript("""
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
            FOREIGN KEY (person_id)
                REFERENCES people(person_id)
                ON DELETE RESTRICT
        );

        CREATE UNIQUE INDEX IF NOT EXISTS
        idx_people_unique ON people (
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

        CREATE UNIQUE INDEX IF NOT EXISTS
        idx_interactions_unique ON interactions (
            person_id,
            COALESCE(interaction_date, ''),
            COALESCE(interaction_type, ''),
            COALESCE(event_name, ''),
            COALESCE(location, ''),
            COALESCE(summary, ''),
            COALESCE(follow_up, '')
        );
        """)


def clean_text(value):
    if value is None:
        return None
    value = value.strip()
    if len(value) > 4000:
        raise ValueError("Text is too long.")
    return value or None


def clean_date(value):
    if value is None:
        return None
    return date.fromisoformat(value).isoformat()


def get_person(conn, person_id):
    row = conn.execute(
        "SELECT * FROM people WHERE person_id = ?",
        (person_id,)
    ).fetchone()
    return dict(row) if row else None


@mcp.tool()
def save_person(
    name: str,
    organization: str | None = None,
    role: str | None = None,
    interests: str | None = None,
    relationship_type: str | None = None,
    first_met_date: str | None = None,
    last_met_date: str | None = None,
    meeting_context: str | None = None,
    notes: str | None = None,
) -> dict:
    """Save a fictional person after checking existing people."""

    name = clean_text(name)
    if not name:
        return {"ok": False, "error": "Name is required."}

    first_met_date = clean_date(first_met_date)
    last_met_date = clean_date(last_met_date)

    if (
        first_met_date and last_met_date
        and first_met_date > last_met_date
    ):
        return {"ok": False, "error": "Invalid meeting dates."}

    values = (
        name,
        clean_text(organization),
        clean_text(role),
        clean_text(interests),
        clean_text(relationship_type),
        first_met_date,
        last_met_date,
        clean_text(meeting_context),
        clean_text(notes),
    )

    with database() as conn:
        cursor = conn.execute("""
            INSERT INTO people (
                name, organization, role, interests,
                relationship_type, first_met_date,
                last_met_date, meeting_context, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
        """, values)

        if cursor.rowcount == 0:
            return {
                "ok": True,
                "created": False,
                "message": "An identical record already exists."
            }

        return {
            "ok": True,
            "created": True,
            "person": get_person(conn, cursor.lastrowid)
        }


@mcp.tool()
def search_people(keyword: str = "", limit: int = 50) -> dict:
    """Search fictional people by name, role, interests or context.

    An empty keyword returns the people list.
    Includes the latest recorded contact date.
    """

    keyword = keyword.strip()
    limit = max(1, min(limit, 100))
    pattern = f"%{keyword}%"

    with database() as conn:
        rows = conn.execute("""
            SELECT p.*,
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
            WHERE p.name LIKE ?
               OR COALESCE(p.organization, '') LIKE ?
               OR COALESCE(p.role, '') LIKE ?
               OR COALESCE(p.interests, '') LIKE ?
               OR COALESCE(p.meeting_context, '') LIKE ?
               OR COALESCE(p.notes, '') LIKE ?
            ORDER BY p.person_id
            LIMIT ?
        """, (pattern,) * 6 + (limit,)).fetchall()

        return {
            "ok": True,
            "count": len(rows),
            "people": [dict(row) for row in rows]
        }


@mcp.tool()
def save_interaction(
    person_id: int,
    interaction_date: str | None = None,
    interaction_type: str | None = None,
    event_name: str | None = None,
    location: str | None = None,
    summary: str | None = None,
    follow_up: str | None = None,
) -> dict:
    """Save a fictional interaction and update in-person meeting dates.

    Use in_person, message, call, online or other.
    Record the actor and recipient of any follow-up promise.
    """

    interaction_date = clean_date(interaction_date)
    interaction_type = clean_text(interaction_type)

    allowed = {
        "in_person", "message", "call", "online", "other", None
    }

    if interaction_type not in allowed:
        return {"ok": False, "error": "Invalid interaction type."}

    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")

        person = get_person(conn, person_id)
        if person is None:
            return {"ok": False, "error": "Person not found."}

        cursor = conn.execute("""
            INSERT INTO interactions (
                person_id, interaction_date, interaction_type,
                event_name, location, summary, follow_up
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
        """, (
            person_id,
            interaction_date,
            interaction_type,
            clean_text(event_name),
            clean_text(location),
            clean_text(summary),
            clean_text(follow_up),
        ))

        if cursor.rowcount == 0:
            return {
                "ok": True,
                "created": False,
                "message": "An identical interaction already exists."
            }

        interaction_id = cursor.lastrowid

        if interaction_type == "in_person" and interaction_date:
            first = person["first_met_date"]
            last = person["last_met_date"]

            first = min(first, interaction_date) if first else interaction_date
            last = max(last, interaction_date) if last else interaction_date

            conn.execute("""
                UPDATE people
                SET first_met_date = ?, last_met_date = ?
                WHERE person_id = ?
            """, (first, last, person_id))

        row = conn.execute("""
            SELECT * FROM interactions
            WHERE interaction_id = ?
        """, (interaction_id,)).fetchone()

        return {
            "ok": True,
            "created": True,
            "interaction": dict(row),
            "person": get_person(conn, person_id)
        }


@mcp.tool()
def get_interactions(
    person_id: int,
    limit: int = 50
) -> dict:
    """Retrieve a fictional person's recorded interactions."""

    limit = max(1, min(limit, 100))

    with database() as conn:
        person = get_person(conn, person_id)

        if person is None:
            return {"ok": False, "error": "Person not found."}

        rows = conn.execute("""
            SELECT * FROM interactions
            WHERE person_id = ?
            ORDER BY
                interaction_date IS NULL,
                interaction_date DESC,
                interaction_id DESC
            LIMIT ?
        """, (person_id, limit)).fetchall()

        return {
            "ok": True,
            "person": person,
            "count": len(rows),
            "interactions": [dict(row) for row in rows]
        }


@mcp.tool()
def update_person(
    person_id: int,
    name: str | None = None,
    organization: str | None = None,
    role: str | None = None,
    interests: str | None = None,
    relationship_type: str | None = None,
    meeting_context: str | None = None,
    notes: str | None = None,
) -> dict:
    """Update only explicitly requested fictional person fields.

    Unspecified fields remain unchanged.
    Search for the exact person before calling this tool.
    For interests, supply the complete corrected interest list.
    """

    requested = {
        "name": name,
        "organization": organization,
        "role": role,
        "interests": interests,
        "relationship_type": relationship_type,
        "meeting_context": meeting_context,
        "notes": notes,
    }

    changes = {
        key: clean_text(value)
        for key, value in requested.items()
        if value is not None
    }

    if "name" in changes and not changes["name"]:
        return {"ok": False, "error": "Name cannot be empty."}

    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        before = get_person(conn, person_id)

        if before is None:
            return {"ok": False, "error": "Person not found."}

        if not changes:
            return {
                "ok": True,
                "updated": False,
                "person": before
            }

        assignments = ", ".join(
            f"{field} = ?" for field in changes
        )

        params = list(changes.values()) + [person_id]

        conn.execute(
            f"UPDATE people SET {assignments} WHERE person_id = ?",
            params
        )

        return {
            "ok": True,
            "updated": True,
            "before": before,
            "person": get_person(conn, person_id)
        }


@mcp.custom_route("/", methods=["GET"])
@mcp.custom_route("/health", methods=["GET"])
async def health_check(request):
    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    print("MEMORIA Memory Server starting", flush=True)
    print(f"Database path: {DB_PATH}", flush=True)

    initialize_database()

    print("Database initialized successfully", flush=True)
    print("Starting MCP on 0.0.0.0:8000/mcp", flush=True)

    mcp.run(transport="streamable-http")
