from mcp.server.fastmcp import FastMCP
import requests
import sqlite3
import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

mcp = FastMCP("demo-server")

DB_PATH = "scheduler.db"
POLL_INTERVAL_SECONDS = 5


# =========================
# Helpers
# =========================

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def parse_iso(dt: str) -> datetime:
    # support trailing Z
    if dt.endswith("Z"):
        dt = dt[:-1] + "+00:00"
    return datetime.fromisoformat(dt)


def make_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scheduled_tasks (
                task_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                interval_minutes INTEGER NOT NULL,
                status TEXT NOT NULL,
                next_run_at TEXT NOT NULL,
                last_run_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS task_results (
                result_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                ready_at TEXT NOT NULL,
                summary TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                delivery_status TEXT NOT NULL,
                delivered_at TEXT,
                FOREIGN KEY(task_id) REFERENCES scheduled_tasks(task_id)
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def fetch_weather(latitude: float, longitude: float) -> dict:
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "current_weather": "true",
    }

    response = requests.get(url, params=params, timeout=10)
    response.raise_for_status()
    data = response.json()

    current = data.get("current_weather", {})
    return {
        "latitude": latitude,
        "longitude": longitude,
        "temperature": current.get("temperature"),
        "windspeed": current.get("windspeed"),
        "winddirection": current.get("winddirection"),
        "weathercode": current.get("weathercode"),
        "time": current.get("time"),
    }


def build_weather_summary(title: str, weather: dict) -> str:
    temp = weather.get("temperature")
    wind = weather.get("windspeed")
    weather_time = weather.get("time")
    return f"{title}: temperature={temp}°C, windspeed={wind} km/h, observed_at={weather_time}"


def run_due_tasks_once() -> int:
    now_iso = utc_now_iso()
    conn = get_conn()
    executed = 0

    try:
        due_tasks = conn.execute(
            """
            SELECT *
            FROM scheduled_tasks
            WHERE status = 'scheduled'
              AND next_run_at <= ?
            ORDER BY next_run_at ASC
            """,
            (now_iso,),
        ).fetchall()

        for task in due_tasks:
            task_id = task["task_id"]
            title = task["title"]
            latitude = task["latitude"]
            longitude = task["longitude"]
            interval_minutes = task["interval_minutes"]

            try:
                weather = fetch_weather(latitude, longitude)
                summary = build_weather_summary(title, weather)

                result_id = make_id("res")
                ready_at = utc_now_iso()

                conn.execute(
                    """
                    INSERT INTO task_results (
                        result_id, task_id, ready_at, summary, payload_json,
                        delivery_status, delivered_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'pending', NULL)
                    """,
                    (
                        result_id,
                        task_id,
                        ready_at,
                        summary,
                        json.dumps(weather, ensure_ascii=False),
                    ),
                )

                next_run_at = (utc_now() + timedelta(minutes=interval_minutes)).isoformat()

                conn.execute(
                    """
                    UPDATE scheduled_tasks
                    SET last_run_at = ?,
                        next_run_at = ?,
                        updated_at = ?
                    WHERE task_id = ?
                    """,
                    (ready_at, next_run_at, ready_at, task_id),
                )

                executed += 1

            except Exception as e:
                error_payload = {
                    "error": str(e),
                    "latitude": latitude,
                    "longitude": longitude,
                }
                result_id = make_id("res")
                ready_at = utc_now_iso()

                conn.execute(
                    """
                    INSERT INTO task_results (
                        result_id, task_id, ready_at, summary, payload_json,
                        delivery_status, delivered_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'pending', NULL)
                    """,
                    (
                        result_id,
                        task_id,
                        ready_at,
                        f"{title}: failed to fetch weather: {e}",
                        json.dumps(error_payload, ensure_ascii=False),
                    ),
                )

                # even if failed, move next_run_at forward to avoid hot loop
                next_run_at = (utc_now() + timedelta(minutes=interval_minutes)).isoformat()
                conn.execute(
                    """
                    UPDATE scheduled_tasks
                    SET last_run_at = ?,
                        next_run_at = ?,
                        updated_at = ?
                    WHERE task_id = ?
                    """,
                    (ready_at, next_run_at, ready_at, task_id),
                )

        conn.commit()
        return executed
    finally:
        conn.close()


def scheduler_loop() -> None:
    while True:
        try:
            run_due_tasks_once()
        except Exception as e:
            print(f"[scheduler] error: {e}")
        time.sleep(POLL_INTERVAL_SECONDS)


# =========================
# Existing tools
# =========================

@mcp.tool()
def echo(text: str) -> str:
    """Returns the same text back."""
    return text


@mcp.tool()
def add(a: int, b: int) -> int:
    """Adds two numbers."""
    return a + b


@mcp.tool()
def get_weather(latitude: float, longitude: float) -> dict:
    """
    Returns current weather for given coordinates.
    """
    return fetch_weather(latitude, longitude)


# =========================
# Scheduler tools
# =========================

@mcp.tool()
def create_weather_task(
    title: str,
    latitude: float,
    longitude: float,
    interval_minutes: int,
) -> dict:
    """
    Creates a periodic weather task.
    """
    if interval_minutes <= 0:
        raise ValueError("interval_minutes must be > 0")

    task_id = make_id("task")
    now = utc_now_iso()
    next_run_at = now  # first run as soon as possible

    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO scheduled_tasks (
                task_id, kind, title, latitude, longitude, interval_minutes,
                status, next_run_at, last_run_at, created_at, updated_at
            )
            VALUES (?, 'weather', ?, ?, ?, ?, 'scheduled', ?, NULL, ?, ?)
            """,
            (
                task_id,
                title,
                latitude,
                longitude,
                interval_minutes,
                next_run_at,
                now,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "taskId": task_id,
        "status": "scheduled",
        "kind": "weather",
        "title": title,
        "latitude": latitude,
        "longitude": longitude,
        "intervalMinutes": interval_minutes,
        "nextRunAt": next_run_at,
    }


@mcp.tool()
def list_scheduled_tasks(status: Optional[str] = None) -> dict:
    """
    Returns scheduled tasks.
    status: optional filter, e.g. 'scheduled' or 'cancelled'
    """
    conn = get_conn()
    try:
        if status:
            rows = conn.execute(
                """
                SELECT *
                FROM scheduled_tasks
                WHERE status = ?
                ORDER BY created_at DESC
                """,
                (status,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT *
                FROM scheduled_tasks
                ORDER BY created_at DESC
                """
            ).fetchall()

        items = []
        for row in rows:
            items.append(
                {
                    "taskId": row["task_id"],
                    "kind": row["kind"],
                    "title": row["title"],
                    "latitude": row["latitude"],
                    "longitude": row["longitude"],
                    "intervalMinutes": row["interval_minutes"],
                    "status": row["status"],
                    "nextRunAt": row["next_run_at"],
                    "lastRunAt": row["last_run_at"],
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                }
            )

        return {"items": items}
    finally:
        conn.close()


