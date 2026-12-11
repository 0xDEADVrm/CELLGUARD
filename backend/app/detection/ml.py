"""ML anomaly layer: Isolation Forest, Local Outlier Factor (novelty), One-Class SVM and a
robust-z statistical baseline, trained on NORMAL windows only.

Scores are *ranking signals* (higher = more unusual), NOT probabilities of attack. The
decision threshold is set on a separate validation set of normal windows at a target
false-positive rate; it is never tuned on the test set.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.neighbors import LocalOutlierFactor
from sklearn.preprocessing import RobustScaler
from sklearn.svm import OneClassSVM

from app.detection.features import ML_FEATURES

MODEL_VERSION = "1.0.0"


@dataclass
class FittedDetector:
    name: str
    scaler: RobustScaler
    model: object | None
    threshold: float = np.inf
    params: dict | None = None

    def score(self, x: np.ndarray) -> np.ndarray:
        z = self.scaler.transform(x)
        if self.name == "robust_z":
            return np.max(np.abs(z), axis=1)
        return -self.model.decision_function(z)

    def explain(self, x_row: np.ndarray, top: int = 3) -> list[dict]:
        z = self.scaler.transform(x_row.reshape(1, -1))[0]
        order = np.argsort(-np.abs(z))[:top]
        return [{"feature": ML_FEATURES[i], "value": float(x_row[i]), "robust_z": float(z[i]),
                 "baseline_median": float(self.scaler.center_[i])} for i in order]


def fit(name: str, x_train: np.ndarray, seed: int = 0) -> FittedDetector:
    scaler = RobustScaler().fit(x_train)
    z = scaler.transform(x_train)
    params: dict = {}
    if name == "isolation_forest":
        params = {"n_estimators": 300, "max_samples": 512, "random_state": seed}
        model = IsolationForest(**params).fit(z)
    elif name == "lof":
        params = {"n_neighbors": 35, "novelty": True}
        model = LocalOutlierFactor(**params).fit(z)
    elif name == "ocsvm":
        rng = np.random.default_rng(seed)
        sub = z[rng.choice(len(z), size=min(len(z), 4000), replace=False)]
        params = {"kernel": "rbf", "nu": 0.02, "gamma": "scale", "train_subsample": len(sub)}
        model = OneClassSVM(kernel="rbf", nu=0.02, gamma="scale").fit(sub)
    elif name == "robust_z":
        model = None
        params = {"statistic": "max |x - median| / IQR-scale over features"}
    else:
        raise ValueError(name)
    return FittedDetector(name, scaler, model, params=params)


def calibrate_threshold(det: FittedDetector, x_val_normal: np.ndarray, target_fpr: float = 0.01) -> float:
    s = det.score(x_val_normal)
    det.threshold = float(np.quantile(s, 1 - target_fpr))
    return det.threshold


DETECTORS = ["isolation_forest", "lof", "ocsvm", "robust_z"]
