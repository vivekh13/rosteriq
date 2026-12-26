import os
import json
import joblib
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns

from sklearn.model_selection import train_test_split
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.ensemble import RandomForestRegressor, RandomForestClassifier
from sklearn.metrics import (
    mean_absolute_error,
    r2_score,
    confusion_matrix,
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
)

os.makedirs("models", exist_ok=True)
os.makedirs("outputs", exist_ok=True)


def train_demand_model():
    """
    MODEL 1: Daily Workload Forecasting (Regression)
    Compares Linear Regression vs Random Forest Regressor using MAE and R2 Score.
    """
    print("=" * 60)
    print("MODEL 1: DAILY WORKLOAD FORECASTING (REGRESSION)")
    print("=" * 60)

    df = pd.read_csv("ml_data/daily_demand_2026.csv")

    feature_cols = [
        "day_of_week",
        "month",
        "day",
        "is_weekend",
        "is_holiday",
        "is_festive_window",
        "min_daily_staff",
        "process_name",
        "staffing_type",
    ]
    X = pd.get_dummies(df[feature_cols], columns=["process_name", "staffing_type"], drop_first=False)
    y = df["ticket_volume"]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42
    )

    # 1. Linear Regression (Baseline)
    lr = LinearRegression()
    lr.fit(X_train, y_train)
    lr_preds = lr.predict(X_test)
    lr_mae = round(float(mean_absolute_error(y_test, lr_preds)), 2)
    lr_r2 = round(float(r2_score(y_test, lr_preds)), 3)

    # 2. Random Forest Regressor
    rf = RandomForestRegressor(n_estimators=100, max_depth=10, random_state=42)
    rf.fit(X_train, y_train)
    rf_preds = rf.predict(X_test)
    rf_mae = round(float(mean_absolute_error(y_test, rf_preds)), 2)
    rf_r2 = round(float(r2_score(y_test, rf_preds)), 3)

    print(f"Linear Regression       -> MAE: {lr_mae} tickets | R2 Score: {lr_r2}")
    print(f"Random Forest Regressor -> MAE: {rf_mae} tickets | R2 Score: {rf_r2}")

    joblib.dump(rf, "models/demand_model.pkl")
    joblib.dump(list(X.columns), "models/demand_features.pkl")

    # Build a 30-day sample workload forecast for the web dashboard chart
    latest_brands = df[["brand_id", "brand_name", "process_name", "staffing_type", "min_daily_staff"]].drop_duplicates()
    forecast_dates = pd.date_range("2026-04-01", "2026-04-30", freq="D")
    holidays = {"2026-04-03"}

    f_rows = []
    for dt in forecast_dates:
        dt_str = dt.strftime("%Y-%m-%d")
        for _, bp in latest_brands.iterrows():
            f_rows.append({
                "date": dt_str,
                "brand_name": bp["brand_name"],
                "process_name": bp["process_name"],
                "staffing_type": bp["staffing_type"],
                "min_daily_staff": bp["min_daily_staff"],
                "day_of_week": dt.dayofweek,
                "month": dt.month,
                "day": dt.day,
                "is_weekend": int(dt.dayofweek >= 5),
                "is_holiday": int(dt_str in holidays),
                "is_festive_window": 0,
            })

    f_df = pd.DataFrame(f_rows)
    X_future = pd.get_dummies(f_df[feature_cols], columns=["process_name", "staffing_type"], drop_first=False)
    for col in X.columns:
        if col not in X_future.columns:
            X_future[col] = 0
    X_future = X_future[X.columns]

    f_df["predicted_tickets"] = rf.predict(X_future).round(0).astype(int)
    daily_forecast = f_df.groupby("date")["predicted_tickets"].sum().reset_index()
    daily_forecast.to_csv("ml_data/demand_forecast_next_month.csv", index=False)

    return {
        "linear_regression": {"mae": lr_mae, "r2": lr_r2},
        "random_forest": {"mae": rf_mae, "r2": rf_r2},
        "best_model": "Random Forest Regressor",
    }


