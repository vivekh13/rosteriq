import os
import random
import numpy as np
import pandas as pd
from database import query_df
from seed_data import seed_database

# Fix random seeds so the generated ML dataset is always consistent
random.seed(42)
np.random.seed(42)

OUTPUT_DIR = "ml_data"
os.makedirs(OUTPUT_DIR, exist_ok=True)


def get_indian_holidays_2026():
    """Standard 2026 Indian public holidays for realistic demand & attendance patterns."""
    return {
        "2026-01-01", "2026-01-26", "2026-03-04", "2026-04-03",
        "2026-05-01", "2026-08-15", "2026-09-14", "2026-10-02",
        "2026-10-20", "2026-11-08", "2026-12-25",
    }


def generate_daily_demand_2026():
    """
    Create 12 months (Jan-Dec 2026) of daily ticket volume for every brand & process
    stored in roster.db. Used to train our Workload Forecasting model (Regression).
    """
    rules_df = query_df("""
        SELECT bpr.brand_id, b.name AS brand_name, b.category,
               bpr.process_id, p.name AS process_name,
               bpr.operating_calendar, bpr.min_daily_staff
        FROM brand_process_rules bpr
        JOIN brands b ON bpr.brand_id = b.id
        JOIN processes p ON bpr.process_id = p.id
    """)

    # Count how many employees work on each brand (Single vs Multi)
    brand_emp_counts = query_df("""
        SELECT brand_id, COUNT(DISTINCT employee_id) AS emp_count
        FROM assignments
        GROUP BY brand_id
    """).set_index("brand_id")["emp_count"].to_dict()

    dates = pd.date_range("2026-01-01", "2026-12-31", freq="D")
    holidays_2026 = get_indian_holidays_2026()
    base_map = {"CS": 50, "ACC": 32, "NDR": 26, "Retention": 20}

    rows = []
    for _, rule in rules_df.iterrows():
        b_id = int(rule["brand_id"])
        proc = rule["process_name"]
        cal = rule["operating_calendar"]
        emp_count = brand_emp_counts.get(b_id, 1)

        # Multi-employee brands naturally have higher daily volume
        size_mult = 2.0 if emp_count >= 2 else 1.0
        base_vol = base_map.get(proc, 30) * size_mult * max(1, int(rule["min_daily_staff"]))

        for dt in dates:
            dt_str = dt.strftime("%Y-%m-%d")
            is_sunday = dt.dayofweek == 6
            is_holiday = dt_str in holidays_2026

            # Skip days when this brand-process does not operate
            if cal == "daily_except_holidays" and is_holiday:
                continue
            if cal == "sundays_and_holidays_off" and (is_sunday or is_holiday):
                continue

            # Realistic business seasonality
            dow_mult = 1.22 if dt.dayofweek == 0 else (0.85 if is_sunday else 1.0)
            payday_mult = 1.15 if dt.day <= 5 else 1.0

            # Indian festive sale spikes (Independence Sale, Diwali, Christmas/Year-End)
            festive_mult = 1.0
            if dt.month == 8 and 10 <= dt.day <= 16:
                festive_mult = 1.35
            elif (dt.month == 10 and dt.day >= 18) or (dt.month == 11 and dt.day <= 12):
                festive_mult = 1.55
            elif dt.month == 12 and dt.day >= 20:
                festive_mult = 1.30

            expected = base_vol * dow_mult * payday_mult * festive_mult
            tickets = max(5, int(np.random.normal(expected, expected * 0.11)))

            rows.append({
                "date": dt_str,
                "brand_id": b_id,
                "brand_name": rule["brand_name"],
                "process_name": proc,
                "staffing_type": "Multi" if emp_count >= 2 else "Single",
                "min_daily_staff": int(rule["min_daily_staff"]),
                "day_of_week": dt.dayofweek,
                "month": dt.month,
                "day": dt.day,
                "is_weekend": int(dt.dayofweek >= 5),
                "is_holiday": int(is_holiday),
                "is_festive_window": int(festive_mult > 1.0),
                "ticket_volume": tickets,
            })

    df = pd.DataFrame(rows)
    df.to_csv(f"{OUTPUT_DIR}/daily_demand_2026.csv", index=False)
    return df


