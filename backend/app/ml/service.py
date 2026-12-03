import json
from pathlib import Path
from typing import Any

import joblib
from sqlalchemy.orm import Session

from app.ml import features as feat
from app.models import MLModel

ARTIFACT_DIR = feat.ARTIFACT_DIR
_BUNDLE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _artifact_path(name: str, version: str) -> Path:
    return ARTIFACT_DIR / f"{name}_{version}.joblib"


def _next_version(db: Session, model_type: str) -> str:
    latest = (
        db.query(MLModel)
        .filter(MLModel.model_type == model_type)
        .order_by(MLModel.id.desc())
        .first()
    )
    if not latest or not latest.version:
        return "1.1.0"
    parts = str(latest.version).split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 1
        patch = int(parts[2]) + 1 if len(parts) > 2 else 1
        if major == 1 and minor == 0:
            return "1.1.0"
        return f"{major}.{minor}.{patch}"
    except ValueError:
        return "1.1.0"


def _load_bundle(artifact_path: str) -> dict[str, Any]:
    p = Path(artifact_path)
    mtime = p.stat().st_mtime
    cached = _BUNDLE_CACHE.get(artifact_path)
    if cached and cached[0] == mtime:
        return cached[1]
    bundle = joblib.load(p)
    _BUNDLE_CACHE[artifact_path] = (mtime, bundle)
    return bundle


def train_injury_model(db: Session, version: str | None = None):
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import accuracy_score, roc_auc_score
    from sklearn.model_selection import train_test_split
    from sklearn.preprocessing import StandardScaler

    ver = version or _next_version(db, "injury")
    df_all, y_inj, _, sample_weights, meta = feat.build_training_datasets(db)
    if len(df_all) < 10 or y_inj.nunique() < 2:
        return {
            "status": "skipped",
            "reason": "insufficient class diversity for training",
            "samples": len(df_all),
        }

    X = df_all[feat.MODEL_INJURY_FEATURES].fillna(0.0)
    X_train, X_test, y_train, y_test, w_train, _ = train_test_split(
        X, y_inj, sample_weights, test_size=0.2, random_state=42, stratify=y_inj
    )

    scaler = StandardScaler().fit(X_train)
    X_train_scaled = scaler.transform(X_train)
    X_test_scaled = scaler.transform(X_test)

    clf = RandomForestClassifier(
        n_estimators=160,
        max_depth=6,
        min_samples_leaf=10,
        random_state=42,
    )
    clf.fit(X_train_scaled, y_train, sample_weight=w_train)

    y_pred_proba = clf.predict_proba(X_test_scaled)[:, 1]
    y_pred = clf.predict(X_test_scaled)
    auc = float(roc_auc_score(y_test, y_pred_proba))
    acc = float(accuracy_score(y_test, y_pred))

    path = _artifact_path("injury", ver)
    joblib.dump(
        {
            "model": clf,
            "scaler": scaler,
            "features": feat.MODEL_INJURY_FEATURES,
            "pipeline_version": 2,
        },
        path,
    )
    _BUNDLE_CACHE.pop(str(path), None)

    importances = {
        col: round(float(imp), 4)
        for col, imp in zip(feat.MODEL_INJURY_FEATURES, clf.feature_importances_)
    }
    metrics = {
        "samples": meta["total_samples"],
        "club_db_samples": meta["club_db_samples"],
        "csv_samples": meta["csv_samples"],
        "train_samples": len(X_train),
        "test_samples": len(X_test),
        "roc_auc": round(auc, 4),
        "accuracy": round(acc, 4),
        "positive_rate": round(float(y_inj.mean()), 4),
        "features": feat.MODEL_INJURY_FEATURES,
        "top_drivers": dict(sorted(importances.items(), key=lambda kv: kv[1], reverse=True)[:5]),
    }
    _record_model(db, "injury-risk-rf", "injury", ver, metrics, str(path))
    return {
        "status": "trained",
        "version": ver,
        "samples": meta["total_samples"],
        "club_db_samples": meta["club_db_samples"],
        "roc_auc": round(auc, 4),
        "accuracy": round(acc, 4),
        "artifact": str(path),
    }


