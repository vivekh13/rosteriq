# RosterIQ — Smart Workforce Roster Optimization & Leave Risk Prediction

**Imarticus Learning Data Science Project Competition (Dec 2026 Edition)**  
**Author:** Vivek Hotkar

- **Live Deployed App:** https://rosteriq-0x02.onrender.com/ *(Free Render tier may take ~30–50s on first load; click **1-Click Demo Login** to explore immediately)*
- **Presentation (6 Slides):** `RosterIQ_Competition_Deck.pptx`
- **Demo Credentials:** `admin@rosteriq.in` / `admin123` (Operations Manager) or `lead@rosteriq.in` / `lead123` (Pod Lead), or sign up with any personal email.

---

## 1. Problem Statement
Multi-brand customer support teams managing **15 client brands** and **32 employees across 4 pods** rely on manual Excel rosters. On the December 2026 baseline (907 required shifts), manual scheduling left **125 hard SLA gaps (86.2% coverage)**, exposing the business to **₹2,50,000/month** in SLA penalties (₹2,000/gap), blind burnout-driven sudden leaves, and error-prone 1.5x Sunday/holiday overtime tracking.

## 2. Overall Solution Approach
1. **Custom 12-Month Dataset (`ml_data_generator.py`, `ml_data/`):** Generated realistic multi-brand daily ticket demand and 32-employee attendance/burnout history (avoiding standard capstone datasets).
2. **Dual Machine Learning Models (`ml_models.py`, `models/`):**
   - **Workload Forecasting (Regression):** Compared Linear Regression vs. Random Forest Regressor for 30-day ticket demand.
   - **Sudden Leave / Burnout Risk (Classification):** Compared Logistic Regression vs. Random Forest Classifier using `class_weight="balanced"` to handle the 6.1% minority leave class.
3. **Rule, Auto-Resolve & SLA-Safe Shift Swap Engine (`scheduler.py`, `server.py`):** Detects hard/soft gaps, resolves open slots by lowest burnout risk in 1 click, and automatically rolls back any shift swap that creates a new hard gap.
4. **Live Cloud SaaS (`server.py`, `templates/`):** Deployed on Render with Pod Health Scorecards, SPOF Radar, Smart Alert Bell, 3-sheet HR Payroll Excel export, Bulk CSV onboarding, Activity Log audit trail, and an AI Copilot drawer.

## 3. Key Findings
| Component | Winner / Result | Comparison / Business Impact |
| :--- | :--- | :--- |
| **Daily Ticket Forecast** | **Random Forest Regressor** (`R² = 0.957`, `MAE = 5.39` tickets) | Outperforms Linear Regression (`R² = 0.895`, `MAE = 8.79`) |
| **Sudden Leave Risk** | **Logistic Regression** (`Recall = 58.7%`, `F1 = 0.173`, `Acc = 59.5%`) | Catches **84 / 143** sudden leaves early (`TN=1101, FP=746, FN=59, TP=84`) vs. **0 / 143** for a naive 92.8% majority baseline |
| **Top Burnout Drivers** | `prev_consecutive_days` (`0.39`), `sunday_shifts_last_30d` (`0.26`) | Accounts for 65% of burnout risk; segments staff into **2 Safe / 23 Watch / 7 Burnout** |
| **1-Click Auto-Resolve ROI** | **₹2,08,200 Net Monthly Saving** (`86.2% → 100.0%` coverage) | Avoids **₹2,50,000** SLA penalties at **₹41,800** extra OT cost |

## 4. Repository Structure
- `RosterIQ_Competition_Deck.pptx` — 6-slide competition presentation
- `server.py` — Flask web app, REST APIs, auth, ROI, shift swap, audit log, AI copilot
- `scheduler.py`, `database.py`, `seed_data.py` — SQLite schema, SLA validation, and roster engine
- `ml_data_generator.py`, `ml_models.py` — Dataset generator and scikit-learn training pipeline
- `ml_data/` — `attendance_history_2026.csv`, `daily_demand_2026.csv`, `demand_forecast_next_month.csv`, `employee_risk_scores.csv`
- `models/` — Saved `.pkl` models and `ml_metrics.json`
- `outputs/` — `confusion_matrix.png` and `feature_importance.png`
- `templates/` — `login.html` and `index.html`

## 5. Run Locally
```bash
pip install -r requirements.txt
python server.py
