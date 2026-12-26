import io
import os
import re
import json
import sqlite3
import urllib.request
import urllib.error
from datetime import datetime
import pandas as pd
from flask import Flask, jsonify, request, render_template, send_file, redirect, url_for, session
from werkzeug.security import generate_password_hash, check_password_hash

from database import get_connection, query_df, add_leave, add_assignment, create_tables
from seed_data import seed_database
from scheduler import (
    generate_roster,
    validate_roster,
    get_roster_kpis,
    simulate_unavailability,
)


def load_env_file():
    if os.path.exists(".env"):
        with open(".env") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

load_env_file()

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "rosteriq-dev-secret-2026")


def ensure_auth_table():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'Operations Manager'
        )
    """)
    count = cur.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count == 0:
        cur.execute(
            "INSERT INTO users (name, email, password_hash, role) VALUES (?, ?, ?, ?)",
            ("Vivek Hotkar", "admin@rosteriq.in", generate_password_hash("admin123"), "Operations Manager"),
        )
        cur.execute(
            "INSERT INTO users (name, email, password_hash, role) VALUES (?, ?, ?, ?)",
            ("Rohan Mehta", "lead@rosteriq.in", generate_password_hash("lead123"), "Pod Lead"),
        )
    conn.commit()
    conn.close()


SLA_PENALTY_PER_GAP = 2000  # Est. ₹2,000 SLA breach / CSAT penalty per uncovered daily brand slot


def ensure_audit_table():
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            actor TEXT NOT NULL,
            action_type TEXT NOT NULL,
            target TEXT NOT NULL,
            details TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


def log_audit(action_type, target, details, actor=None):
    ensure_audit_table()
    if not actor:
        try:
            u = session.get("user")
            actor = f"{u['name']} ({u['role']})" if u else "System"
        except RuntimeError:
            actor = "System"
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_connection()
    conn.execute(
        "INSERT INTO audit_logs (timestamp, actor, action_type, target, details) VALUES (?, ?, ?, ?, ?)",
        (ts, actor, action_type, target, details),
    )
    conn.commit()
    conn.close()


STATUS_SHORT = {
    "WORKING": "W",
    "WEEKLY_OFF": "OFF",
    "PUBLIC_HOLIDAY": "HOL",
    "PLANNED_LEAVE": "LV",
    "COMP_OFF": "CO",
    "UNASSIGNED": "-",
}


def ensure_month_ready(month_year):
    """Make sure database is seeded and selected month has roster entries."""
    seed_database()
    count = query_df(
        "SELECT COUNT(*) AS c FROM roster_entries WHERE month_year = ?",
        (month_year,),
    )["c"][0]
    if count == 0:
        generate_roster(month_year)


def load_risk_map():
    """Load ML burnout/leave risk scores from Step 3 (indexed by employee_name)."""
    path = "ml_data/employee_risk_scores.csv"
    if not os.path.exists(path):
        return {}
    df = pd.read_csv(path)
    return df.set_index("employee_name").to_dict("index")


def compute_hr_payroll(month_year):
    """Calculate monthly working days, Sunday/Holiday overtime (1.5x), and payroll."""
    holidays = set(query_df("SELECT date FROM public_holidays")["date"].tolist())
    df = query_df(
        """
        SELECT e.id AS employee_id, e.name, e.role, p.name AS pod,
               re.date, re.status
        FROM roster_entries re
        JOIN employees e ON re.employee_id = e.id
        JOIN pods p ON e.pod_id = p.id
        WHERE re.month_year = ?
        GROUP BY e.id, re.date
        """,
        (month_year,),
    )
    if df.empty:
        return pd.DataFrame(), 0

    df["dt"] = pd.to_datetime(df["date"])
    df["is_sunday"] = df["dt"].dt.dayofweek == 6
    df["is_holiday"] = df["date"].isin(holidays)
    df["base_rate"] = df["role"].apply(lambda r: 1800 if "Lead" in str(r) else 1100)

    def calc_pay(row):
        if row["status"] != "WORKING":
            return 0
        mult = 1.5 if (row["is_sunday"] or row["is_holiday"]) else 1.0
        return row["base_rate"] * mult

    df["daily_pay"] = df.apply(calc_pay, axis=1)
    df["comp_off_earned"] = ((df["status"] == "WORKING") & (df["is_holiday"])).astype(int)
    df["sun_work"] = ((df["status"] == "WORKING") & (df["is_sunday"])).astype(int)

    summary = df.groupby(["employee_id", "name", "role", "pod"]).agg(
        working_days=("status", lambda s: int((s == "WORKING").sum())),
        weekly_offs=("status", lambda s: int((s == "WEEKLY_OFF").sum())),
        holidays_off=("status", lambda s: int((s == "PUBLIC_HOLIDAY").sum())),
        leaves=("status", lambda s: int(s.isin(["PLANNED_LEAVE", "COMP_OFF"]).sum())),
        sunday_shifts=("sun_work", "sum"),
        comp_offs_earned=("comp_off_earned", "sum"),
        total_payroll_inr=("daily_pay", "sum"),
    ).reset_index()

    total_cost = int(summary["total_payroll_inr"].sum())
    return summary, total_cost


@app.route("/login", methods=["GET", "POST"])
def login():
    ensure_auth_table()
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        conn = get_connection()
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        conn.close()
        if user and check_password_hash(user["password_hash"], password):
            session["user"] = {"id": user["id"], "name": user["name"], "email": user["email"], "role": user["role"]}
            return redirect(url_for("home"))
        return render_template("login.html", error="Invalid email or password.")
    return render_template("login.html", error=None)


@app.route("/signup", methods=["POST"])
def signup():
    ensure_auth_table()
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    role = request.form.get("role", "Operations Manager")
    password = request.form.get("password", "")
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO users (name, email, password_hash, role) VALUES (?, ?, ?, ?)",
            (name, email, generate_password_hash(password), role),
        )
        conn.commit()
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        session["user"] = {"id": user["id"], "name": user["name"], "email": user["email"], "role": user["role"]}
        return redirect(url_for("home"))
    except sqlite3.IntegrityError:
        return render_template("login.html", error="An account with this email already exists.")
    finally:
        conn.close()


@app.route("/demo_login", methods=["POST"])
def demo_login():
    ensure_auth_table()
    session["user"] = {"id": 1, "name": "Demo Ops Manager", "email": "admin@rosteriq.in", "role": "Operations Manager"}
    return redirect(url_for("home"))


@app.route("/logout")
def logout():
    session.pop("user", None)
    return redirect(url_for("login"))


@app.route("/")
def home():
    """Serve the Modern Interactive SaaS Web Page (login required)."""
    if "user" not in session:
        return redirect(url_for("login"))
    return render_template("index.html", user=session["user"])


@app.route("/api/dashboard")
def api_dashboard():
    month = request.args.get("month", "2026-12")
    pod_filter = request.args.get("pod", "All")
    ensure_month_ready(month)

    kpis = get_roster_kpis(month)
    risk_map = load_risk_map()
    payroll_df, total_payroll = compute_hr_payroll(month)

    emps_df = query_df("""
        SELECT e.id, e.name, e.role, p.name AS pod, p.pod_lead_name,
               e.weekly_off_day, e.preferred_off_day
        FROM employees e
        JOIN pods p ON e.pod_id = p.id
        WHERE e.is_active = 1
        ORDER BY p.name, e.name
    """)
    emps = []
    high_risk_count = 0
    for _, r in emps_df.iterrows():
        rm = risk_map.get(r["name"], {})
        risk_pct = float(rm.get("leave_risk_pct", 20.0))
        risk_lvl = str(rm.get("risk_level", "Low"))
        if risk_lvl == "High":
            high_risk_count += 1
        emps.append({
            "id": int(r["id"]),
            "name": r["name"],
            "role": r["role"],
            "pod": r["pod"],
            "pod_lead": r["pod_lead_name"],
            "weekly_off": r["weekly_off_day"],
            "leave_risk_pct": risk_pct,
            "risk_level": risk_lvl,
        })

    sql = """
        SELECT e.id AS employee_id, e.name AS employee, e.role, p.name AS pod,
               re.date, re.status
        FROM roster_entries re
        JOIN employees e ON re.employee_id = e.id
        JOIN pods p ON e.pod_id = p.id
        WHERE re.month_year = ?
    """
    params = [month]
    if pod_filter != "All":
        sql += " AND p.name = ?"
        params.append(pod_filter)
    sql += " GROUP BY e.id, re.date ORDER BY p.name, e.name, re.date"

    entries_df = query_df(sql, tuple(params))
    dates = sorted(entries_df["date"].unique().tolist()) if not entries_df.empty else []

    matrix = []
    if not entries_df.empty:
        for (emp_id, emp_name, role, pod), grp in entries_df.groupby(
            ["employee_id", "employee", "role", "pod"], sort=False
        ):
            rm = risk_map.get(emp_name, {})
            day_map = {
                row["date"]: {
                    "status": row["status"],
                    "code": STATUS_SHORT.get(row["status"], "-"),
                }
                for _, row in grp.iterrows()
            }
            matrix.append({
                "employee_id": int(emp_id),
                "employee": emp_name,
                "role": role,
                "pod": pod,
                "risk_level": str(rm.get("risk_level", "Low")),
                "leave_risk_pct": float(rm.get("leave_risk_pct", 20.0)),
                "days": day_map,
            })

    conflicts_df = query_df(
        """
        SELECT cl.date, cl.severity, b.name AS brand, pr.name AS process,
               cl.message, cl.suggested_backup
        FROM conflict_logs cl
        LEFT JOIN brands b ON cl.brand_id = b.id
        LEFT JOIN processes pr ON cl.process_id = pr.id
        WHERE cl.month_year = ?
        ORDER BY cl.date, cl.severity
        """,
        (month,),
    )

    brands_df = query_df("""
        SELECT b.id, b.name, b.category,
               COUNT(DISTINCT a.employee_id) AS emp_count,
               GROUP_CONCAT(DISTINCT pr.name) AS processes
        FROM brands b
        LEFT JOIN assignments a ON b.id = a.brand_id
        LEFT JOIN processes pr ON a.process_id = pr.id
        GROUP BY b.id
        ORDER BY emp_count DESC, b.name
    """)
    brand_gaps = (
        conflicts_df[conflicts_df["severity"] == "HARD_GAP"]
        .groupby("brand")
        .size()
        .to_dict()
        if not conflicts_df.empty
        else {}
    )
    brands_list = []
    for _, b in brands_df.iterrows():
        brands_list.append({
            "id": int(b["id"]),
            "name": b["name"],
            "category": b["category"],
            "staffing_type": "Multi" if int(b["emp_count"]) >= 2 else "Single",
            "emp_count": int(b["emp_count"]),
            "processes": b["processes"] or "",
            "hard_gaps": int(brand_gaps.get(b["name"], 0)),
        })

    pods = query_df("SELECT id, name, pod_lead_name FROM pods ORDER BY name").to_dict("records")
    processes = query_df("SELECT id, name FROM processes ORDER BY id").to_dict("records")

    kpis["high_risk_employees"] = high_risk_count
    kpis["est_monthly_payroll_inr"] = total_payroll

    # Build Pod Health Scorecard (Alpha / Beta / Gamma / Delta)
    pod_payroll_map = (
        payroll_df.groupby("pod")["total_payroll_inr"].sum().to_dict()
        if not payroll_df.empty else {}
    )
    brand_primary_pod = {}
    bp_df = query_df("""
        SELECT b.name AS brand, p.name AS pod
        FROM assignments a
        JOIN brands b ON a.brand_id = b.id
        JOIN employees e ON a.employee_id = e.id
        JOIN pods p ON e.pod_id = p.id
        GROUP BY b.id
    """)
    for _, r in bp_df.iterrows():
        brand_primary_pod[r["brand"]] = r["pod"]

    pod_scorecard = []
    for p in pods:
        pname = p["name"]
        p_emps = [e for e in emps if e["pod"] == pname]
        avg_risk = round(sum(e["leave_risk_pct"] for e in p_emps) / len(p_emps), 1) if p_emps else 0.0
        p_high = sum(1 for e in p_emps if e["risk_level"] == "High")
        p_gaps = sum(cnt for bname, cnt in brand_gaps.items() if brand_primary_pod.get(bname) == pname)
        p_cost = int(pod_payroll_map.get(pname, 0))
        score = 100 - min(p_gaps * 0.8, 35) - max(0, (avg_risk - 35) * 0.6)
        if score >= 88:
            grade = "A+"
        elif score >= 76:
            grade = "A"
        elif score >= 62:
            grade = "B"
        else:
            grade = "C"
        pod_scorecard.append({
            "name": pname,
            "lead": p["pod_lead_name"],
            "headcount": len(p_emps),
            "avg_risk_pct": avg_risk,
            "high_risk_count": p_high,
            "hard_gaps": p_gaps,
            "payroll_inr": p_cost,
            "grade": grade,
            "score": round(max(0, min(100, score)), 0),
        })

    # Live Smart Alerts for top Header Bell
    alerts = []
    if kpis["hard_gaps"] > 0:
        top_brand = max(brand_gaps.items(), key=lambda x: x[1]) if brand_gaps else None
        if top_brand:
            alerts.append({
                "type": "gap",
                "title": f"{kpis['hard_gaps']} Hard Coverage Gaps open",
                "desc": f"Highest risk: {top_brand[0]} ({top_brand[1]} open slots in {month}).",
                "action": "auto_resolve",
            })
    high_risk_emps = sorted(
        [e for e in emps if e["risk_level"] == "High"],
        key=lambda x: x["leave_risk_pct"],
        reverse=True,
    )
    for hr_e in high_risk_emps[:4]:
        alerts.append({
            "type": "burnout",
            "title": f"Burnout Alert: {hr_e['name']}",
            "desc": f"{hr_e['leave_risk_pct']}% sudden leave risk ({hr_e['pod']}). Consider lighter shift.",
            "action": "ml_tab",
        })

    roi = {
        "penalty_per_gap_inr": SLA_PENALTY_PER_GAP,
        "penalty_exposure_inr": int(kpis["hard_gaps"]) * SLA_PENALTY_PER_GAP,
    }

    return jsonify({
        "month": month,
        "kpis": kpis,
        "pods": [p["name"] for p in pods],
        "pod_objects": pods,
        "pod_scorecard": pod_scorecard,
        "alerts": alerts,
        "roi": roi,
        "processes": processes,
        "dates": dates,
        "matrix": matrix,
        "employees": emps,
        "brands": brands_list,
        "conflicts": conflicts_df.fillna("").to_dict("records"),
        "payroll": payroll_df.to_dict("records") if not payroll_df.empty else [],
    })


@app.route("/api/auto_resolve", methods=["POST"])
def api_auto_resolve():
    """1-Click Auto-Resolve: Assign best available Float / Same-Pod backup for every HARD_GAP."""
    body = request.get_json(force=True)
    month = body.get("month", "2026-12")
    ensure_month_ready(month)
    before_kpis = get_roster_kpis(month)
    _, before_payroll = compute_hr_payroll(month)

    conn = get_connection()
    cur = conn.cursor()

    gaps = cur.execute(
        """
        SELECT cl.date, cl.brand_id, cl.process_id, b.name AS brand_name
        FROM conflict_logs cl
        JOIN brands b ON cl.brand_id = b.id
        WHERE cl.month_year = ? AND cl.severity = 'HARD_GAP'
        ORDER BY cl.date
        """,
        (month,),
    ).fetchall()

    resolved_count = 0
    for g in gaps:
        date_str = g["date"]
        brand_id = g["brand_id"]
        proc_id = g["process_id"]
        day_name = datetime.strptime(date_str, "%Y-%m-%d").strftime("%A")

        rule_pod = cur.execute(
            """
            SELECT DISTINCT e.pod_id
            FROM assignments a
            JOIN employees e ON a.employee_id = e.id
            WHERE a.brand_id = ?
            LIMIT 1
            """,
            (brand_id,),
        ).fetchone()
        target_pod = rule_pod["pod_id"] if rule_pod else None

        existing_ids = {
            r["employee_id"]
            for r in cur.execute(
                """
                SELECT employee_id FROM roster_entries
                WHERE month_year = ? AND date = ? AND brand_id = ? AND process_id = ?
                """,
                (month, date_str, brand_id, proc_id),
            ).fetchall()
        }
        on_leave = {
            r["employee_id"]
            for r in cur.execute(
                "SELECT employee_id FROM employee_leaves WHERE leave_date = ? AND status = 'APPROVED'",
                (date_str,),
            ).fetchall()
        }

        candidates = cur.execute(
            "SELECT id, role, pod_id, weekly_off_day FROM employees WHERE is_active = 1"
        ).fetchall()

        best_emp_id = None
        best_score = -1
        for emp in candidates:
            eid = emp["id"]
            if eid in existing_ids or eid in on_leave:
                continue
            if emp["weekly_off_day"] == day_name:
                continue

            load = cur.execute(
                "SELECT COUNT(*) FROM roster_entries WHERE date = ? AND employee_id = ? AND status = 'WORKING'",
                (date_str, eid),
            ).fetchone()[0]
            if load >= 3:
                continue

            score = 0
            if target_pod is not None and emp["pod_id"] == target_pod:
                score += 4
            if "Float" in emp["role"]:
                score += 3
            if load == 0:
                score += 3
            elif load == 1:
                score += 2
            else:
                score += 1

            if score > best_score:
                best_score = score
                best_emp_id = eid

        if best_emp_id is not None:
            cur.execute(
                """
                INSERT INTO roster_entries
                (month_year, date, employee_id, brand_id, process_id, status, is_manual_override)
                VALUES (?, ?, ?, ?, ?, 'WORKING', 1)
                """,
                (month, date_str, best_emp_id, brand_id, proc_id),
            )
            resolved_count += 1

    conn.commit()
    conn.close()

    validate_roster(month)
    after_kpis = get_roster_kpis(month)
    _, after_payroll = compute_hr_payroll(month)
    gaps_fixed = max(0, int(before_kpis["hard_gaps"]) - int(after_kpis["hard_gaps"]))
    extra_cost = int(after_payroll) - int(before_payroll)
    penalty_avoided = gaps_fixed * SLA_PENALTY_PER_GAP
    net_saving = penalty_avoided - extra_cost

    log_audit(
        "AUTO_RESOLVE",
        f"Roster ({month})",
        f"Resolved {gaps_fixed} gaps ({before_kpis['coverage_health']}% -> {after_kpis['coverage_health']}%). Extra OT: ₹{extra_cost:,}, SLA Penalty Avoided: ₹{penalty_avoided:,}."
    )

    return jsonify({
        "status": "ok",
        "resolved_count": resolved_count,
        "before_kpis": before_kpis,
        "after_kpis": after_kpis,
        "roi": {
            "gaps_fixed": gaps_fixed,
            "extra_payroll_inr": extra_cost,
            "penalty_avoided_inr": penalty_avoided,
            "net_saving_inr": net_saving,
        },
    })


@app.route("/api/whatsapp_summary")
def api_whatsapp_summary():
    """Generate a clean, copy-ready WhatsApp shift summary for Operations / Pod Leads."""
    month = request.args.get("month", "2026-12")
    pod_filter = request.args.get("pod", "All")
    ensure_month_ready(month)

    kpis = get_roster_kpis(month)
    sql = """
        SELECT e.name, p.name AS pod, e.weekly_off_day,
               SUM(CASE WHEN re.status = 'WORKING' THEN 1 ELSE 0 END) AS work_days,
               SUM(CASE WHEN re.status IN ('PLANNED_LEAVE', 'COMP_OFF') THEN 1 ELSE 0 END) AS leave_days
        FROM roster_entries re
        JOIN employees e ON re.employee_id = e.id
        JOIN pods p ON e.pod_id = p.id
        WHERE re.month_year = ?
    """
    params = [month]
    if pod_filter != "All":
        sql += " AND p.name = ?"
        params.append(pod_filter)
    sql += " GROUP BY e.id ORDER BY p.name, e.name"

    df = query_df(sql, tuple(params))
    lines = [
        f"*RosterIQ Schedule Summary — {month} ({pod_filter})*",
        f"Coverage Health: *{kpis['coverage_health']}%* | Open Gaps: *{kpis['hard_gaps']}*",
        "--------------------------------",
    ]
    for _, r in df.iterrows():
        lines.append(
            f"• *{r['name']}* ({r['pod']}): {int(r['work_days'])} Work | Off: {r['weekly_off_day']} | Leaves: {int(r['leave_days'])}"
        )
    lines.append("--------------------------------")
    lines.append("Generated via RosterIQ AI Ops")
    return jsonify({"text": "\n".join(lines)})


@app.route("/api/add_employee", methods=["POST"])
def api_add_employee():
    """Custom Data Entry: Add a new employee directly into SQLite."""
    body = request.get_json(force=True)
    name = body["name"].strip()
    role = body.get("role", "CX Specialist").strip()
    pod_id = int(body["pod_id"])
    weekly_off = body.get("weekly_off_day", "Sunday")
    preferred_off = body.get("preferred_off_day", weekly_off)
    month = body.get("month", "2026-12")

    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO employees (name, role, pod_id, weekly_off_day, preferred_off_day, is_active)
        VALUES (?, ?, ?, ?, ?, 1)
        """,
        (name, role, pod_id, weekly_off, preferred_off),
    )
    new_emp_id = cur.lastrowid
    conn.commit()
    conn.close()

    generate_roster(month)
    return jsonify({"status": "ok", "employee_id": new_emp_id, "name": name})


