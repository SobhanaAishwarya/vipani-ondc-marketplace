"""Fetch the real public fraud dataset used by Track A of this project.

DATASET: "Credit Card Fraud Detection" (ULB Machine Learning Group, Worldline)
  284,807 real European card transactions from September 2013,
  492 of which are confirmed frauds (0.172% - severely imbalanced).
  Features V1..V28 are the principal components of the original (confidential)
  features; `Time` and `Amount` are the only two raw columns retained.

WHY THIS DATASET (see docs/ML.md for the full justification):
  * It is REAL labelled transaction data, not simulated.
  * Its extreme class imbalance is exactly the condition the assignment warns
    about, so it forces honest metric selection (ROC-AUC, PR, recall) rather
    than headline accuracy.
  * It is redistributable and reachable without Kaggle credentials, which
    PaySim and IEEE-CIS are not from this environment.

Usage:  python ml/fraud_detection/download_dataset.py
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

DATASET_URL = (
    "https://raw.githubusercontent.com/nsethi31/"
    "Kaggle-Data-Credit-Card-Fraud-Detection/master/creditcard.csv"
)
DEST = Path(__file__).resolve().parents[1] / "datasets" / "creditcard.csv"
EXPECTED_ROWS = 284_807


def download(force: bool = False) -> Path:
    DEST.parent.mkdir(parents=True, exist_ok=True)
    if DEST.exists() and not force:
        size_mb = DEST.stat().st_size / (1024 * 1024)
        print(f"Dataset already present: {DEST} ({size_mb:.1f} MB)")
        return DEST

    print(f"Downloading the ULB credit-card fraud dataset ...\n  from {DATASET_URL}")
    urllib.request.urlopen  # noqa: B018  (documents the transport used)
    with urllib.request.urlopen(DATASET_URL, timeout=300) as response:  # noqa: S310
        data = response.read()
    DEST.write_bytes(data)
    print(f"Saved {len(data) / (1024 * 1024):.1f} MB to {DEST}")
    return DEST


def verify(path: Path) -> bool:
    with path.open("r", encoding="utf-8") as fh:
        header = fh.readline().strip()
        rows = sum(1 for _ in fh)
    ok_header = header.startswith("Time,V1,V2") and header.endswith("Amount,Class")
    print(f"Header OK: {ok_header} | data rows: {rows:,} (expected {EXPECTED_ROWS:,})")
    return ok_header and rows == EXPECTED_ROWS


if __name__ == "__main__":
    force = "--force" in sys.argv
    path = download(force=force)
    sys.exit(0 if verify(path) else 1)
