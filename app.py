import streamlit as st
import pandas as pd
from database import (
    get_connection,
    query_df,
    add_assignment,
    remove_assignment,
    add_leave,
    update_brand_rule,
)
from seed_data import seed_database
from scheduler import (
    generate_roster,
    validate_roster,
    get_roster_kpis,
    simulate_unavailability,
)

st.set_page_config(page_title="Smart Roster Management System", layout="wide")

STATUS_SHORT = {
    "WORKING": "W",
    "WEEKLY_OFF": "OFF",
    "PUBLIC_HOLIDAY": "HOL",
    "PLANNED_LEAVE": "LV",
    "COMP_OFF": "CO",
    "UNASSIGNED": "-",
}


def ensure_ready(month_year):
    seed_database()
    count = query_df(
        "SELECT COUNT(*) AS c FROM roster_entries WHERE month_year = ?",
        (month_year,),
    )["c"][0]
    if count == 0:
        generate_roster(month_year)


def build_employee_matrix(month_year, pod_filter=None):
    sql = """
    SELECT e.name AS Employee, p.name AS Pod, p.pod_lead_name AS Pod_Lead,
           re.date, re.status
    FROM roster_entries re
    JOIN employees e ON re.employee_id = e.id
    JOIN pods p ON e.pod_id = p.id
    WHERE re.month_year = ?
    """
    params = [month_year]
    if pod_filter and pod_filter != "All Pods":
        sql += " AND p.name = ?"
        params.append(pod_filter)

    df = query_df(sql, tuple(params))
    if df.empty:
        return pd.DataFrame()

    df["Day"] = df["date"].str.slice(8, 10)
    df["Code"] = df["status"].map(STATUS_SHORT).fillna("-")

    priority = {"W": 5, "LV": 4, "CO": 3, "HOL": 2, "OFF": 1, "-": 0}
    df["prio"] = df["Code"].map(priority).fillna(0)
    df = df.sort_values("prio", ascending=False).drop_duplicates(["Employee", "Pod", "Pod_Lead", "Day"])

    matrix = df.pivot(index=["Employee", "Pod", "Pod_Lead"], columns="Day", values="Code").fillna("-")
    matrix = matrix.reset_index()
    return matrix


st.title("Smart Roster Management System")
st.caption("D2C Operations Scheduling & Conflict Engine — SQLite + Deterministic Rules + Live Validation")

top_col1, top_col2 = st.columns([2, 1])
with top_col1:
    month_year = st.selectbox("Roster Month", ["2026-12", "2027-01", "2026-11"], index=0)
with top_col2:
    st.write("")
    if st.button("Generate / Regenerate Roster", type="primary", use_container_width=True):
        generate_roster(month_year)
        st.success(f"Roster regenerated for {month_year}.")

ensure_ready(month_year)
kpis = get_roster_kpis(month_year)

m1, m2, m3, m4 = st.columns(4)
m1.metric("Total Scheduled Shifts", f"{kpis['total_shifts']:,}")
m2.metric("Coverage Health %", f"{kpis['coverage_health']}%", f"{kpis['covered_slots']}/{kpis['required_slots']} slots")
m3.metric("Hard Coverage Gaps", kpis["hard_gaps"], "Action needed" if kpis["hard_gaps"] > 0 else "All covered")
m4.metric("Soft Preference Overrides", kpis["soft_overrides"])

if kpis["hard_gaps"] > 0:
    st.error(f"Attention Required: {kpis['hard_gaps']} Hard Coverage Gap(s) detected. Check suggested backups below.")
else:
    st.success("All client coverage requirements are satisfied for this month.")

with st.expander(f"Conflict & Notice Panel ({kpis['hard_gaps']} Hard Gaps | {kpis['soft_overrides']} Soft Overrides)", expanded=False):
    c_tab1, c_tab2 = st.tabs([f"Hard Gaps ({kpis['hard_gaps']})", f"Soft Preference Notices ({kpis['soft_overrides']})"])
    with c_tab1:
        hard_df = query_df(
            """
            SELECT c.date AS Date, b.name AS Brand, p.name AS Process,
                   c.message AS Issue, c.suggested_backup AS Suggested_Backup
            FROM conflict_logs c
            LEFT JOIN brands b ON c.brand_id = b.id
            LEFT JOIN processes p ON c.process_id = p.id
            WHERE c.month_year = ? AND c.severity = 'HARD_GAP'
            ORDER BY c.date, b.name
            """,
            (month_year,),
        )
        st.dataframe(hard_df, use_container_width=True, hide_index=True)

    with c_tab2:
        soft_df = query_df(
            """
            SELECT c.date AS Date, b.name AS Brand, p.name AS Process, c.message AS Notice
            FROM conflict_logs c
            LEFT JOIN brands b ON c.brand_id = b.id
            LEFT JOIN processes p ON c.process_id = p.id
            WHERE c.month_year = ? AND c.severity = 'SOFT_PREFERENCE'
            ORDER BY c.date
            """,
            (month_year,),
        )
        st.dataframe(soft_df, use_container_width=True, hide_index=True)

