import calendar
from datetime import datetime
from database import get_connection


def is_brand_process_operating(operating_calendar, date_str, holiday_dates):
    day_name = datetime.strptime(date_str, "%Y-%m-%d").strftime("%A")

    if operating_calendar == "365_days":
        return True
    if operating_calendar == "daily_except_holidays":
        return date_str not in holiday_dates
    if operating_calendar == "sundays_and_holidays_off":
        return day_name != "Sunday" and date_str not in holiday_dates
    return True


def find_suggested_backup(conn, date_str, brand_id, process_id, exclude_emp_ids):
    cur = conn.cursor()
    day_name = datetime.strptime(date_str, "%Y-%m-%d").strftime("%A")

    rule_pod = cur.execute(
        """
        SELECT DISTINCT e.pod_id
        FROM assignments a
        JOIN employees e ON a.employee_id = e.id
        WHERE a.brand_id = ? AND a.process_id = ?
        LIMIT 1
        """,
        (brand_id, process_id),
    ).fetchone()
    target_pod = rule_pod["pod_id"] if rule_pod else None

    candidates = cur.execute(
        """
        SELECT id, name, role, pod_id, weekly_off_day
        FROM employees
        WHERE is_active = 1
        """
    ).fetchall()

    leave_rows = cur.execute(
        "SELECT employee_id FROM employee_leaves WHERE leave_date = ? AND status = 'APPROVED'",
        (date_str,),
    ).fetchall()
    on_leave = {row["employee_id"] for row in leave_rows}

    best_name = "No available backup"
    best_score = -1

    for emp in candidates:
        if emp["id"] in exclude_emp_ids or emp["id"] in on_leave:
            continue
        if emp["weekly_off_day"] == day_name:
            continue

        score = 0
        if target_pod is not None and emp["pod_id"] == target_pod:
            score += 3
        if "Float" in emp["role"]:
            score += 2

        load = cur.execute(
            """
            SELECT COUNT(*) FROM roster_entries
            WHERE date = ? AND employee_id = ? AND status = 'WORKING'
            """,
            (date_str, emp["id"]),
        ).fetchone()[0]

        if load == 0:
            score += 2
        elif load == 1:
            score += 1

        if score > best_score:
            best_score = score
            best_name = f"{emp['name']} ({emp['role']})"

    return best_name