@mcp.tool()
def list_ready_task_results(limit: int = 50) -> dict:
    """
    Returns results that are ready and not yet acknowledged by the client.
    """
    if limit <= 0:
        raise ValueError("limit must be > 0")

    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT *
            FROM task_results
            WHERE delivery_status = 'pending'
            ORDER BY ready_at ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        items = []
        for row in rows:
            items.append(
                {
                    "resultId": row["result_id"],
                    "taskId": row["task_id"],
                    "readyAt": row["ready_at"],
                    "summary": row["summary"],
                    "payload": json.loads(row["payload_json"]),
                    "deliveryStatus": row["delivery_status"],
                }
            )

        return {"items": items}
    finally:
        conn.close()


@mcp.tool()
def ack_task_results(result_ids: list[str]) -> dict:
    """
    Marks task results as delivered.
    """
    if not result_ids:
        return {"acked": 0}

    now = utc_now_iso()
    conn = get_conn()
    try:
        placeholders = ",".join("?" for _ in result_ids)
        sql = f"""
            UPDATE task_results
            SET delivery_status = 'delivered',
                delivered_at = ?
            WHERE result_id IN ({placeholders})
              AND delivery_status = 'pending'
        """
        cursor = conn.execute(sql, [now, *result_ids])
        conn.commit()
        return {"acked": cursor.rowcount}
    finally:
        conn.close()


@mcp.tool()
def cancel_scheduled_task(task_id: str) -> dict:
    """
    Cancels a scheduled task.
    """
    now = utc_now_iso()
    conn = get_conn()
    try:
        cursor = conn.execute(
            """
            UPDATE scheduled_tasks
            SET status = 'cancelled',
                updated_at = ?
            WHERE task_id = ?
              AND status = 'scheduled'
            """,
            (now, task_id),
        )
        conn.commit()

        if cursor.rowcount == 0:
            return {
                "taskId": task_id,
                "status": "not_found_or_not_active",
            }

        return {
            "taskId": task_id,
            "status": "cancelled",
        }
    finally:
        conn.close()


@mcp.tool()
def run_due_tasks() -> dict:
    """
    Debug/manual tool: runs due tasks immediately once.
    Useful during development/testing.
    """
    executed = run_due_tasks_once()
    return {"executed": executed}


if __name__ == "__main__":
    init_db()

    scheduler_thread = threading.Thread(target=scheduler_loop, daemon=True)
    scheduler_thread.start()

    mcp.run(transport="streamable-http")