def train_performance_model(db: Session, version: str | None = None):
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
    from sklearn.model_selection import train_test_split
    from sklearn.preprocessing import StandardScaler

    ver = version or _next_version(db, "performance")
    df_all, _, y_perf, sample_weights, meta = feat.build_training_datasets(db)
    if len(df_all) < 10:
        return {
            "status": "skipped",
            "reason": "insufficient samples for training",
            "samples": len(df_all),
        }

    X = df_all[feat.MODEL_PERFORMANCE_FEATURES].fillna(0.0)
    X_train, X_test, y_train, y_test, w_train, _ = train_test_split(
        X, y_perf, sample_weights, test_size=0.2, random_state=42
    )

    scaler = StandardScaler().fit(X_train)
    X_train_scaled = scaler.transform(X_train)
    X_test_scaled = scaler.transform(X_test)

    reg = GradientBoostingRegressor(
        n_estimators=140,
        max_depth=4,
        learning_rate=0.06,
        random_state=42,
    )
    reg.fit(X_train_scaled, y_train, sample_weight=w_train)

    y_pred = reg.predict(X_test_scaled)
    r2 = float(r2_score(y_test, y_pred))
    mse = float(mean_squared_error(y_test, y_pred))
    mae = float(mean_absolute_error(y_test, y_pred))

    path = _artifact_path("performance", ver)
    joblib.dump(
        {
            "model": reg,
            "scaler": scaler,
            "features": feat.MODEL_PERFORMANCE_FEATURES,
            "pipeline_version": 2,
        },
        path,
    )
    _BUNDLE_CACHE.pop(str(path), None)

    metrics = {
        "samples": meta["total_samples"],
        "club_db_samples": meta["club_db_samples"],
        "csv_samples": meta["csv_samples"],
        "train_samples": len(X_train),
        "test_samples": len(X_test),
        "r2_score": round(r2, 4),
        "mse": round(mse, 4),
        "mae": round(mae, 4),
        "features": feat.MODEL_PERFORMANCE_FEATURES,
    }
    _record_model(db, "readiness-gbr", "performance", ver, metrics, str(path))
    return {
        "status": "trained",
        "version": ver,
        "samples": meta["total_samples"],
        "club_db_samples": meta["club_db_samples"],
        "r2_score": round(r2, 4),
        "mae": round(mae, 4),
        "artifact": str(path),
    }


def _ensure_v2_model(db: Session, model_type: str) -> MLModel | None:
    latest = (
        db.query(MLModel)
        .filter(MLModel.model_type == model_type)
        .order_by(MLModel.id.desc())
        .first()
    )
    if latest and latest.artifact_path and Path(latest.artifact_path).exists():
        try:
            bundle = _load_bundle(latest.artifact_path)
            if bundle.get("pipeline_version") == 2:
                return latest
        except Exception:
            pass

    # Automatically upgrade legacy v1 artifact to v2 hybrid DB+CSV pipeline
    if model_type == "injury":
        train_injury_model(db)
    else:
        train_performance_model(db)

    return (
        db.query(MLModel)
        .filter(MLModel.model_type == model_type)
        .order_by(MLModel.id.desc())
        .first()
    )


