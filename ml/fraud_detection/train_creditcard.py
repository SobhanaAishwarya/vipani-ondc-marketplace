"""TRACK A - Fraud detection benchmark on the REAL ULB credit-card dataset.

This script is the evidence for assignment KPI 2 ("AI model achieving 85%+
accuracy in fraud detection"). Nothing is hard-coded: every number written to
ml/reports/ comes from this run.

Pipeline
--------
  load -> clean -> EDA -> feature engineering -> stratified split
       -> class-imbalance handling -> train 3 models -> evaluate -> select
       -> persist model + metrics + plots

Leakage control
---------------
  * The train/test split happens BEFORE any fitting.
  * Scaling is fitted on the training fold only, inside a Pipeline.
  * SMOTE is applied inside the cross-validation/training path only - never to
    the test set, which stays at its natural 0.172% fraud rate.

Run:  python ml/fraud_detection/train_creditcard.py
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from imblearn.over_sampling import SMOTE
from imblearn.pipeline import Pipeline as ImbPipeline
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

try:
    from xgboost import XGBClassifier

    HAS_XGB = True
except ImportError:  # pragma: no cover
    HAS_XGB = False

ML_DIR = Path(__file__).resolve().parents[1]
DATA_PATH = ML_DIR / "datasets" / "creditcard.csv"
MODEL_DIR = ML_DIR / "models"
REPORT_DIR = ML_DIR / "reports"
FIG_DIR = REPORT_DIR / "figures"

RANDOM_STATE = 42
TEST_SIZE = 0.20
MODEL_VERSION = "creditcard-benchmark-v1"

for d in (MODEL_DIR, REPORT_DIR, FIG_DIR):
    d.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- #
# 1. Load + clean
# --------------------------------------------------------------------------- #
def load_data() -> pd.DataFrame:
    if not DATA_PATH.exists():
        raise SystemExit(
            f"Dataset not found at {DATA_PATH}\n"
            "Run: python ml/fraud_detection/download_dataset.py"
        )
    df = pd.read_csv(DATA_PATH)
    print(f"Loaded {len(df):,} rows x {df.shape[1]} columns")

    before = len(df)
    df = df.drop_duplicates()
    print(f"Removed {before - len(df):,} exact duplicate rows -> {len(df):,} remain")

    missing = int(df.isna().sum().sum())
    print(f"Missing values: {missing}")
    if missing:
        df = df.dropna()
    return df


# --------------------------------------------------------------------------- #
# 2. Exploratory data analysis
# --------------------------------------------------------------------------- #
def run_eda(df: pd.DataFrame) -> dict:
    n = len(df)
    fraud = int(df["Class"].sum())
    legit = n - fraud
    stats = {
        "rows": n,
        "fraud_rows": fraud,
        "legitimate_rows": legit,
        "fraud_rate_percent": round(100 * fraud / n, 4),
        "imbalance_ratio": round(legit / max(1, fraud), 1),
        "amount_mean_legit": round(float(df.loc[df.Class == 0, "Amount"].mean()), 2),
        "amount_mean_fraud": round(float(df.loc[df.Class == 1, "Amount"].mean()), 2),
        "amount_median_legit": round(float(df.loc[df.Class == 0, "Amount"].median()), 2),
        "amount_median_fraud": round(float(df.loc[df.Class == 1, "Amount"].median()), 2),
        "time_span_hours": round(float(df["Time"].max() / 3600), 1),
    }
    print("\n--- EDA ---")
    for k, v in stats.items():
        print(f"  {k:24s} {v}")

    # class balance plot
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    counts = df["Class"].value_counts().sort_index()
    axes[0].bar(["Legitimate", "Fraud"], counts.values, color=["#3b82f6", "#ef4444"])
    axes[0].set_yscale("log")
    axes[0].set_title(f"Class balance (log scale)\n{stats['fraud_rate_percent']}% fraud")
    axes[0].set_ylabel("transactions")

    sns.kdeplot(
        data=df[df.Amount < 500], x="Amount", hue="Class", common_norm=False,
        ax=axes[1], fill=True, palette=["#3b82f6", "#ef4444"],
    )
    axes[1].set_title("Amount distribution by class (< 500)")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "eda_class_and_amount.png", dpi=130)
    plt.close(fig)

    # correlation of engineered/raw features with the label
    corr = df.corr(numeric_only=True)["Class"].drop("Class").sort_values()
    fig, ax = plt.subplots(figsize=(9, 7))
    top = pd.concat([corr.head(8), corr.tail(8)])
    ax.barh(top.index, top.values, color=np.where(top.values < 0, "#3b82f6", "#ef4444"))
    ax.set_title("Strongest linear correlations with the fraud label")
    ax.set_xlabel("Pearson r")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "eda_correlations.png", dpi=130)
    plt.close(fig)

    return stats


# --------------------------------------------------------------------------- #
# 3. Feature engineering
# --------------------------------------------------------------------------- #
def engineer_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add features derivable from a single transaction only.

    Every feature below is computable at scoring time from the transaction
    itself, so none of them leak information from the future or from the label.
    """
    out = df.copy()
    # Time is seconds since the first transaction in the capture window.
    out["hour_of_day"] = (out["Time"] // 3600) % 24
    out["is_night"] = ((out["hour_of_day"] < 6) | (out["hour_of_day"] >= 22)).astype(int)
    # log1p tames the very long right tail of Amount
    out["log_amount"] = np.log1p(out["Amount"])
    out["is_zero_amount"] = (out["Amount"] == 0).astype(int)
    out = out.drop(columns=["Time"])
    print(f"\nFeature engineering -> {out.shape[1] - 1} predictors")
    return out


# --------------------------------------------------------------------------- #
# 4. Models
# --------------------------------------------------------------------------- #
def build_models() -> dict[str, ImbPipeline]:
    """Three candidates, each with its own imbalance strategy.

    SMOTE is placed INSIDE an imblearn Pipeline so that resampling only ever
    touches the training fold - this is the standard guard against the classic
    "oversample before split" leak.
    """
    models: dict[str, ImbPipeline] = {
        "LogisticRegression": ImbPipeline(
            steps=[
                ("scaler", StandardScaler()),
                (
                    "clf",
                    LogisticRegression(
                        max_iter=2000,
                        class_weight="balanced",
                        random_state=RANDOM_STATE,
                    ),
                ),
            ]
        ),
        "RandomForest": ImbPipeline(
            steps=[
                ("smote", SMOTE(random_state=RANDOM_STATE, k_neighbors=5)),
                (
                    "clf",
                    RandomForestClassifier(
                        n_estimators=200,
                        max_depth=14,
                        min_samples_leaf=2,
                        class_weight="balanced_subsample",
                        random_state=RANDOM_STATE,
                        n_jobs=-1,
                    ),
                ),
            ]
        ),
    }
    if HAS_XGB:
        models["XGBoost"] = ImbPipeline(
            steps=[
                (
                    "clf",
                    XGBClassifier(
                        n_estimators=400,
                        max_depth=5,
                        learning_rate=0.1,
                        subsample=0.9,
                        colsample_bytree=0.9,
                        eval_metric="aucpr",
                        # scale_pos_weight is XGBoost's native imbalance handling
                        # and is set from the TRAINING fold only (see train()).
                        random_state=RANDOM_STATE,
                        n_jobs=-1,
                        tree_method="hist",
                    ),
                )
            ]
        )
    return models


def evaluate(name: str, y_true, y_pred, y_prob, fit_seconds: float) -> dict:
    cm = confusion_matrix(y_true, y_pred)
    tn, fp, fn, tp = cm.ravel()
    return {
        "model": name,
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "precision": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall": float(recall_score(y_true, y_pred, zero_division=0)),
        "f1": float(f1_score(y_true, y_pred, zero_division=0)),
        "roc_auc": float(roc_auc_score(y_true, y_prob)),
        "pr_auc": float(average_precision_score(y_true, y_prob)),
        "confusion_matrix": {
            "true_negative": int(tn),
            "false_positive": int(fp),
            "false_negative": int(fn),
            "true_positive": int(tp),
        },
        "fit_seconds": round(fit_seconds, 2),
    }


def plot_diagnostics(results: list[dict], curves: dict) -> None:
    # ROC
    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    for name, (fpr, tpr, _) in curves["roc"].items():
        auc = next(r["roc_auc"] for r in results if r["model"] == name)
        axes[0].plot(fpr, tpr, label=f"{name} (AUC={auc:.4f})")
    axes[0].plot([0, 1], [0, 1], "k--", alpha=0.4)
    axes[0].set_xlabel("False positive rate")
    axes[0].set_ylabel("True positive rate")
    axes[0].set_title("ROC curve")
    axes[0].legend(loc="lower right")

    for name, (prec, rec, _) in curves["pr"].items():
        ap = next(r["pr_auc"] for r in results if r["model"] == name)
        axes[1].plot(rec, prec, label=f"{name} (AP={ap:.4f})")
    axes[1].set_xlabel("Recall")
    axes[1].set_ylabel("Precision")
    axes[1].set_title("Precision-Recall curve (the informative view when 0.17% is positive)")
    axes[1].legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "creditcard_roc_pr.png", dpi=130)
    plt.close(fig)

    # confusion matrices
    n = len(results)
    fig, axes = plt.subplots(1, n, figsize=(5 * n, 4.2))
    if n == 1:
        axes = [axes]
    for ax, r in zip(axes, results):
        cm = r["confusion_matrix"]
        mat = np.array(
            [[cm["true_negative"], cm["false_positive"]],
             [cm["false_negative"], cm["true_positive"]]]
        )
        sns.heatmap(
            mat, annot=True, fmt=",d", cmap="Blues", cbar=False, ax=ax,
            xticklabels=["pred legit", "pred fraud"],
            yticklabels=["true legit", "true fraud"],
        )
        ax.set_title(f"{r['model']}\nrecall={r['recall']:.3f}  precision={r['precision']:.3f}")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "creditcard_confusion_matrices.png", dpi=130)
    plt.close(fig)