@app.route("/api/add_brand_rule", methods=["POST"])
def api_add_brand_rule():
    """Custom Data Entry: Create a brand + process operating rule and optional assignment."""
    body = request.get_json(force=True)
    brand_name = body["brand_name"].strip()
    category = body.get("category", "D2C").strip()
    process_id = int(body["process_id"])
    op_cal = body.get("operating_calendar", "365_days")
    min_staff = int(body.get("min_daily_staff", 1))
    assign_emp_id = body.get("employee_id")
    month = body.get("month", "2026-12")

    conn = get_connection()
    cur = conn.cursor()
    cur.execute("INSERT OR IGNORE INTO brands (name, category) VALUES (?, ?)", (brand_name, category))
    brand_id = cur.execute("SELECT id FROM brands WHERE name = ?", (brand_name,)).fetchone()["id"]

    cur.execute(
        """
        INSERT INTO brand_process_rules (brand_id, process_id, operating_calendar, min_daily_staff)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(brand_id, process_id) DO UPDATE SET
          operating_calendar = excluded.operating_calendar,
          min_daily_staff = excluded.min_daily_staff
        """,
        (brand_id, process_id, op_cal, min_staff),
    )
    conn.commit()
    conn.close()

    if assign_emp_id:
        add_assignment(int(assign_emp_id), brand_id, process_id)

    generate_roster(month)
    return jsonify({"status": "ok", "brand_id": brand_id, "brand_name": brand_name})