def train_leave_risk_model():
    """
    MODEL 2: Burnout & Unplanned Leave Risk Prediction (Classification)
    Compares Logistic Regression vs Random Forest Classifier.
    Evaluates with Confusion Matrix, Accuracy, Precision, Recall, and F1-Score.
    """
    print("\n" + "=" * 60)
    print("MODEL 2: BURNOUT & UNPLANNED LEAVE RISK (CLASSIFICATION)")
    print("=" * 60)

    att = pd.read_csv("ml_data/attendance_history_2026.csv")

    # Filter only scheduled working days (WORKING or UNPLANNED_LEAVE)
    work_df = att[att["status"].isin(["WORKING", "UNPLANNED_LEAVE"])].copy()
    work_df["date"] = pd.to_datetime(work_df["date"])
    work_df = work_df.sort_values(["employee_id", "date"])

    # Use previous day's consecutive work days so there is zero data leakage
    work_df["prev_consecutive_days"] = (
        work_df.groupby("employee_id")["consecutive_work_days"].shift(1).fillna(0)
    )
    work_df["day_of_week"] = work_df["date"].dt.dayofweek
    work_df["is_pod_lead"] = work_df["role"].str.contains("Lead", case=False).astype(int)

    feature_cols = [
        "prev_consecutive_days",
        "sunday_shifts_last_30d",
        "brands_handled_count",
        "comp_off_balance",
        "tenure_months",
        "day_of_week",
        "is_pod_lead",
    ]

    X = work_df[feature_cols]
    y = work_df["is_unplanned_leave"]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=y
    )

    models = {
        "Logistic Regression": LogisticRegression(
            class_weight="balanced", max_iter=1000, random_state=42
        ),
        "Random Forest Classifier": RandomForestClassifier(
            n_estimators=100, max_depth=6, class_weight="balanced", random_state=42
        ),
    }

    results = {}
    best_model = None
    best_f1 = -1
    best_name = ""
    best_cm = None

    for name, model in models.items():
        model.fit(X_train, y_train)
        preds = model.predict(X_test)

        acc = round(float(accuracy_score(y_test, preds)), 3)
        prec = round(float(precision_score(y_test, preds, zero_division=0)), 3)
        rec = round(float(recall_score(y_test, preds, zero_division=0)), 3)
        f1 = round(float(f1_score(y_test, preds, zero_division=0)), 3)
        cm = confusion_matrix(y_test, preds)

        print(f"\n--- {name} ---")
        print(f"Accuracy : {acc} | Precision: {prec} | Recall: {rec} | F1-Score: {f1}")
        print("Confusion Matrix:\n", cm)

        results[name] = {
            "accuracy": acc,
            "precision": prec,
            "recall": rec,
            "f1": f1,
            "confusion_matrix": cm.tolist(),
        }

        if f1 > best_f1:
            best_f1 = f1
            best_model = model
            best_name = name
            best_cm = cm

    joblib.dump(best_model, "models/leave_risk_model.pkl")
    joblib.dump(feature_cols, "models/leave_risk_features.pkl")

    # Save Confusion Matrix PNG (for PPT slides)
    plt.figure(figsize=(6, 5))
    sns.heatmap(
        best_cm,
        annot=True,
        fmt="d",
        cmap="Blues",
        xticklabels=["Predicted Working (0)", "Predicted Leave (1)"],
        yticklabels=["Actual Working (0)", "Actual Leave (1)"],
    )
    plt.title(f"Confusion Matrix - {best_name}")
    plt.ylabel("Actual")
    plt.xlabel("Predicted")
    plt.tight_layout()
    plt.savefig("outputs/confusion_matrix.png", dpi=150)
    plt.close()

    # Save Feature Importance PNG (from Random Forest)
    rf_clf = models["Random Forest Classifier"]
    imp_df = pd.DataFrame({
        "feature": feature_cols,
        "importance": rf_clf.feature_importances_.round(4),
    }).sort_values("importance", ascending=True)

    plt.figure(figsize=(7, 4.5))
    plt.barh(imp_df["feature"], imp_df["importance"], color="#4F46E5")
    plt.title("Top Burnout & Unplanned Leave Drivers")
    plt.xlabel("Importance Score")
    plt.tight_layout()
    plt.savefig("outputs/feature_importance.png", dpi=150)
    plt.close()

    # Predict latest Burnout Risk % for all 32 employees
    latest_emp = work_df.groupby("employee_id").tail(1).copy()
    latest_emp["leave_risk_pct"] = (
        best_model.predict_proba(latest_emp[feature_cols])[:, 1] * 100
    ).round(1)
    latest_emp["risk_level"] = pd.cut(
        latest_emp["leave_risk_pct"],
        bins=[-1, 35, 60, 100],
        labels=["Low", "Medium", "High"],
    )

    risk_df = latest_emp[[
        "employee_id",
        "employee_name",
        "role",
        "pod_id",
        "prev_consecutive_days",
        "sunday_shifts_last_30d",
        "brands_handled_count",
        "comp_off_balance",
        "leave_risk_pct",
        "risk_level",
    ]].sort_values("leave_risk_pct", ascending=False)

    risk_df.to_csv("ml_data/employee_risk_scores.csv", index=False)

    print(f"\nBest Leave Risk Model: {best_name} (F1: {best_f1})")
    print("Saved charts -> outputs/confusion_matrix.png & outputs/feature_importance.png")
    print("Saved risk scores -> ml_data/employee_risk_scores.csv")
    print("\nTop 5 High Burnout-Risk Employees:")
    print(risk_df[["employee_name", "prev_consecutive_days", "sunday_shifts_last_30d", "leave_risk_pct", "risk_level"]].head(5).to_string(index=False))

    return {
        "models": results,
        "best_model": best_name,
        "feature_importance": imp_df.sort_values("importance", ascending=False).to_dict("records"),
    }


if __name__ == "__main__":
    demand_metrics = train_demand_model()
    leave_metrics = train_leave_risk_model()

    # Save all ML metrics to JSON so our Modern SaaS Web App can display them live!
    with open("models/ml_metrics.json", "w") as f:
        json.dump({"demand": demand_metrics, "leave_risk": leave_metrics}, f, indent=2)
    print("\nAll ML metrics saved -> models/ml_metrics.json")