import sqlite3
import pandas as pd

DB_NAME = "roster.db"


def get_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_tables():
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS pods (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        pod_lead_name TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        role TEXT NOT NULL,
        pod_id INTEGER NOT NULL,
        weekly_off_day TEXT NOT NULL,
        preferred_off_day TEXT NOT NULL,
        is_active INTEGER DEFAULT 1,
        FOREIGN KEY (pod_id) REFERENCES pods(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS brands (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        category TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS processes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS brand_process_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        brand_id INTEGER NOT NULL,
        process_id INTEGER NOT NULL,
        operating_calendar TEXT NOT NULL,
        min_daily_staff INTEGER DEFAULT 1,
        UNIQUE(brand_id, process_id),
        FOREIGN KEY (brand_id) REFERENCES brands(id),
        FOREIGN KEY (process_id) REFERENCES processes(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS assignments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        brand_id INTEGER NOT NULL,
        process_id INTEGER NOT NULL,
        UNIQUE(employee_id, brand_id, process_id),
        FOREIGN KEY (employee_id) REFERENCES employees(id),
        FOREIGN KEY (brand_id) REFERENCES brands(id),
        FOREIGN KEY (process_id) REFERENCES processes(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS public_holidays (
        date TEXT PRIMARY KEY,
        name TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS employee_leaves (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        leave_date TEXT NOT NULL,
        leave_type TEXT NOT NULL,
        status TEXT DEFAULT 'APPROVED',
        FOREIGN KEY (employee_id) REFERENCES employees(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS roster_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        month_year TEXT NOT NULL,
        date TEXT NOT NULL,
        employee_id INTEGER NOT NULL,
        brand_id INTEGER NOT NULL,
        process_id INTEGER NOT NULL,
        status TEXT NOT NULL,
        is_manual_override INTEGER DEFAULT 0,
        FOREIGN KEY (employee_id) REFERENCES employees(id),
        FOREIGN KEY (brand_id) REFERENCES brands(id),
        FOREIGN KEY (process_id) REFERENCES processes(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS conflict_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        month_year TEXT NOT NULL,
        date TEXT NOT NULL,
        severity TEXT NOT NULL,
        brand_id INTEGER,
        process_id INTEGER,
        employee_id INTEGER,
        message TEXT NOT NULL,
        suggested_backup TEXT
    )
    """)

    conn.commit()
    conn.close()


def query_df(sql, params=()):
    conn = get_connection()
    df = pd.read_sql_query(sql, conn, params=params)
    conn.close()
    return df


def add_assignment(employee_id, brand_id, process_id):
    conn = get_connection()
    conn.execute(
        "INSERT OR IGNORE INTO assignments (employee_id, brand_id, process_id) VALUES (?, ?, ?)",
        (employee_id, brand_id, process_id),
    )
    conn.commit()
    conn.close()


def remove_assignment(assignment_id):
    conn = get_connection()
    conn.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
    conn.commit()
    conn.close()


def add_leave(employee_id, leave_date, leave_type):
    conn = get_connection()
    conn.execute(
        "INSERT INTO employee_leaves (employee_id, leave_date, leave_type, status) VALUES (?, ?, ?, 'APPROVED')",
        (employee_id, leave_date, leave_type),
    )
    conn.commit()
    conn.close()


def update_brand_rule(brand_id, process_id, operating_calendar, min_daily_staff):
    conn = get_connection()
    conn.execute(
        """
        UPDATE brand_process_rules
        SET operating_calendar = ?, min_daily_staff = ?
        WHERE brand_id = ? AND process_id = ?
        """,
        (operating_calendar, min_daily_staff, brand_id, process_id),
    )
    conn.commit()
    conn.close()


if __name__ == "__main__":
    create_tables()
    tables = query_df("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    print("Database ready. Tables created:")
    print(tables["name"].tolist())