@app.route("/api/assign_employee", methods=["POST"])
def api_assign_employee():
    """Assign an existing employee to a brand + process."""
    body = request.get_json(force=True)
    emp_id = int(body["employee_id"])
    brand_id = int(body["brand_id"])
    process_id = int(body["process_id"])
    month = body.get("month", "2026-12")

    add_assignment(emp_id, brand_id, process_id)
    generate_roster(month)
    return jsonify({"status": "ok"})


@app.route("/api/download_csv_template")
def api_download_csv_template():
    """Download sample CSV template for Bulk Employee Onboarding."""
    sample = pd.DataFrame([
        {
            "name": "Rohan Deshmukh",
            "role": "CX Specialist",
            "pod": "Pod Alpha",
            "weekly_off_day": "Sunday",
            "preferred_off_day": "Sunday",
        },
        {
            "name": "Sneha Patil",
            "role": "Float Specialist",
            "pod": "Pod Beta",
            "weekly_off_day": "Wednesday",
            "preferred_off_day": "Sunday",
        },
    ])
    buf = io.BytesIO()
    sample.to_csv(buf, index=False)
    buf.seek(0)
    return send_file(
        buf,
        as_attachment=True,
        download_name="RosterIQ_Employee_Template.csv",
        mimetype="text/csv",
    )