def generate_roster(month_year):
    conn = get_connection()
    cur = conn.cursor()

    year, month = map(int, month_year.split("-"))
    num_days = calendar.monthrange(year, month)[1]
    dates = [f"{year:04d}-{month:02d}-{d:02d}" for d in range(1, num_days + 1)]

    cur.execute("DELETE FROM roster_entries WHERE month_year = ?", (month_year,))

    holiday_rows = cur.execute("SELECT date FROM public_holidays").fetchall()
    holiday_dates = {row["date"] for row in holiday_rows}

    leave_rows = cur.execute(
        "SELECT employee_id, leave_date, leave_type FROM employee_leaves WHERE status = 'APPROVED'"
    ).fetchall()
    leave_map = {(row["employee_id"], row["leave_date"]): row["leave_type"] for row in leave_rows}

    assignments = cur.execute(
        """
        SELECT a.employee_id, a.brand_id, a.process_id,
               e.weekly_off_day, e.preferred_off_day,
               COALESCE(r.operating_calendar, 'daily_except_holidays') AS operating_calendar
        FROM assignments a
        JOIN employees e ON a.employee_id = e.id
        LEFT JOIN brand_process_rules r
          ON a.brand_id = r.brand_id AND a.process_id = r.process_id
        WHERE e.is_active = 1
        """
    ).fetchall()

    entries = []
    for date_str in dates:
        day_name = datetime.strptime(date_str, "%Y-%m-%d").strftime("%A")

        for item in assignments:
            emp_id = item["employee_id"]
            brand_id = item["brand_id"]
            proc_id = item["process_id"]
            op_cal = item["operating_calendar"]

            leave_type = leave_map.get((emp_id, date_str))
            if leave_type == "comp_off":
                status = "COMP_OFF"
            elif leave_type in ("planned_leave", "emergency_leave"):
                status = "PLANNED_LEAVE"
            elif date_str in holiday_dates and op_cal != "365_days":
                status = "PUBLIC_HOLIDAY"
            elif day_name == item["weekly_off_day"]:
                status = "WEEKLY_OFF"
            else:
                status = "WORKING"

            entries.append((month_year, date_str, emp_id, brand_id, proc_id, status, 0))

    cur.executemany(
        """
        INSERT INTO roster_entries
        (month_year, date, employee_id, brand_id, process_id, status, is_manual_override)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        entries,
    )
    conn.commit()
    conn.close()

    validate_roster(month_year)


def validate_roster(month_year):
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("DELETE FROM conflict_logs WHERE month_year = ?", (month_year,))

    year, month = map(int, month_year.split("-"))
    num_days = calendar.monthrange(year, month)[1]
    dates = [f"{year:04d}-{month:02d}-{d:02d}" for d in range(1, num_days + 1)]

    holiday_dates = {
        row["date"] for row in cur.execute("SELECT date FROM public_holidays").fetchall()
    }

    rules = cur.execute(
        """
        SELECT r.brand_id, r.process_id, r.operating_calendar, r.min_daily_staff,
               b.name AS brand_name, p.name AS process_name
        FROM brand_process_rules r
        JOIN brands b ON r.brand_id = b.id
        JOIN processes p ON r.process_id = p.id
        """
    ).fetchall()

    conflicts = []
    for date_str in dates:
        for rule in rules:
            if not is_brand_process_operating(rule["operating_calendar"], date_str, holiday_dates):
                continue

            rows = cur.execute(
                """
                SELECT re.employee_id, re.status, e.name AS emp_name
                FROM roster_entries re
                JOIN employees e ON re.employee_id = e.id
                WHERE re.month_year = ? AND re.date = ?
                  AND re.brand_id = ? AND re.process_id = ?
                """,
                (month_year, date_str, rule["brand_id"], rule["process_id"]),
            ).fetchall()

            working = [r for r in rows if r["status"] == "WORKING"]
            if len(working) < rule["min_daily_staff"]:
                off_reasons = [f"{r['emp_name']} ({r['status']})" for r in rows if r["status"] != "WORKING"]
                reason_text = ", ".join(off_reasons) if off_reasons else "No employee assigned"
                exclude_ids = {r["employee_id"] for r in rows}
                backup = find_suggested_backup(conn, date_str, rule["brand_id"], rule["process_id"], exclude_ids)

                msg = (
                    f"{rule['brand_name']} - {rule['process_name']} needs {rule['min_daily_staff']} staff "
                    f"but has {len(working)}. Off/Unavailable: {reason_text}."
                )
                conflicts.append((
                    month_year, date_str, "HARD_GAP",
                    rule["brand_id"], rule["process_id"], None, msg, backup
                ))

    pref_rows = cur.execute(
        """
        SELECT DISTINCT re.date, re.employee_id, re.brand_id, re.process_id,
               e.name AS emp_name, e.preferred_off_day, b.name AS brand_name, p.name AS process_name
        FROM roster_entries re
        JOIN employees e ON re.employee_id = e.id
        JOIN brands b ON re.brand_id = b.id
        JOIN processes p ON re.process_id = p.id
        WHERE re.month_year = ? AND re.status = 'WORKING'
          AND e.weekly_off_day != e.preferred_off_day
        """,
        (month_year,),
    ).fetchall()

    for row in pref_rows:
        day_name = datetime.strptime(row["date"], "%Y-%m-%d").strftime("%A")
        if day_name == row["preferred_off_day"]:
            msg = (
                f"{row['emp_name']} scheduled WORKING on preferred off-day ({row['preferred_off_day']}) "
                f"to maintain {row['brand_name']} ({row['process_name']}) coverage."
            )
            conflicts.append((
                month_year, row["date"], "SOFT_PREFERENCE",
                row["brand_id"], row["process_id"], row["employee_id"], msg, "Client coverage prioritized"
            ))

    cur.executemany(
        """
        INSERT INTO conflict_logs
        (month_year, date, severity, brand_id, process_id, employee_id, message, suggested_backup)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        conflicts,
    )
    conn.commit()
    conn.close()