def predict_injury_risk(db: Session, athlete_id: int):
    import pandas as pd

    feats = feat.build_features(db, athlete_id)
    active_sev = float(feats.get("active_injury_severity", 0.0))
    has_tel = bool(feats.get("has_telemetry", 0.0) > 0.5)

    # Unassessed new athlete with zero telemetry and zero injuries
    if not has_tel and active_sev == 0.0 and float(feats.get("previous_injury_count", 0.0)) == 0.0:
        latest = _ensure_v2_model(db, "injury")
        return {
            "athlete_id": athlete_id,
            "injury_risk_probability": 0.12,
            "risk_level": "low",
            "model_version": latest.version if latest else "1.1.0",
            "has_telemetry": False,
            "features": feats,
        }

    latest = _ensure_v2_model(db, "injury")
    if not latest:
        return _heuristic_injury_risk(db, athlete_id, feats=feats)

    try:
        bundle = _load_bundle(latest.artifact_path)
        feature_cols = bundle.get("features", feat.MODEL_INJURY_FEATURES)
        X_df = pd.DataFrame([{c: float(feats.get(c, 0.0)) for c in feature_cols}])
        proba = bundle["model"].predict_proba(bundle["scaler"].transform(X_df))[0]
        ml_risk = float(proba[1]) if len(proba) > 1 else float(proba[0])

        # Blend ML classifier probability with continuous physiological load-risk index
        acwr = float(feats.get("acwr", 1.0))
        atl = float(feats.get("atl", 0.0))
        rpe = float(feats.get("recent_rpe", 6.0))
        prev_inj = float(feats.get("previous_injury_count", 0.0))

        phys_index = (
            0.06
            + max(0.0, (acwr - 0.95) * 0.75)
            + max(0.0, (atl - 480.0) / 1100.0)
            + max(0.0, (rpe - 6.0) * 0.055)
            + min(0.22, prev_inj * 0.09)
            + (0.28 if active_sev == 1.0 else 0.0)
        )
        blended = 0.60 * ml_risk + 0.40 * min(0.95, phys_index)

        # Clinical floor for active un-cleared injuries so medical reality is never masked
        if active_sev >= 3.0:
            risk = max(blended, 0.92)
        elif active_sev >= 2.0:
            risk = max(blended, 0.78)
        elif active_sev >= 1.0:
            risk = min(0.62, max(blended, 0.44))
        else:
            risk = blended

        risk = min(0.97, max(0.05, risk))
        return {
            "athlete_id": athlete_id,
            "injury_risk_probability": round(risk, 3),
            "risk_level": _risk_level(risk),
            "model_version": latest.version,
            "has_telemetry": has_tel,
            "features": feats,
        }
    except Exception:
        return _heuristic_injury_risk(db, athlete_id, feats=feats)


def predict_performance(db: Session, athlete_id: int):
    import pandas as pd

    feats = feat.build_features(db, athlete_id)
    active_sev = float(feats.get("active_injury_severity", 0.0))
    has_tel = bool(feats.get("has_telemetry", 0.0) > 0.5)

    if not has_tel and active_sev == 0.0:
        latest = _ensure_v2_model(db, "performance")
        return {
            "athlete_id": athlete_id,
            "predicted_fitness_score": 62.0,
            "model_version": latest.version if latest else "1.1.0",
            "has_telemetry": False,
            "features": feats,
        }

    latest = _ensure_v2_model(db, "performance")
    if not latest:
        return _heuristic_performance(db, athlete_id, feats=feats)

    try:
        bundle = _load_bundle(latest.artifact_path)
        feature_cols = bundle.get("features", feat.MODEL_PERFORMANCE_FEATURES)
        X_df = pd.DataFrame([{c: float(feats.get(c, 0.0)) for c in feature_cols}])
        pred = float(bundle["model"].predict(bundle["scaler"].transform(X_df))[0])
        if active_sev >= 3.0:
            pred = min(pred, 36.0)
        elif active_sev >= 2.0:
            pred = min(pred, 64.0)
        pred = max(25.0, min(98.0, pred))
        return {
            "athlete_id": athlete_id,
            "predicted_fitness_score": round(pred, 1),
            "model_version": latest.version,
            "has_telemetry": has_tel,
            "features": feats,
        }
    except Exception:
        return _heuristic_performance(db, athlete_id, feats=feats)


