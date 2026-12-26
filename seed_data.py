from database import get_connection, create_tables, query_df


def seed_database():
    create_tables()
    conn = get_connection()
    cur = conn.cursor()

    existing_pods = cur.execute("SELECT COUNT(*) FROM pods").fetchone()[0]
    if existing_pods > 0:
        conn.close()
        return

    pods = [
        ("Pod Alpha", "Rohan Mehta"),
        ("Pod Beta", "Sneha Kulkarni"),
        ("Pod Gamma", "Vikram Nair"),
        ("Pod Delta", "Pooja Sharma"),
    ]
    cur.executemany("INSERT INTO pods (name, pod_lead_name) VALUES (?, ?)", pods)

    pod_rows = cur.execute("SELECT id, name FROM pods").fetchall()
    pod_map = {row["name"]: row["id"] for row in pod_rows}

    employees = [
        ("Ananya Rao", "CX Specialist", pod_map["Pod Alpha"], "Sunday", "Sunday"),
        ("Karan Verma", "CX Specialist", pod_map["Pod Alpha"], "Monday", "Sunday"),
        ("Neha Joshi", "CX Specialist", pod_map["Pod Alpha"], "Tuesday", "Tuesday"),
        ("Siddharth Iyer", "CX Specialist", pod_map["Pod Alpha"], "Wednesday", "Sunday"),
        ("Meera Deshmukh", "CX Specialist", pod_map["Pod Alpha"], "Thursday", "Saturday"),
        ("Arjun Malhotra", "CX Specialist", pod_map["Pod Alpha"], "Friday", "Friday"),
        ("Tanya Sengupta", "Float Specialist", pod_map["Pod Alpha"], "Saturday", "Sunday"),
        ("Kabir Kapoor", "Senior CX", pod_map["Pod Alpha"], "Sunday", "Sunday"),

        ("Kavya Reddy", "CX Specialist", pod_map["Pod Beta"], "Sunday", "Sunday"),
        ("Rahul Bansal", "CX Specialist", pod_map["Pod Beta"], "Tuesday", "Tuesday"),
        ("Ishita Das", "CX Specialist", pod_map["Pod Beta"], "Wednesday", "Sunday"),
        ("Devansh Tiwari", "CX Specialist", pod_map["Pod Beta"], "Thursday", "Thursday"),
        ("Priya Menon", "CX Specialist", pod_map["Pod Beta"], "Friday", "Sunday"),
        ("Nikhil Saxena", "CX Specialist", pod_map["Pod Beta"], "Saturday", "Saturday"),
        ("Riya Chatterjee", "Float Specialist", pod_map["Pod Beta"], "Monday", "Sunday"),
        ("Amitabh Bose", "Senior CX", pod_map["Pod Beta"], "Sunday", "Sunday"),

        ("Sanya Mirza", "CX Specialist", pod_map["Pod Gamma"], "Sunday", "Sunday"),
        ("Harsh Vardhan", "CX Specialist", pod_map["Pod Gamma"], "Monday", "Monday"),
        ("Aditi Kulkarni", "CX Specialist", pod_map["Pod Gamma"], "Wednesday", "Sunday"),
        ("Manish Pandey", "CX Specialist", pod_map["Pod Gamma"], "Thursday", "Thursday"),
        ("Shruti Hegde", "CX Specialist", pod_map["Pod Gamma"], "Friday", "Sunday"),
        ("Varun Dhawan", "CX Specialist", pod_map["Pod Gamma"], "Saturday", "Sunday"),
        ("Nandini Roy", "Float Specialist", pod_map["Pod Gamma"], "Tuesday", "Sunday"),
        ("Kunal Singhania", "Senior CX", pod_map["Pod Gamma"], "Sunday", "Sunday"),

        ("Zoya Khan", "CX Specialist", pod_map["Pod Delta"], "Sunday", "Sunday"),
        ("Pranav Gokhale", "CX Specialist", pod_map["Pod Delta"], "Monday", "Sunday"),
        ("Swati Mishra", "CX Specialist", pod_map["Pod Delta"], "Tuesday", "Tuesday"),
        ("Gaurav Jain", "CX Specialist", pod_map["Pod Delta"], "Wednesday", "Wednesday"),
        ("simran Kaur", "CX Specialist", pod_map["Pod Delta"], "Thursday", "Sunday"),
        ("Aakash Patel", "CX Specialist", pod_map["Pod Delta"], "Friday", "Friday"),
        ("Divya Nair", "Float Specialist", pod_map["Pod Delta"], "Saturday", "Sunday"),
        ("Rohit Shetty", "Senior CX", pod_map["Pod Delta"], "Sunday", "Sunday"),
    ]
    cur.executemany(
        """
        INSERT INTO employees (name, role, pod_id, weekly_off_day, preferred_off_day)
        VALUES (?, ?, ?, ?, ?)
        """,
        employees,
    )

    emp_rows = cur.execute("SELECT id, name FROM employees").fetchall()
    emp_map = {row["name"]: row["id"] for row in emp_rows}

    processes = ["CS", "ACC", "Retention", "NDR"]
    for proc in processes:
        cur.execute("INSERT INTO processes (name) VALUES (?)", (proc,))

    proc_rows = cur.execute("SELECT id, name FROM processes").fetchall()
    proc_map = {row["name"]: row["id"] for row in proc_rows}

    brands = [
        ("VedaSkin", "Skincare"),
        ("UrbanBrew", "Beverages"),
        ("FitBite", "Nutrition"),
        ("GlowRoots", "Haircare"),
        ("PureSip", "Wellness"),
        ("CraftNest", "Home Decor"),
        ("BoldStep", "Footwear"),
        ("EcoWash", "Home Care"),
        ("ZenTea", "Beverages"),
        ("LoomCraft", "Apparel"),
        ("SnackBox", "Food"),
        ("PetJoy", "Pet Care"),
        ("NovaWear", "Apparel"),
        ("AuraGlow", "Beauty"),
        ("PeakFuel", "Supplements"),
    ]
    cur.executemany("INSERT INTO brands (name, category) VALUES (?, ?)", brands)

    brand_rows = cur.execute("SELECT id, name FROM brands").fetchall()
    brand_map = {row["name"]: row["id"] for row in brand_rows}

    single_owner_brands = [
        ("VedaSkin", "Ananya Rao", "365_days", "sundays_and_holidays_off"),
        ("UrbanBrew", "Karan Verma", "daily_except_holidays", "sundays_and_holidays_off"),
        ("FitBite", "Neha Joshi", "sundays_and_holidays_off", "sundays_and_holidays_off"),
        ("GlowRoots", "Siddharth Iyer", "365_days", "daily_except_holidays"),
        ("PureSip", "Meera Deshmukh", "daily_except_holidays", "sundays_and_holidays_off"),
        ("CraftNest", "Arjun Malhotra", "sundays_and_holidays_off", "sundays_and_holidays_off"),
        ("BoldStep", "Rahul Bansal", "365_days", "sundays_and_holidays_off"),
        ("EcoWash", "Ishita Das", "daily_except_holidays", "sundays_and_holidays_off"),
        ("ZenTea", "Sanya Mirza", "365_days", "daily_except_holidays"),
        ("LoomCraft", "Harsh Vardhan", "sundays_and_holidays_off", "sundays_and_holidays_off"),
        ("SnackBox", "Zoya Khan", "daily_except_holidays", "sundays_and_holidays_off"),
        ("PetJoy", "Pranav Gokhale", "sundays_and_holidays_off", "sundays_and_holidays_off"),
    ]

    for b_name, e_name, cs_cal, ndr_cal in single_owner_brands:
        b_id = brand_map[b_name]
        e_id = emp_map[e_name]

        cur.execute(
            "INSERT INTO brand_process_rules (brand_id, process_id, operating_calendar, min_daily_staff) VALUES (?, ?, ?, 1)",
            (b_id, proc_map["CS"], cs_cal),
        )
        cur.execute(
            "INSERT INTO brand_process_rules (brand_id, process_id, operating_calendar, min_daily_staff) VALUES (?, ?, ?, 1)",
            (b_id, proc_map["NDR"], ndr_cal),
        )
        cur.execute(
            "INSERT INTO assignments (employee_id, brand_id, process_id) VALUES (?, ?, ?)",
            (e_id, b_id, proc_map["CS"]),
        )
        cur.execute(
            "INSERT INTO assignments (employee_id, brand_id, process_id) VALUES (?, ?, ?)",
            (e_id, b_id, proc_map["NDR"]),
        )

    multi_rules = [
        (brand_map["NovaWear"], proc_map["CS"], "365_days", 2),
        (brand_map["NovaWear"], proc_map["ACC"], "daily_except_holidays", 1),
        (brand_map["NovaWear"], proc_map["NDR"], "sundays_and_holidays_off", 1),

        (brand_map["AuraGlow"], proc_map["CS"], "365_days", 1),
        (brand_map["AuraGlow"], proc_map["Retention"], "daily_except_holidays", 1),

        (brand_map["PeakFuel"], proc_map["CS"], "daily_except_holidays", 1),
        (brand_map["PeakFuel"], proc_map["ACC"], "daily_except_holidays", 1),
        (brand_map["PeakFuel"], proc_map["NDR"], "sundays_and_holidays_off", 1),
    ]
    cur.executemany(
        "INSERT INTO brand_process_rules (brand_id, process_id, operating_calendar, min_daily_staff) VALUES (?, ?, ?, ?)",
        multi_rules,
    )

    multi_assignments = [
        (emp_map["Kavya Reddy"], brand_map["NovaWear"], proc_map["CS"]),
        (emp_map["Devansh Tiwari"], brand_map["NovaWear"], proc_map["CS"]),
        (emp_map["Priya Menon"], brand_map["NovaWear"], proc_map["CS"]),
        (emp_map["Kavya Reddy"], brand_map["NovaWear"], proc_map["ACC"]),
        (emp_map["Nikhil Saxena"], brand_map["NovaWear"], proc_map["NDR"]),

        (emp_map["Aditi Kulkarni"], brand_map["AuraGlow"], proc_map["CS"]),
        (emp_map["Manish Pandey"], brand_map["AuraGlow"], proc_map["CS"]),
        (emp_map["Shruti Hegde"], brand_map["AuraGlow"], proc_map["Retention"]),

        (emp_map["Swati Mishra"], brand_map["PeakFuel"], proc_map["CS"]),
        (emp_map["Gaurav Jain"], brand_map["PeakFuel"], proc_map["ACC"]),
        (emp_map["Aakash Patel"], brand_map["PeakFuel"], proc_map["NDR"]),

        (emp_map["Tanya Sengupta"], brand_map["VedaSkin"], proc_map["ACC"]),
        (emp_map["Riya Chatterjee"], brand_map["BoldStep"], proc_map["Retention"]),
    ]
    cur.executemany(
        "INSERT INTO assignments (employee_id, brand_id, process_id) VALUES (?, ?, ?)",
        multi_assignments,
    )

    holidays = [
        ("2026-12-14", "Founder's Day"),
        ("2026-12-25", "Christmas Day"),
    ]
    cur.executemany("INSERT INTO public_holidays (date, name) VALUES (?, ?)", holidays)

    leaves = [
        (emp_map["Ananya Rao"], "2026-12-10", "planned_leave"),
        (emp_map["Ananya Rao"], "2026-12-11", "planned_leave"),
        (emp_map["Karan Verma"], "2026-12-16", "comp_off"),
        (emp_map["Kavya Reddy"], "2026-12-18", "planned_leave"),
        (emp_map["Siddharth Iyer"], "2026-12-22", "planned_leave"),
        (emp_map["Aditi Kulkarni"], "2026-12-19", "comp_off"),
        (emp_map["Swati Mishra"], "2026-12-28", "planned_leave"),
    ]
    cur.executemany(
        "INSERT INTO employee_leaves (employee_id, leave_date, leave_type, status) VALUES (?, ?, ?, 'APPROVED')",
        leaves,
    )

    conn.commit()
    conn.close()


if __name__ == "__main__":
    seed_database()
    print("Pods:", query_df("SELECT COUNT(*) AS c FROM pods")["c"][0])
    print("Employees:", query_df("SELECT COUNT(*) AS c FROM employees")["c"][0])
    print("Brands:", query_df("SELECT COUNT(*) AS c FROM brands")["c"][0])
    print("Assignments:", query_df("SELECT COUNT(*) AS c FROM assignments")["c"][0])
    print("Leaves:", query_df("SELECT COUNT(*) AS c FROM employee_leaves")["c"][0])