tab1, tab2, tab3, tab4, tab5, tab6, tab7 = st.tabs([
    "1. Company-Wide View",
    "2. Pod-Wise View",
    "3. Brand-Wise View",
    "4. Process-Wise View",
    "5. Employee-Wise View",
    "Live Edit & Simulator",
    "Team, Rules & Leaves",
])

with tab1:
    st.subheader("Company-Wide Monthly Roster Matrix")
    st.caption("Legend: W = Working | OFF = Weekly Off | HOL = Public Holiday | LV = Leave | CO = Comp-Off | - = Unassigned")
    comp_matrix = build_employee_matrix(month_year)
    st.dataframe(comp_matrix, use_container_width=True, hide_index=True)
    csv_data = comp_matrix.to_csv(index=False).encode("utf-8")
    st.download_button("Download Company Roster CSV", csv_data, file_name=f"roster_{month_year}.csv", mime="text/csv")

with tab2:
    st.subheader("Pod-Wise View")
    pod_list = query_df("SELECT name, pod_lead_name FROM pods ORDER BY name")
    pod_options = [f"{r['name']} (Lead: {r['pod_lead_name']})" for _, r in pod_list.iterrows()]
    selected_pod_label = st.selectbox("Select Pod", pod_options)
    selected_pod = selected_pod_label.split(" (Lead:")[0]
    pod_matrix = build_employee_matrix(month_year, pod_filter=selected_pod)
    st.dataframe(pod_matrix, use_container_width=True, hide_index=True)

with tab3:
    st.subheader("Brand-Wise Coverage View")
    brands_df = query_df("SELECT id, name, category FROM brands ORDER BY name")
    selected_brand_name = st.selectbox("Select Brand", brands_df["name"].tolist())
    brand_id = int(brands_df.loc[brands_df["name"] == selected_brand_name, "id"].iloc[0])

    rules_df = query_df(
        """
        SELECT p.name AS Process, r.operating_calendar AS Operating_Calendar, r.min_daily_staff AS Min_Staff
        FROM brand_process_rules r
        JOIN processes p ON r.process_id = p.id
        WHERE r.brand_id = ?
        """,
        (brand_id,),
    )
    st.write("**Configured Rules:**")
    st.dataframe(rules_df, use_container_width=True, hide_index=True)

    brand_cov = query_df(
        """
        SELECT re.date AS Date, p.name AS Process, e.name AS Employee, re.status AS Status
        FROM roster_entries re
        JOIN processes p ON re.process_id = p.id
        JOIN employees e ON re.employee_id = e.id
        WHERE re.month_year = ? AND re.brand_id = ?
        ORDER BY re.date, p.name
        """,
        (month_year, brand_id),
    )
    st.write("**Daily Assignment Schedule:**")
    st.dataframe(brand_cov, use_container_width=True, hide_index=True)

with tab4:
    st.subheader("Process-Wise Staffing View")
    procs_df = query_df("SELECT id, name FROM processes ORDER BY name")
    selected_proc = st.selectbox("Select Process", procs_df["name"].tolist())
    proc_id = int(procs_df.loc[procs_df["name"] == selected_proc, "id"].iloc[0])

    proc_df = query_df(
        """
        SELECT re.date AS Date, b.name AS Brand, e.name AS Employee, re.status AS Status
        FROM roster_entries re
        JOIN brands b ON re.brand_id = b.id
        JOIN employees e ON re.employee_id = e.id
        WHERE re.month_year = ? AND re.process_id = ?
        ORDER BY re.date, b.name
        """,
        (month_year, proc_id),
    )
    st.dataframe(proc_df, use_container_width=True, hide_index=True)

with tab5:
    st.subheader("Employee-Wise Schedule")
    emps_df = query_df("SELECT id, name, role, weekly_off_day, preferred_off_day FROM employees ORDER BY name")
    selected_emp_name = st.selectbox("Select Employee", emps_df["name"].tolist())
    emp_row = emps_df.loc[emps_df["name"] == selected_emp_name].iloc[0]
    emp_id = int(emp_row["id"])

    st.info(
        f"Role: **{emp_row['role']}** | Fixed Weekly Off: **{emp_row['weekly_off_day']}** | "
        f"Preferred Off: **{emp_row['preferred_off_day']}**"
    )

    emp_sched = query_df(
        """
        SELECT re.date AS Date, b.name AS Brand, p.name AS Process, re.status AS Status,
               CASE WHEN re.is_manual_override = 1 THEN 'Manual' ELSE 'Auto' END AS Source
        FROM roster_entries re
        JOIN brands b ON re.brand_id = b.id
        JOIN processes p ON re.process_id = p.id
        WHERE re.month_year = ? AND re.employee_id = ?
        ORDER BY re.date, b.name
        """,
        (month_year, emp_id),
    )
    counts = emp_sched["Status"].value_counts().to_dict()
    st.write("Monthly Status Summary:", counts)
    st.dataframe(emp_sched, use_container_width=True, hide_index=True)