@app.route("/api/upload_employees_csv", methods=["POST"])
def api_upload_employees_csv():
    """Bulk-import employees from a user-uploaded CSV file."""
    if "file" not in request.files:
        return jsonify({"error": "No CSV file uploaded"}), 400

    file = request.files["file"]
    month = request.form.get("month", "2026-12")
    df = pd.read_csv(file)

    required_cols = {"name", "role", "pod", "weekly_off_day", "preferred_off_day"}
    if not required_cols.issubset(set(df.columns)):
        return jsonify({"error": f"CSV must have columns: {sorted(required_cols)}"}), 400

    conn = get_connection()
    cur = conn.cursor()
    pod_map = {r["name"]: r["id"] for r in cur.execute("SELECT id, name FROM pods").fetchall()}
    default_pod_id = next(iter(pod_map.values()))

    added = 0
    for _, row in df.iterrows():
        pod_name = str(row["pod"]).strip()
        if pod_name not in pod_map:
            cur.execute("INSERT OR IGNORE INTO pods (name, pod_lead_name) VALUES (?, ?)", (pod_name, "Team Lead"))
            pod_id = cur.execute("SELECT id FROM pods WHERE name = ?", (pod_name,)).fetchone()["id"]
            pod_map[pod_name] = pod_id
        else:
            pod_id = pod_map[pod_name]

        cur.execute(
            """
            INSERT INTO employees (name, role, pod_id, weekly_off_day, preferred_off_day, is_active)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (
                str(row["name"]).strip(),
                str(row["role"]).strip(),
                pod_id or default_pod_id,
                str(row["weekly_off_day"]).strip(),
                str(row["preferred_off_day"]).strip(),
            ),
        )
        added += 1

    conn.commit()
    conn.close()
    generate_roster(month)
    return jsonify({"status": "ok", "added": added})


@app.route("/api/reset_demo", methods=["POST"])
def api_reset_demo():
    """Reset roster.db back to the clean 32-employee / 15-brand demo dataset."""
    body = request.get_json(force=True) if request.data else {}
    month = body.get("month", "2026-12")

    conn = get_connection()
    cur = conn.cursor()
    for tbl in [
        "conflict_logs", "roster_entries", "employee_leaves",
        "assignments", "brand_process_rules", "public_holidays",
        "brands", "processes", "employees", "pods"
    ]:
        cur.execute(f"DELETE FROM {tbl}")
    cur.execute("DELETE FROM sqlite_sequence")
    conn.commit()
    conn.close()

    seed_database()
    generate_roster(month)
    return jsonify({"status": "ok", "kpis": get_roster_kpis(month)})


@app.route("/api/regenerate", methods=["POST"])
def api_regenerate():
    body = request.get_json(force=True)
    month = body.get("month", "2026-12")
    generate_roster(month)
    return jsonify({"status": "ok", "kpis": get_roster_kpis(month)})


@app.route("/api/override", methods=["POST"])
def api_override():
    """Live edit of an employee's shift on a given date with instant re-validation."""
    body = request.get_json(force=True)
    month = body["month"]
    emp_id = int(body["employee_id"])
    date_str = body["date"]
    new_status = body["status"]

    conn = get_connection()
    conn.execute(
        """
        UPDATE roster_entries
        SET status = ?, is_manual_override = 1
        WHERE month_year = ? AND employee_id = ? AND date = ?
        """,
        (new_status, month, emp_id, date_str),
    )
    conn.commit()
    conn.close()

    validate_roster(month)
    emp_row = query_df("SELECT name FROM employees WHERE id = ?", (emp_id,))
    ename = emp_row["name"][0] if not emp_row.empty else f"Emp #{emp_id}"
    log_audit("SHIFT_OVERRIDE", f"{ename} ({date_str})", f"Manually set shift status to {new_status}")
    return jsonify({"status": "ok", "kpis": get_roster_kpis(month)})


@app.route("/api/simulate", methods=["POST"])
def api_simulate():
    """Simulate sudden employee unavailability and return impact + backup suggestions."""
    body = request.get_json(force=True)
    month = body.get("month", "2026-12")
    emp_id = int(body["employee_id"])
    date_str = body["date"]

    ensure_month_ready(month)
    impacts = simulate_unavailability(month, emp_id, date_str)
    return jsonify({"impacts": impacts})


@app.route("/api/add_leave", methods=["POST"])
def api_add_leave():
    body = request.get_json(force=True)
    emp_id = int(body["employee_id"])
    leave_date = body["date"]
    leave_type = body.get("leave_type", "PLANNED_LEAVE")
    month = leave_date[:7]

    add_leave(emp_id, leave_date, leave_type)
    generate_roster(month)
    emp_row = query_df("SELECT name FROM employees WHERE id = ?", (emp_id,))
    ename = emp_row["name"][0] if not emp_row.empty else f"Emp #{emp_id}"
    log_audit("LEAVE_LOGGED", f"{ename} ({leave_date})", f"Logged {leave_type} and rebuilt {month} roster")
    return jsonify({"status": "ok", "kpis": get_roster_kpis(month)})


@app.route("/api/ml_insights")
def api_ml_insights():
    """Return trained ML metrics, 30-day workload forecast, and burnout risk leaderboard."""
    metrics = {}
    if os.path.exists("models/ml_metrics.json"):
        with open("models/ml_metrics.json") as f:
            metrics = json.load(f)

    forecast = []
    if os.path.exists("ml_data/demand_forecast_next_month.csv"):
        forecast = pd.read_csv("ml_data/demand_forecast_next_month.csv").to_dict("records")

    risk_scores = []
    if os.path.exists("ml_data/employee_risk_scores.csv"):
        risk_scores = pd.read_csv("ml_data/employee_risk_scores.csv").to_dict("records")

    return jsonify({
        "metrics": metrics,
        "forecast": forecast,
        "risk_scores": risk_scores,
    })


@app.route("/api/export_excel")
def api_export_excel():
    """Generate and download a 3-sheet Excel workbook (Roster Grid + Conflicts + Payroll)."""
    month = request.args.get("month", "2026-12")
    ensure_month_ready(month)

    entries_df = query_df(
        """
        SELECT e.name AS Employee, p.name AS Pod, e.role AS Role,
               re.date, re.status
        FROM roster_entries re
        JOIN employees e ON re.employee_id = e.id
        JOIN pods p ON e.pod_id = p.id
        WHERE re.month_year = ?
        GROUP BY e.id, re.date
        """,
        (month,),
    )
    entries_df["Code"] = entries_df["status"].map(STATUS_SHORT).fillna("-")
    grid = entries_df.pivot(
        index=["Employee", "Pod", "Role"], columns="date", values="Code"
    ).reset_index()

    conflicts_df = query_df(
        """
        SELECT cl.date, cl.severity, b.name AS Brand, pr.name AS Process,
               cl.message, cl.suggested_backup
        FROM conflict_logs cl
        LEFT JOIN brands b ON cl.brand_id = b.id
        LEFT JOIN processes pr ON cl.process_id = pr.id
        WHERE cl.month_year = ?
        ORDER BY cl.date
        """,
        (month,),
    )
    payroll_df, _ = compute_hr_payroll(month)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        grid.to_excel(writer, sheet_name="Monthly_Roster_Grid", index=False)
        conflicts_df.to_excel(writer, sheet_name="Coverage_Conflicts", index=False)
        payroll_df.to_excel(writer, sheet_name="HR_Payroll_Summary", index=False)
    output.seek(0)

    return send_file(
        output,
        as_attachment=True,
        download_name=f"RosterIQ_{month}_Schedule_and_Payroll.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def parse_natural_date(text, default_month="2026-12"):
    """Parse YYYY-MM-DD or natural dates like '18 dec', '18th december', '5 jan'."""
    m_iso = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if m_iso:
        return m_iso.group(1)

    month_map = {
        "jan": "01", "january": "01", "feb": "02", "february": "02",
        "mar": "03", "march": "03", "apr": "04", "april": "04",
        "may": "05", "jun": "06", "june": "06", "jul": "07", "july": "07",
        "aug": "08", "august": "08", "sep": "09", "sept": "09", "september": "09",
        "oct": "10", "october": "10", "nov": "11", "november": "11",
        "dec": "12", "december": "12"
    }
    m_nat = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([a-zA-Z]+)\b", text.lower())
    if m_nat and m_nat.group(2) in month_map:
        day = int(m_nat.group(1))
        mm = month_map[m_nat.group(2)]
        yr = "2027" if mm in ("01", "02") else "2026"
        return f"{yr}-{mm}-{day:02d}"
    return None


def call_gemini_api(prompt_text):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None, "missing_key"

    for model_name in ["gemini-2.5-flash", "gemini-2.0-flash"]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
        payload = json.dumps({
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {"temperature": 0.3}
        }).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["candidates"][0]["content"]["parts"][0]["text"], model_name
        except Exception as e:
            last_err = str(e)
    return None, last_err


@app.route("/api/ai_chat", methods=["POST"])
def api_ai_chat():
    body = request.get_json(force=True)
    message = body.get("message", "").strip()
    month = body.get("month", "2026-12")
    ensure_month_ready(month)

    msg_lower = message.lower()
    kpis = get_roster_kpis(month)
    payroll_df, total_payroll = compute_hr_payroll(month)
    risk_map = load_risk_map()

    emps = query_df("""
        SELECT e.id, e.name, e.role, p.name AS pod, e.weekly_off_day
        FROM employees e JOIN pods p ON e.pod_id = p.id
        WHERE e.is_active = 1
    """).to_dict("records")

    conflicts_df = query_df(
        """
        SELECT cl.date, b.name AS brand, pr.name AS process, cl.suggested_backup
        FROM conflict_logs cl
        LEFT JOIN brands b ON cl.brand_id = b.id
        LEFT JOIN processes pr ON cl.process_id = pr.id
        WHERE cl.month_year = ? AND cl.severity = 'HARD_GAP'
        """,
        (month,),
    )

    def find_emp_in_text(text_low):
        for e in emps:
            if e["name"].lower() in text_low:
                return e
        for e in emps:
            first = e["name"].split()[0].lower()
            if re.search(rf"\b{re.escape(first)}\b", text_low):
                return e
        return None

    leave_words = ["leave", "leve", "leav", "chutti", "absent", "sick", "off"]
    matched_emp = find_emp_in_text(msg_lower)
    target_date = parse_natural_date(message, month)

    if matched_emp and any(w in msg_lower for w in leave_words):
        if not target_date:
            return jsonify({
                "reply": f"Sure! Which date should I mark **{matched_emp['name']}** on leave? (For example: `Give {matched_emp['name']} leave on 18 Dec`)",
                "refresh": False,
                "mode": "smart_clarify"
            })
        impacts = simulate_unavailability(month, matched_emp["id"], target_date)
        add_leave(matched_emp["id"], target_date, "planned_leave")
        generate_roster(target_date[:7])
        new_kpis = get_roster_kpis(target_date[:7])
        if impacts:
            impact_lines = "\n".join([f"- **{i['Brand']} ({i['Process']})**: {i['Impact']} → Backup: **{i['Backup Suggestion']}**" for i in impacts])
            reply = f"Logged leave for **{matched_emp['name']}** on **{target_date}** and updated the roster (Coverage: **{new_kpis['coverage_health']}%**).\n\n**Impact & Backups:**\n{impact_lines}"
        else:
            reply = f"Logged leave for **{matched_emp['name']}** on **{target_date}**. Zero brand gaps caused — Coverage stays at **{new_kpis['coverage_health']}%**."
        log_audit("AI_LEAVE", f"{matched_emp['name']} ({target_date})", f"Logged planned leave via RosterIQ AI Copilot (Coverage: {new_kpis['coverage_health']}%)", actor="RosterIQ AI Copilot")
        return jsonify({"reply": reply, "refresh": True, "mode": "action"})

    check_date = target_date
    if not check_date:
        today_str = datetime.now().strftime("%Y-%m-%d")
        check_date = today_str if today_str.startswith(month) else f"{month}-15"

    day_att_df = query_df(
        """
        SELECT e.name, p.name AS pod, re.status
        FROM roster_entries re
        JOIN employees e ON re.employee_id = e.id
        JOIN pods p ON e.pod_id = p.id
        WHERE re.date = ?
        GROUP BY e.id
        ORDER BY re.status, e.name
        """,
        (check_date,),
    )
    att_working = day_att_df[day_att_df["status"] == "WORKING"]["name"].tolist() if not day_att_df.empty else []
    att_leaves = day_att_df[day_att_df["status"].isin(["PLANNED_LEAVE", "COMP_OFF"])][["name", "pod", "status"]].to_dict("records") if not day_att_df.empty else []
    att_offs = day_att_df[day_att_df["status"].isin(["WEEKLY_OFF", "PUBLIC_HOLIDAY"])]["name"].tolist() if not day_att_df.empty else []

    if any(w in msg_lower for w in ["attendance", "present", "who is on leave", "on leave", "kaun leave", "kon leave", "today", "aaj"]):
        if not matched_emp or "who" in msg_lower or "kaun" in msg_lower or "kon" in msg_lower or "attendance" in msg_lower:
            leave_str = "\n".join([f"- **{r['name']}** ({r['pod']} · {r['status']})" for r in att_leaves]) if att_leaves else "- Nobody on planned/comp-off leave"
            off_preview = ", ".join(att_offs[:6]) + (f" (+{len(att_offs)-6} more)" if len(att_offs) > 6 else "")
            reply = (
                f"**Daily Attendance & Leave Report ({check_date}):**\n"
                f"- **Present / Working:** {len(att_working)} employees\n"
                f"- **Weekly Off / Holiday:** {len(att_offs)} employees ({off_preview or 'None'})\n\n"
                f"**Employees on Leave ({len(att_leaves)}):**\n{leave_str}"
            )
            return jsonify({"reply": reply, "refresh": False, "mode": "attendance"})

    if any(w in msg_lower for w in ["auto resolve", "auto-resolve", "fix all gaps", "resolve gaps", "fix gaps"]):
        res = app.test_client().post("/api/auto_resolve", json={"month": month}).get_json()
        return jsonify({
            "reply": f"⚡ Auto-resolved **{res['resolved_count']} coverage gaps**! Coverage Health jumped from **{res['before_kpis']['coverage_health']}%** → **{res['after_kpis']['coverage_health']}%**.",
            "refresh": True,
            "mode": "action"
        })

    top_risks = sorted(
        [{"name": e["name"], "pod": e["pod"], "pct": risk_map.get(e["name"], {}).get("leave_risk_pct", 20.0)} for e in emps],
        key=lambda x: x["pct"],
        reverse=True,
    )[:8]
    top_gap_brands = conflicts_df["brand"].value_counts().head(8).to_dict() if not conflicts_df.empty else {}
    pod_payroll = payroll_df.groupby("pod")["total_payroll_inr"].sum().to_dict() if not payroll_df.empty else {}

    context_summary = (
        f"Active Month: {month}\n"
        f"Coverage Health: {kpis['coverage_health']}% ({kpis['covered_slots']}/{kpis['required_slots']} slots)\n"
        f"Hard Gaps: {kpis['hard_gaps']} | Soft Overrides: {kpis['soft_overrides']}\n"
        f"Total Est. Payroll: Rs.{total_payroll:,} | Pod Payroll Breakdown: {pod_payroll}\n"
        f"Top Burnout Risk Employees: {top_risks}\n"
        f"Brands with Most Hard Gaps: {top_gap_brands}\n"
        f"Attendance on {check_date}: {len(att_working)} Working, {len(att_leaves)} On Leave ({[r['name'] for r in att_leaves]}), {len(att_offs)} Weekly Off/Holiday\n"
        f"Sample Backup Suggestions: {conflicts_df[['brand','process','date','suggested_backup']].head(6).to_dict('records') if not conflicts_df.empty else []}"
    )

    ai_prompt = (
        "You are RosterIQ AI, a sharp, practical Operations & Data Science Copilot for a multi-brand D2C CX team. "
        "Answer the user's question naturally, concisely, and accurately using ONLY the live database facts below. "
        "If the user has a typo, understand their intent smoothly. Use bullet points where helpful.\n\n"
        f"LIVE DATA:\n{context_summary}\n\nUSER MESSAGE: {message}"
    )

    gemini_reply, status = call_gemini_api(ai_prompt)
    if gemini_reply:
        return jsonify({"reply": gemini_reply, "refresh": False, "mode": f"gemini ({status})"})

    if matched_emp:
        r_info = risk_map.get(matched_emp["name"], {})
        pct = r_info.get("leave_risk_pct", 20.0)
        lvl = r_info.get("risk_level", "Low")
        return jsonify({
            "reply": f"**{matched_emp['name']}** ({matched_emp['pod']} · {matched_emp['role']})\n- Weekly Off: **{matched_emp['weekly_off_day']}**\n- ML Burnout Risk: **{pct}% ({lvl})**\n\nTo grant leave, type: `Give {matched_emp['name']} leave on 18 Dec`",
            "refresh": False,
            "mode": "builtin"
        })

    if any(w in msg_lower for w in ["burnout", "risk", "high"]):
        risk_str = "\n".join([f"- **{r['name']}** ({r['pod']}): {r['pct']}% risk" for r in top_risks[:5]])
        reply = f"**Top 5 Burnout / Sudden Leave Risks ({month}):**\n{risk_str}"
    elif any(w in msg_lower for w in ["gap", "conflict", "issue", "brand"]):
        if not top_gap_brands:
            reply = f"🎉 Zero hard gaps in **{month}**! Coverage Health is **100%**."
        else:
            gap_str = "\n".join([f"- **{b}**: {cnt} gaps" for b, cnt in list(top_gap_brands.items())[:5]])
            reply = f"**Top Brands with Coverage Gaps ({month}):**\n{gap_str}\n\nType **`auto resolve gaps`** or click **⚡ Auto-Resolve Gaps** to fix them!"
    elif any(w in msg_lower for w in ["payroll", "salary", "cost", "budget"]):
        pod_str = "\n".join([f"- **{p}**: ₹{int(v):,}" for p, v in pod_payroll.items()])
        reply = f"**Payroll Breakdown ({month}):** Total **₹{total_payroll:,}** (incl. 1.5x Sunday/Holiday OT)\n{pod_str}"
    else:
        reply = (
            f"**RosterIQ Live Snapshot ({month}):**\n"
            f"- **Coverage:** {kpis['coverage_health']}% ({kpis['hard_gaps']} gaps)\n"
            f"- **Highest Burnout:** {top_risks[0]['name']} ({top_risks[0]['pct']}%)\n"
            f"- **Est. Payroll:** ₹{total_payroll:,}\n\n"
            f"*(Tip: Set `GEMINI_API_KEY` in terminal for full conversational Gemini AI, or try `Give Ananya leave on 18 Dec` / `fix all gaps`.)*"
        )
    return jsonify({"reply": reply, "refresh": False, "mode": "builtin"})


@app.route("/api/shift_swap", methods=["POST"])
def api_shift_swap():
    """SLA-Safe Peer Shift Swap: swaps two employees' statuses on a date, rolls back if new HARD_GAPs appear."""
    body = request.get_json(force=True)
    month = body.get("month", "2026-12")
    date_str = body["date"]
    emp1_id = int(body["emp1_id"])
    emp2_id = int(body["emp2_id"])

    if emp1_id == emp2_id:
        return jsonify({"approved": False, "message": "Please select two different employees."}), 400

    ensure_month_ready(month)
    before_kpis = get_roster_kpis(month)

    conn = get_connection()
    cur = conn.cursor()
    r1 = cur.execute(
        "SELECT id, status FROM roster_entries WHERE month_year = ? AND employee_id = ? AND date = ?",
        (month, emp1_id, date_str),
    ).fetchall()
    r2 = cur.execute(
        "SELECT id, status FROM roster_entries WHERE month_year = ? AND employee_id = ? AND date = ?",
        (month, emp2_id, date_str),
    ).fetchall()
    n1 = cur.execute("SELECT name FROM employees WHERE id = ?", (emp1_id,)).fetchone()["name"]
    n2 = cur.execute("SELECT name FROM employees WHERE id = ?", (emp2_id,)).fetchone()["name"]

    if not r1 or not r2:
        conn.close()
        return jsonify({"approved": False, "message": f"Both employees need roster entries on {date_str}."}), 400

    s1 = r1[0]["status"]
    s2 = r2[0]["status"]
    if s1 == s2:
        conn.close()
        return jsonify({"approved": False, "message": f"Both {n1} and {n2} already have the same status ({s1}) on {date_str}."})

    cur.execute(
        "UPDATE roster_entries SET status = ?, is_manual_override = 1 WHERE month_year = ? AND employee_id = ? AND date = ?",
        (s2, month, emp1_id, date_str),
    )
    cur.execute(
        "UPDATE roster_entries SET status = ?, is_manual_override = 1 WHERE month_year = ? AND employee_id = ? AND date = ?",
        (s1, month, emp2_id, date_str),
    )
    conn.commit()
    conn.close()

    validate_roster(month)
    after_kpis = get_roster_kpis(month)

    if after_kpis["hard_gaps"] > before_kpis["hard_gaps"]:
        conn = get_connection()
        conn.execute(
            "UPDATE roster_entries SET status = ? WHERE month_year = ? AND employee_id = ? AND date = ?",
            (s1, month, emp1_id, date_str),
        )
        conn.execute(
            "UPDATE roster_entries SET status = ? WHERE month_year = ? AND employee_id = ? AND date = ?",
            (s2, month, emp2_id, date_str),
        )
        conn.commit()
        conn.close()
        validate_roster(month)
        diff = int(after_kpis["hard_gaps"]) - int(before_kpis["hard_gaps"])
        log_audit("SWAP_BLOCKED", f"{n1} ↔ {n2} ({date_str})", f"Blocked swap ({s1} ↔ {s2}) — would create {diff} new HARD_GAP(s).")
        return jsonify({
            "approved": False,
            "message": f"Swap Blocked for SLA Safety! Swapping {n1} ({s1}) ↔ {n2} ({s2}) on {date_str} would create {diff} new HARD_GAP(s).",
            "kpis": before_kpis,
        })

    log_audit("SWAP_APPROVED", f"{n1} ↔ {n2} ({date_str})", f"Approved safe swap: {n1} ({s1}→{s2}) & {n2} ({s2}→{s1}).")
    return jsonify({
        "approved": True,
        "message": f"Swap Approved! {n1} is now {s2} & {n2} is now {s1} on {date_str}. Zero new SLA gaps created.",
        "kpis": after_kpis,
    })


@app.route("/api/audit_logs")
def api_audit_logs():
    ensure_audit_table()
    df = query_df("SELECT id, timestamp, actor, action_type, target, details FROM audit_logs ORDER BY id DESC LIMIT 50")
    return jsonify({"logs": df.to_dict("records") if not df.empty else []})


if __name__ == "__main__":
    print("Starting RosterIQ SaaS Server on http://127.0.0.1:5000")
    app.run(debug=True, port=5000)