def recommendations(db: Session, athlete_id: int):
    injury = predict_injury_risk(db, athlete_id)
    perf = predict_performance(db, athlete_id)
    feats = injury.get("features", {})
    recs: list[str] = []

    active_sev = float(feats.get("active_injury_severity", 0.0))
    active_type = feats.get("active_injury_type", "")
    has_tel = bool(feats.get("has_telemetry", 0.0) > 0.5)
    acwr = float(feats.get("acwr", 1.0))
    atl = float(feats.get("atl", 0.0))
    rpe = float(feats.get("recent_rpe", 6.0))
    att_rate = float(feats.get("attendance_rate", 1.0))

    if active_sev >= 3.0:
        label = f" ({active_type})" if active_type else ""
        recs.append(
            f"Active SEVERE injury{label} — withhold from squad training until medical Return-to-Play clearance."
        )
    elif active_sev >= 2.0:
        label = f" ({active_type})" if active_type else ""
        recs.append(
            f"Active moderate injury{label} with ACWR {acwr:.2f} — restrict high-speed running and prioritize rehab."
        )
    elif active_sev >= 1.0:
        label = f" ({active_type})" if active_type else ""
        recs.append(
            f"Minor active complaint{label} — monitor soreness closely and cap sprint volume."
        )

    if not has_tel and active_sev == 0.0:
        recs.append(
            "No GPS telemetry logged yet — record match/training GPS metrics to compute individualized ACWR."
        )
    else:
        if acwr >= 1.30:
            recs.append(
                f"Acute workload spike detected (ACWR {acwr:.2f}, ATL {atl:.0f} AU) — taper next microcycle by 20–25%."
            )
        elif acwr >= 1.18 and rpe >= 8.0:
            recs.append(
                f"Elevated exertion & load trend (ACWR {acwr:.2f}, RPE {rpe:.1f}/10) — schedule active recovery."
            )
        elif has_tel and acwr < 0.78:
            recs.append(
                f"Under-loaded relative to baseline (ACWR {acwr:.2f}) — progressively build conditioning volume."
            )

        if rpe >= 8.5 and active_sev < 2.0:
            recs.append(
                f"Recent perceived exertion is high ({rpe:.1f}/10) — prioritize sleep, hydration, and neuromuscular recovery."
            )
        if att_rate < 0.8:
            recs.append("Attendance is below 80% — consistent session participation needed to stabilize chronic load.")

    if not recs:
        recs.append(
            f"Optimal workload balance (ACWR {acwr:.2f}, Readiness {perf.get('predicted_fitness_score', 80):.1f}/100) — cleared for full tactical intensity."
        )

    return {
        "athlete_id": athlete_id,
        "injury_risk": injury.get("risk_level"),
        "predicted_fitness": perf.get("predicted_fitness_score"),
        "recommendations": recs,
    }


def _risk_level(risk: float) -> str:
    if risk >= 0.65:
        return "high"
    if risk >= 0.35:
        return "moderate"
    return "low"


def _heuristic_injury_risk(db: Session, athlete_id: int, feats: dict[str, Any] | None = None):
    f = feats or feat.build_features(db, athlete_id)
    score = 0.12
    active_sev = float(f.get("active_injury_severity", 0.0))
    if active_sev >= 3.0:
        score = 0.92
    elif active_sev >= 2.0:
        score = 0.75
    elif active_sev >= 1.0:
        score += 0.32

    acwr = float(f.get("acwr", 1.0))
    if acwr >= 1.35:
        score += 0.35
    elif acwr >= 1.20:
        score += 0.20

    if float(f.get("recent_rpe", 6.0)) >= 8.5:
        score += 0.18
    if float(f.get("previous_injury_count", 0.0)) >= 1 and active_sev == 0.0:
        score += 0.15

    score = min(score, 0.98)
    return {
        "athlete_id": athlete_id,
        "injury_risk_probability": round(score, 3),
        "risk_level": _risk_level(score),
        "model_version": "heuristic",
        "has_telemetry": bool(f.get("has_telemetry", 0.0) > 0.5),
        "features": f,
    }


def _heuristic_performance(db: Session, athlete_id: int, feats: dict[str, Any] | None = None):
    f = feats or feat.build_features(db, athlete_id)
    score = float(f.get("baseline_fitness", 62.0))
    return {
        "athlete_id": athlete_id,
        "predicted_fitness_score": round(score, 1),
        "model_version": "heuristic",
        "has_telemetry": bool(f.get("has_telemetry", 0.0) > 0.5),
        "features": f,
    }


def _record_model(db, name, model_type, version, metrics, path):
    record = MLModel(
        name=name,
        model_type=model_type,
        version=version,
        metrics=json.dumps(metrics),
        artifact_path=path,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record