# --------------------------------------------------------------------------- #
# 5. Main
# --------------------------------------------------------------------------- #
def main() -> None:
    print("=" * 78)
    print("TRACK A - Fraud detection on the REAL ULB credit-card dataset")
    print("=" * 78)

    df = load_data()
    eda_stats = run_eda(df)
    df = engineer_features(df)

    X = df.drop(columns=["Class"])
    y = df["Class"].astype(int)

    # Split FIRST. The test fold keeps its natural imbalance.
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=TEST_SIZE, stratify=y, random_state=RANDOM_STATE
    )
    print(
        f"\nSplit -> train {len(X_train):,} (fraud {int(y_train.sum())}) | "
        f"test {len(X_test):,} (fraud {int(y_test.sum())})"
    )

    models = build_models()
    if "XGBoost" in models:
        pos = int(y_train.sum())
        neg = len(y_train) - pos
        models["XGBoost"].named_steps["clf"].set_params(scale_pos_weight=neg / max(1, pos))
        print(f"XGBoost scale_pos_weight (from training fold only) = {neg / pos:.1f}")

    results: list[dict] = []
    curves: dict = {"roc": {}, "pr": {}}
    fitted: dict[str, ImbPipeline] = {}

    for name, pipe in models.items():
        print(f"\n--- Training {name} ---")
        t0 = time.perf_counter()
        pipe.fit(X_train, y_train)
        fit_seconds = time.perf_counter() - t0

        y_prob = pipe.predict_proba(X_test)[:, 1]
        y_pred = (y_prob >= 0.5).astype(int)

        res = evaluate(name, y_test, y_pred, y_prob, fit_seconds)
        results.append(res)
        fitted[name] = pipe
        curves["roc"][name] = roc_curve(y_test, y_prob)
        pr = precision_recall_curve(y_test, y_prob)
        curves["pr"][name] = (pr[0], pr[1], pr[2])

        print(
            f"  accuracy={res['accuracy']:.6f}  precision={res['precision']:.4f}  "
            f"recall={res['recall']:.4f}  f1={res['f1']:.4f}  "
            f"roc_auc={res['roc_auc']:.4f}  pr_auc={res['pr_auc']:.4f}"
        )
        print(classification_report(y_test, y_pred, digits=4, zero_division=0))

    plot_diagnostics(results, curves)

    # Model selection: PR-AUC, not accuracy. With 0.17% positives a model that
    # predicts "legitimate" for everything already scores 99.83% accuracy, so
    # accuracy alone cannot discriminate between candidates.
    best = max(results, key=lambda r: r["pr_auc"])
    best_name = best["model"]
    print(f"\nSelected model (highest PR-AUC): {best_name}")

    model_path = MODEL_DIR / "creditcard_fraud_model.joblib"
    joblib.dump(
        {
            "pipeline": fitted[best_name],
            "feature_names": list(X.columns),
            "model_version": f"{MODEL_VERSION}-{best_name}",
            "trained_at": pd.Timestamp.now(tz="UTC").isoformat(),
        },
        model_path,
    )
    print(f"Saved -> {model_path}")

    # Majority-class baseline, for honest context on what accuracy means here.
    baseline_accuracy = float((y_test == 0).mean())

    payload = {
        "track": "A",
        "dataset": {
            "name": "Credit Card Fraud Detection (ULB / Worldline, 2013)",
            "source_url": (
                "https://raw.githubusercontent.com/nsethi31/"
                "Kaggle-Data-Credit-Card-Fraud-Detection/master/creditcard.csv"
            ),
            "real_data": True,
            **eda_stats,
        },
        "protocol": {
            "test_size": TEST_SIZE,
            "stratified": True,
            "random_state": RANDOM_STATE,
            "decision_threshold": 0.5,
            "imbalance_handling": "class_weight (LR), SMOTE inside pipeline (RF), "
            "scale_pos_weight (XGBoost)",
            "leakage_controls": "split before fit; scaler and SMOTE fitted on the "
            "training fold only; test fold keeps its natural 0.17% fraud rate",
        },
        "majority_class_baseline_accuracy": baseline_accuracy,
        "results": results,
        "selected_model": best_name,
        "selection_criterion": "highest PR-AUC",
        "kpi_accuracy_target": 0.85,
        "kpi_accuracy_met": bool(best["accuracy"] >= 0.85),
        "model_version": f"{MODEL_VERSION}-{best_name}",
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
    }
    out = REPORT_DIR / "creditcard_metrics.json"
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Metrics -> {out}")

    print("\n" + "=" * 78)
    print("SUMMARY (real measured values)")
    print("=" * 78)
    print(f"{'model':<20}{'accuracy':>12}{'precision':>12}{'recall':>10}{'f1':>10}{'roc_auc':>10}{'pr_auc':>10}")
    for r in results:
        print(
            f"{r['model']:<20}{r['accuracy']:>12.6f}{r['precision']:>12.4f}"
            f"{r['recall']:>10.4f}{r['f1']:>10.4f}{r['roc_auc']:>10.4f}{r['pr_auc']:>10.4f}"
        )
    print(f"\nAlways-predict-legitimate baseline accuracy: {baseline_accuracy:.6f}")
    print(f"KPI target 85% accuracy met by selected model: {payload['kpi_accuracy_met']}")


if __name__ == "__main__":
    main()