def get_roster_kpis(month_year):
    conn = get_connection()
    cur = conn.cursor()

    total_shifts = cur.execute(
        "SELECT COUNT(*) FROM roster_entries WHERE month_year = ? AND status = 'WORKING'",
        (month_year,),
    ).fetchone()[0]

    hard_gaps = cur.execute(
        "SELECT COUNT(*) FROM conflict_logs WHERE month_year = ? AND severity = 'HARD_GAP'",
        (month_year,),
    ).fetchone()[0]

    soft_overrides = cur.execute(
        "SELECT COUNT(*) FROM conflict_logs WHERE month_year = ? AND severity = 'SOFT_PREFERENCE'",
        (month_year,),
    ).fetchone()[0]

    year, month = map(int, month_year.split("-"))
    num_days = calendar.monthrange(year, month)[1]
    dates = [f"{year:04d}-{month:02d}-{d:02d}" for d in range(1, num_days + 1)]
    holiday_dates = {
        row["date"] for row in cur.execute("SELECT date FROM public_holidays").fetchall()
    }
    rules = cur.execute("SELECT operating_calendar, min_daily_staff FROM brand_process_rules").fetchall()

    required_slots = 0
    for date_str in dates:
        for rule in rules:
            if is_brand_process_operating(rule["operating_calendar"], date_str, holiday_dates):
                required_slots += rule["min_daily_staff"]

    conn.close()

    covered_slots = max(required_slots - hard_gaps, 0)
    coverage_pct = round((covered_slots / required_slots) * 100, 1) if required_slots > 0 else 100.0

    return {
        "total_shifts": total_shifts,
        "required_slots": required_slots,
        "covered_slots": covered_slots,
        "coverage_health": coverage_pct,
        "hard_gaps": hard_gaps,
        "soft_overrides": soft_overrides,
    }


def simulate_unavailability(month_year, employee_id, date_str):
    conn = get_connection()
    cur = conn.cursor()
    holiday_dates = {
        row["date"] for row in cur.execute("SELECT date FROM public_holidays").fetchall()
    }

    assigned = cur.execute(
        """
        SELECT a.brand_id, a.process_id, b.name AS brand_name, p.name AS process_name,
               COALESCE(r.operating_calendar, 'daily_except_holidays') AS operating_calendar,
               COALESCE(r.min_daily_staff, 1) AS min_daily_staff
        FROM assignments a
        JOIN brands b ON a.brand_id = b.id
        JOIN processes p ON a.process_id = p.id
        LEFT JOIN brand_process_rules r
          ON a.brand_id = r.brand_id AND a.process_id = r.process_id
        WHERE a.employee_id = ?
        """,
        (employee_id,),
    ).fetchall()

    results = []
    for item in assigned:
        if not is_brand_process_operating(item["operating_calendar"], date_str, holiday_dates):
            results.append({
                "Brand": item["brand_name"],
                "Process": item["process_name"],
                "Impact": "NO_IMPACT (Client Closed)",
                "Backup Suggestion": "-",
            })
            continue

        remaining_working = cur.execute(
            """
            SELECT COUNT(*) FROM roster_entries
            WHERE month_year = ? AND date = ? AND brand_id = ? AND process_id = ?
              AND employee_id != ? AND status = 'WORKING'
            """,
            (month_year, date_str, item["brand_id"], item["process_id"], employee_id),
        ).fetchone()[0]

        if remaining_working < item["min_daily_staff"]:
            backup = find_suggested_backup(conn, date_str, item["brand_id"], item["process_id"], {employee_id})
            results.append({
                "Brand": item["brand_name"],
                "Process": item["process_name"],
                "Impact": f"HARD_GAP (Only {remaining_working}/{item['min_daily_staff']} left)",
                "Backup Suggestion": backup,
            })
        else:
            results.append({
                "Brand": item["brand_name"],
                "Process": item["process_name"],
                "Impact": f"COVERED_BY_TEAM ({remaining_working}/{item['min_daily_staff']} working)",
                "Backup Suggestion": "Not needed",
            })

    conn.close()
    return results


if __name__ == "__main__":
    generate_roster("2026-12")
    kpis = get_roster_kpis("2026-12")
    print("Roster generated for 2026-12:")
    print(kpis)