with tab6:
    col_edit, col_sim = st.columns(2)

    with col_edit:
        st.subheader("Manual Roster Edit + Live Validation")
        all_emps = query_df("SELECT id, name FROM employees ORDER BY name")
        edit_emp_name = st.selectbox("Employee to Edit", all_emps["name"].tolist(), key="edit_emp")
        edit_emp_id = int(all_emps.loc[all_emps["name"] == edit_emp_name, "id"].iloc[0])

        emp_entries = query_df(
            """
            SELECT DISTINCT re.date, b.id AS brand_id, b.name AS brand_name, p.id AS proc_id, p.name AS proc_name
            FROM roster_entries re
            JOIN brands b ON re.brand_id = b.id
            JOIN processes p ON re.process_id = p.id
            WHERE re.month_year = ? AND re.employee_id = ?
            ORDER BY re.date
            """,
            (month_year, edit_emp_id),
        )
        if not emp_entries.empty:
            edit_date = st.selectbox("Date", sorted(emp_entries["date"].unique().tolist()), key="edit_date")
            new_status = st.selectbox("New Status", ["WORKING", "WEEKLY_OFF", "PLANNED_LEAVE", "COMP_OFF"], key="edit_status")
            if st.button("Apply Manual Edit & Re-Validate"):
                conn = get_connection()
                conn.execute(
                    """
                    UPDATE roster_entries
                    SET status = ?, is_manual_override = 1
                    WHERE month_year = ? AND employee_id = ? AND date = ?
                    """,
                    (new_status, month_year, edit_emp_id, edit_date),
                )
                conn.commit()
                conn.close()
                validate_roster(month_year)
                st.success(f"Updated {edit_emp_name} on {edit_date} to {new_status} and re-validated.")
                st.rerun()

    with col_sim:
        st.subheader("Post-Generation Change Simulator")
        sim_emp_name = st.selectbox("Simulate Employee Unavailability", all_emps["name"].tolist(), key="sim_emp")
        sim_emp_id = int(all_emps.loc[all_emps["name"] == sim_emp_name, "id"].iloc[0])
        sim_date = st.text_input("Date (YYYY-MM-DD)", value=f"{month_year}-15", key="sim_date")

        if st.button("Run Impact Simulation"):
            impact = simulate_unavailability(month_year, sim_emp_id, sim_date)
            if impact:
                st.dataframe(pd.DataFrame(impact), use_container_width=True, hide_index=True)
            else:
                st.info("This employee has no active brand assignments.")

with tab7:
    st.subheader("Manage Assignments, Brand Rules & Leaves (No Code Needed)")
    c1, c2, c3 = st.columns(3)

    with c1:
        st.write("**Add Assignment**")
        emps = query_df("SELECT id, name FROM employees ORDER BY name")
        brands = query_df("SELECT id, name FROM brands ORDER BY name")
        procs = query_df("SELECT id, name FROM processes ORDER BY name")

        a_emp = st.selectbox("Employee", emps["name"].tolist(), key="a_emp")
        a_brand = st.selectbox("Brand", brands["name"].tolist(), key="a_brand")
        a_proc = st.selectbox("Process", procs["name"].tolist(), key="a_proc")
        if st.button("Add Assignment"):
            e_id = int(emps.loc[emps["name"] == a_emp, "id"].iloc[0])
            b_id = int(brands.loc[brands["name"] == a_brand, "id"].iloc[0])
            p_id = int(procs.loc[procs["name"] == a_proc, "id"].iloc[0])
            add_assignment(e_id, b_id, p_id)
            generate_roster(month_year)
            st.success("Assignment added and roster updated.")
            st.rerun()

    with c2:
        st.write("**Update Brand Rule**")
        r_brand = st.selectbox("Brand", brands["name"].tolist(), key="r_brand")
        r_proc = st.selectbox("Process", procs["name"].tolist(), key="r_proc")
        r_cal = st.selectbox("Operating Calendar", ["365_days", "daily_except_holidays", "sundays_and_holidays_off"], key="r_cal")
        r_min = st.number_input("Min Daily Staff", min_value=1, max_value=5, value=1, key="r_min")
        if st.button("Update Rule"):
            b_id = int(brands.loc[brands["name"] == r_brand, "id"].iloc[0])
            p_id = int(procs.loc[procs["name"] == r_proc, "id"].iloc[0])
            update_brand_rule(b_id, p_id, r_cal, int(r_min))
            generate_roster(month_year)
            st.success("Rule updated and roster regenerated.")
            st.rerun()

    with c3:
        st.write("**Add Approved Leave**")
        l_emp = st.selectbox("Employee", emps["name"].tolist(), key="l_emp")
        l_date = st.text_input("Leave Date (YYYY-MM-DD)", value=f"{month_year}-20", key="l_date")
        l_type = st.selectbox("Leave Type", ["planned_leave", "comp_off", "emergency_leave"], key="l_type")
        if st.button("Add Leave"):
            e_id = int(emps.loc[emps["name"] == l_emp, "id"].iloc[0])
            add_leave(e_id, l_date, l_type)
            generate_roster(month_year)
            st.success("Leave added and roster regenerated.")
            st.rerun()