def generate_attendance_history_2026():
    """
    Create 12 months (Jan-Dec 2026) of daily attendance & burnout logs for all
    employees in roster.db. Used to train our Unplanned Leave Risk model (Classification).
    """
    emps = query_df("""
        SELECT e.id AS employee_id, e.name, e.role, e.pod_id,
               e.weekly_off_day, e.preferred_off_day
        FROM employees e
        WHERE e.is_active = 1
    """)

    emp_brands = query_df("""
        SELECT employee_id, COUNT(DISTINCT brand_id) AS brands_count
        FROM assignments
        GROUP BY employee_id
    """).set_index("employee_id")["brands_count"].to_dict()

    dates = pd.date_range("2026-01-01", "2026-12-31", freq="D")
    holidays_2026 = get_indian_holidays_2026()
    day_names = {
        0: "Monday", 1: "Tuesday", 2: "Wednesday",
        3: "Thursday", 4: "Friday", 5: "Saturday", 6: "Sunday"
    }

    rows = []
    for _, emp in emps.iterrows():
        emp_id = int(emp["employee_id"])
        off_day = emp["weekly_off_day"]
        brands_count = int(emp_brands.get(emp_id, 1))
        comp_off_bal = random.randint(0, 2)
        tenure_months = random.randint(14, 36) if "Lead" in emp["role"] else random.randint(3, 24)

        consecutive_days = 0
        recent_sunday_dates = []

        for dt in dates:
            dt_str = dt.strftime("%Y-%m-%d")
            day_name = day_names[dt.dayofweek]
            is_sunday = dt.dayofweek == 6
            is_holiday = dt_str in holidays_2026

            # Keep Sunday shifts from the last 30 days only
            recent_sunday_dates = [d for d in recent_sunday_dates if (dt - d).days <= 30]
            sundays_last_30d = len(recent_sunday_dates)

            if day_name == off_day and random.random() < 0.78:
                status = "WEEKLY_OFF"
                is_unplanned = 0
                consecutive_days = 0
            elif is_holiday and random.random() < 0.55:
                status = "PUBLIC_HOLIDAY"
                is_unplanned = 0
                consecutive_days = 0
            elif random.random() < 0.025:
                status = "PLANNED_LEAVE"
                is_unplanned = 0
                consecutive_days = 0
            else:
                # Burnout-driven probability of sudden unplanned leave
                leave_prob = 0.015
                if consecutive_days >= 6:
                    leave_prob += 0.06
                if consecutive_days >= 9:
                    leave_prob += 0.11
                if sundays_last_30d >= 3:
                    leave_prob += 0.05
                if brands_count >= 2:
                    leave_prob += 0.02
                if comp_off_bal >= 3:
                    leave_prob += 0.02

                if random.random() < leave_prob:
                    status = "UNPLANNED_LEAVE"
                    is_unplanned = 1
                    consecutive_days = 0
                else:
                    status = "WORKING"
                    is_unplanned = 0
                    consecutive_days += 1
                    if is_sunday:
                        recent_sunday_dates.append(dt)
                    if is_holiday:
                        comp_off_bal = min(comp_off_bal + 1, 6)

            rows.append({
                "date": dt_str,
                "employee_id": emp_id,
                "employee_name": emp["name"],
                "role": emp["role"],
                "pod_id": int(emp["pod_id"]),
                "status": status,
                "consecutive_work_days": consecutive_days,
                "sunday_shifts_last_30d": sundays_last_30d,
                "brands_handled_count": brands_count,
                "comp_off_balance": comp_off_bal,
                "tenure_months": tenure_months,
                "is_unplanned_leave": is_unplanned,
            })

    df = pd.DataFrame(rows)
    df.to_csv(f"{OUTPUT_DIR}/attendance_history_2026.csv", index=False)
    return df


if __name__ == "__main__":
    seed_database()
    print("Syncing ML datasets with your existing roster.db...")
    demand_df = generate_daily_demand_2026()
    att_df = generate_attendance_history_2026()
    unplanned_pct = att_df["is_unplanned_leave"].mean() * 100

    print("\nSuccess! Generated ML datasets inside './ml_data/':")
    print(f"1. daily_demand_2026.csv      -> {len(demand_df):,} rows (across {demand_df['brand_id'].nunique()} brands)")
    print(f"2. attendance_history_2026.csv -> {len(att_df):,} rows (across {att_df['employee_id'].nunique()} employees, {unplanned_pct:.2f}% unplanned leave rate)")