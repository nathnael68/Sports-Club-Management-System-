from datetime import date, datetime
from pathlib import Path
from statistics import pstdev
from typing import Any

from sqlalchemy.orm import Session

from app.models import Athlete, Attendance, InjuryRecord, PerformanceRecord

ARTIFACT_DIR = Path(__file__).resolve().parent / "artifacts"
ARTIFACT_DIR.mkdir(exist_ok=True)

DATA_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "football_ml_model_ready.csv"
if not DATA_PATH.exists():
    DATA_PATH = Path(__file__).resolve().parent.parent.parent / "docs" / "football_ml_model_ready.csv"

MODEL_INJURY_FEATURES = [
    "daily_training_load",
    "atl",
    "ctl28",
    "acwr",
    "load_spike_ratio",
    "monotony",
    "strain",
    "total_distance_km",
    "top_speed_kmh",
    "high_intensity_running",
    "previous_injury_count",
    "active_injury_severity",
    "recent_rpe",
    "fatigue",
]

MODEL_PERFORMANCE_FEATURES = [
    "ctl28",
    "atl",
    "acwr",
    "total_distance_km",
    "top_speed_kmh",
    "high_intensity_running",
    "vo2max_est",
    "recent_rpe",
    "attendance_rate",
    "active_injury_severity",
    "baseline_fitness",
]

# Retained for backward compatibility
DATASET_INJURY_FEATURES = MODEL_INJURY_FEATURES
DATASET_PERFORMANCE_FEATURES = MODEL_PERFORMANCE_FEATURES
FEATURE_COLUMNS = MODEL_INJURY_FEATURES


def _severity_score(sev: Any) -> float:
    val = sev.value if hasattr(sev, "value") else str(sev or "").lower()
    if "severe" in val:
        return 3.0
    if "moderate" in val:
        return 2.0
    if "minor" in val:
        return 1.0
    return 0.0


def _ewma_loads(loads: list[float]) -> tuple[float, float, float, float]:
    """Compute EWMA acute load (ATL), chronic load (CTL28), ACWR, and latest spike ratio."""
    if not loads:
        return 0.0, 0.0, 1.0, 1.0
    baseline_slice = loads[: max(1, len(loads) // 2)]
    init_base = sum(baseline_slice) / len(baseline_slice)
    atl = init_base
    ctl = init_base
    for val in loads:
        atl = 0.45 * val + 0.55 * atl
        ctl = 0.12 * val + 0.88 * ctl
    ctl_safe = max(ctl, 50.0)
    acwr = atl / ctl_safe
    spike_ratio = loads[-1] / ctl_safe
    return atl, ctl, acwr, spike_ratio


def _compute_window_features(
    perfs_chrono: list[Any],
    injuries: list[Any],
    attendances: list[Any],
    as_of_date: date | None = None,
) -> dict[str, Any]:
    ref_date = as_of_date or date.today()

    # Filter injuries up to ref_date
    relevant_injuries = []
    active_injuries = []
    active_injury_names: list[str] = []
    for inj in injuries:
        occ = getattr(inj, "occurred_on", None)
        if isinstance(occ, datetime):
            occ = occ.date()
        if occ and as_of_date and occ > as_of_date:
            continue
        relevant_injuries.append(inj)
        ret = getattr(inj, "returned_on", None)
        if isinstance(ret, datetime):
            ret = ret.date()
        if ret is None or (as_of_date and ret > as_of_date):
            active_injuries.append(inj)
            itype = getattr(inj, "injury_type", None)
            if itype:
                active_injury_names.append(str(itype))

    injury_count = float(len(relevant_injuries))
    active_sev = max((_severity_score(getattr(i, "severity", None)) for i in active_injuries), default=0.0)

    days_since_last_injury = -1.0
    occ_dates = [
        (i.occurred_on.date() if isinstance(i.occurred_on, datetime) else i.occurred_on)
        for i in relevant_injuries
        if getattr(i, "occurred_on", None) is not None
    ]
    if occ_dates:
        days_since_last_injury = float(max(0, (ref_date - max(occ_dates)).days))

    # Attendance & RPE
    rpes = [float(a.rpe) for a in attendances if getattr(a, "rpe", None) is not None]
    attendance_rate = 1.0
    if attendances:
        present = sum(1 for a in attendances if getattr(a, "status", None) in ("present", "late"))
        attendance_rate = present / len(attendances)

    avg_rpe = (sum(rpes) / len(rpes)) if rpes else 6.0
    recent_rpe = (sum(rpes[-3:]) / len(rpes[-3:])) if rpes else 6.0

    has_telemetry = len(perfs_chrono) > 0
    if not has_telemetry:
        fatigue = min(5.0, max(1.0, recent_rpe * 0.5 + (0.8 if active_sev > 0 else 0.0)))
        readiness = max(1.0, 10.0 - fatigue * 1.6 - active_sev * 1.5)
        base_fit = max(30.0, 62.0 - active_sev * 10.0)
        return {
            "has_telemetry": 0.0,
            "telemetry_count": 0,
            "daily_training_load": 0.0,
            "weekly_load_index": 0.0,
            "atl": 0.0,
            "ctl28": 0.0,
            "acwr": 1.0,
            "load_spike_ratio": 1.0,
            "monotony": 1.0,
            "strain": 0.0,
            "total_distance_km": 0.0,
            "top_speed_kmh": 0.0,
            "top_speed": 0.0,
            "average_running_speed": 0.0,
            "high_intensity_running": 0.0,
            "vo2max_est": 52.0,
            "previous_injury_count": injury_count,
            "active_injury_severity": active_sev,
            "active_injury_type": active_injury_names[0] if active_injury_names else "",
            "recent_rpe": round(recent_rpe, 2),
            "fatigue": round(fatigue, 2),
            "soreness": round(fatigue, 2),
            "stress": 0.5,
            "readiness": round(readiness, 2),
            "sleep_quality": 4.0,
            "sleep_duration_hours": 8.0,
            "baseline_fitness": round(base_fit, 2),
            "avg_training_load": 0.0,
            "avg_fitness_score": round(base_fit, 2),
            "avg_max_heart_rate": 0.0,
            "avg_rpe": round(avg_rpe, 2),
            "attendance_rate": round(attendance_rate, 3),
            "injury_count": injury_count,
            "days_since_last_injury": days_since_last_injury,
        }

    loads = [float(p.training_load) for p in perfs_chrono if p.training_load is not None]
    distances = [float(p.distance_km) for p in perfs_chrono if p.distance_km is not None]
    speeds = [float(p.top_speed_kmh) for p in perfs_chrono if p.top_speed_kmh is not None]
    sprints = [float(p.sprint_count) for p in perfs_chrono if p.sprint_count is not None]
    vo2s = [float(p.vo2max_est) for p in perfs_chrono if p.vo2max_est is not None]
    fit_scores = [float(p.fitness_score) for p in perfs_chrono if p.fitness_score is not None]
    max_hrs = [float(p.max_heart_rate) for p in perfs_chrono if p.max_heart_rate is not None]

    atl, ctl28, acwr, spike_ratio = _ewma_loads(loads)
    latest_load = loads[-1] if loads else 450.0
    avg_load = (sum(loads) / len(loads)) if loads else 450.0

    recent_loads = loads[-7:] if len(loads) >= 2 else loads
    std_load = pstdev(recent_loads) if len(recent_loads) > 1 else 60.0
    monotony = min(3.5, max(0.6, (sum(recent_loads) / len(recent_loads)) / max(std_load, 45.0))) if recent_loads else 1.2
    strain = atl * monotony * 3.5

    recent_dist = (sum(distances[-3:]) / len(distances[-3:])) if distances else 5.5
    recent_speed_kmh = (sum(speeds[-3:]) / len(speeds[-3:])) if speeds else 28.5
    recent_sprints = (sum(sprints[-3:]) / len(sprints[-3:])) if sprints else max(12.0, recent_dist * 3.2)
    high_intensity_running = recent_sprints * 0.25
    avg_max_hr = (sum(max_hrs) / len(max_hrs)) if max_hrs else 182.0

    # Estimate VO2max if not explicitly logged
    if vo2s:
        vo2max_est = sum(vo2s[-3:]) / len(vo2s[-3:])
    else:
        vo2max_est = min(68.0, max(46.0, 48.0 + recent_dist * 1.1 + (recent_speed_kmh - 26.0) * 0.6))

    # Derive physiological baseline fitness from recorded scores + live physical output
    computed_phys_fitness = (
        42.0
        + min(18.0, ctl28 / 32.0)
        + min(14.0, recent_dist * 1.45)
        + min(12.0, max(0.0, (recent_speed_kmh - 22.0) * 1.05))
        + min(10.0, max(0.0, (vo2max_est - 48.0) * 0.75))
        + (attendance_rate * 5.0)
    )
    if fit_scores:
        # Blend historical recorded fitness with latest physical telemetry so new logs move the needle
        baseline_fitness = 0.55 * fit_scores[-1] + 0.45 * computed_phys_fitness
    else:
        baseline_fitness = computed_phys_fitness

    fatigue = min(5.0, max(1.0, (recent_rpe / 2.2) + max(0.0, (acwr - 1.1) * 1.8)))
    readiness = min(10.0, max(1.0, 10.5 - fatigue * 1.4 - active_sev * 1.5))
    weekly_load_index = min(1.0, max(0.0, (atl * 4.0) / 3200.0))

    return {
        "has_telemetry": 1.0,
        "telemetry_count": len(perfs_chrono),
        "daily_training_load": round(latest_load, 2),
        "weekly_load_index": round(weekly_load_index, 3),
        "atl": round(atl, 2),
        "ctl28": round(ctl28, 2),
        "acwr": round(acwr, 3),
        "load_spike_ratio": round(spike_ratio, 3),
        "monotony": round(monotony, 3),
        "strain": round(strain, 2),
        "total_distance_km": round(recent_dist, 2),
        "top_speed_kmh": round(recent_speed_kmh, 2),
        "top_speed": round(recent_speed_kmh / 3.6, 2),
        "average_running_speed": round(recent_dist / 1.5, 2),
        "high_intensity_running": round(high_intensity_running, 2),
        "vo2max_est": round(vo2max_est, 2),
        "previous_injury_count": injury_count,
        "active_injury_severity": active_sev,
        "active_injury_type": active_injury_names[0] if active_injury_names else "",
        "recent_rpe": round(recent_rpe, 2),
        "fatigue": round(fatigue, 2),
        "soreness": round(fatigue, 2),
        "stress": 0.5,
        "readiness": round(readiness, 2),
        "sleep_quality": 4.0,
        "sleep_duration_hours": 8.0,
        "baseline_fitness": round(min(98.0, max(30.0, baseline_fitness)), 2),
        "avg_training_load": round(avg_load, 2),
        "avg_fitness_score": round(sum(fit_scores) / len(fit_scores) if fit_scores else baseline_fitness, 2),
        "avg_max_heart_rate": round(avg_max_hr, 2),
        "avg_rpe": round(avg_rpe, 2),
        "attendance_rate": round(attendance_rate, 3),
        "injury_count": injury_count,
        "days_since_last_injury": days_since_last_injury,
    }


def build_features(db: Session, athlete_id: int) -> dict[str, Any]:
    perfs = (
        db.query(PerformanceRecord)
        .filter(PerformanceRecord.athlete_id == athlete_id)
        .order_by(PerformanceRecord.recorded_at.asc(), PerformanceRecord.id.asc())
        .all()
    )
    injuries = db.query(InjuryRecord).filter(InjuryRecord.athlete_id == athlete_id).all()
    attendances = (
        db.query(Attendance)
        .filter(Attendance.athlete_id == athlete_id)
        .order_by(Attendance.id.asc())
        .all()
    )
    return _compute_window_features(perfs, injuries, attendances)


def _clinical_injury_label(row: dict[str, float]) -> int:
    """Sports-science risk ground truth for unlabeled/historical windows when combining datasets."""
    risk_score = 0.0
    acwr = row["acwr"]
    spike = row["load_spike_ratio"]
    atl = row["atl"]
    rpe = row["recent_rpe"]
    prev_inj = row["previous_injury_count"]
    active_sev = row["active_injury_severity"]

    if active_sev >= 2.0:
        return 1
    if active_sev >= 1.0:
        risk_score += 0.32
    if acwr >= 1.40:
        risk_score += 0.52
    elif acwr >= 1.24:
        risk_score += 0.36
    elif acwr >= 1.15:
        risk_score += 0.22

    if spike >= 1.40:
        risk_score += 0.24
    elif spike >= 1.22:
        risk_score += 0.14

    if atl >= 680:
        risk_score += 0.24
    elif atl >= 620:
        risk_score += 0.14

    if rpe >= 8.5:
        risk_score += 0.24
    elif rpe >= 7.8:
        risk_score += 0.14

    if prev_inj >= 2:
        risk_score += 0.25
    elif prev_inj >= 1 and active_sev == 0.0:
        risk_score += 0.14

    return 1 if risk_score >= 0.56 else 0


def _clinical_readiness_target(row: dict[str, float]) -> float:
    base = row["baseline_fitness"]
    acwr = row["acwr"]
    active_sev = row["active_injury_severity"]
    rpe = row["recent_rpe"]

    # Penalize overtraining spikes, detraining, high RPE fatigue, and active injuries
    acwr_penalty = 0.0
    if acwr > 1.25:
        acwr_penalty = (acwr - 1.25) * 26.0
    elif acwr < 0.75 and row["atl"] > 0:
        acwr_penalty = (0.75 - acwr) * 15.0

    injury_penalty = active_sev * 11.5
    fatigue_penalty = max(0.0, (rpe - 7.5) * 2.8)

    target = base - acwr_penalty - injury_penalty - fatigue_penalty
    return float(min(97.0, max(25.0, target)))


def build_training_datasets(db: Session):
    """Combine cleaned external football dataset with live club SQLite athlete windows."""
    import pandas as pd

    club_rows: list[dict[str, float]] = []
    club_inj_labels: list[int] = []
    club_perf_targets: list[float] = []
    club_weights: list[float] = []

    athletes = db.query(Athlete).all()
    for ath in athletes:
        perfs = (
            db.query(PerformanceRecord)
            .filter(PerformanceRecord.athlete_id == ath.id)
            .order_by(PerformanceRecord.recorded_at.asc(), PerformanceRecord.id.asc())
            .all()
        )
        injuries = db.query(InjuryRecord).filter(InjuryRecord.athlete_id == ath.id).all()
        attendances = (
            db.query(Attendance)
            .filter(Attendance.athlete_id == ath.id)
            .order_by(Attendance.id.asc())
            .all()
        )

        if not perfs:
            # Include injured or newly registered athlete snapshot
            snap = _compute_window_features([], injuries, attendances)
            club_rows.append(snap)
            club_inj_labels.append(_clinical_injury_label(snap))
            club_perf_targets.append(_clinical_readiness_target(snap))
            club_weights.append(6.0)
            continue

        # Generate rolling historical snapshots across each athlete's sessions
        start_idx = max(1, min(3, len(perfs)))
        for end_idx in range(start_idx, len(perfs) + 1):
            sub_perfs = perfs[:end_idx]
            att_slice = attendances[:end_idx] if attendances else []
            snap_date = getattr(sub_perfs[-1], "recorded_at", None)
            snap = _compute_window_features(sub_perfs, injuries, att_slice, as_of_date=snap_date)

            # Check if an actual InjuryRecord occurred within 14 days after snap_date
            injured_soon = False
            if snap_date:
                for inj in injuries:
                    occ = getattr(inj, "occurred_on", None)
                    if occ and 0 <= (occ - snap_date).days <= 14:
                        injured_soon = True
                        break

            y_inj = 1 if injured_soon else _clinical_injury_label(snap)
            y_perf = _clinical_readiness_target(snap)

            # Weight club data meaningfully without overfitting single leaf nodes
            w = 3.0 if end_idx == len(perfs) else 1.5
            club_rows.append(snap)
            club_inj_labels.append(y_inj)
            club_perf_targets.append(y_perf)
            club_weights.append(w)

    csv_rows: list[dict[str, float]] = []
    csv_inj_labels: list[int] = []
    csv_perf_targets: list[float] = []
    csv_weights: list[float] = []

    if DATA_PATH.exists():
        raw_df = pd.read_csv(DATA_PATH)
        # Keep only rows with real non-zero acute & chronic workload telemetry
        valid_df = raw_df[(raw_df["atl"] > 50) & (raw_df["ctl28"] > 50)].copy()
        if len(valid_df) > 2500:
            valid_df = valid_df.sample(n=2500, random_state=42)

        for _, r in valid_df.iterrows():
            atl_v = float(r["atl"])
            ctl_v = float(r["ctl28"])
            daily_v = float(r["daily_training_load"])
            true_acwr = atl_v / max(ctl_v, 50.0)
            spike_v = daily_v / max(ctl_v, 50.0)
            dist_v = float(r["total_distance_km"])
            speed_kmh = float(r["top_speed"]) * 3.6  # CSV top_speed is in m/s
            hir_v = float(r["high_intensity_running"])
            prev_inj_v = float(r["previous_injury_count"])
            fat_v = float(r["fatigue"])
            rpe_est = min(10.0, max(3.0, fat_v * 1.85))
            vo2_est = min(66.0, max(47.0, 48.0 + dist_v * 1.2 + (speed_kmh - 24.0) * 0.5))

            base_fit = (
                42.0
                + min(18.0, ctl_v / 32.0)
                + min(14.0, dist_v * 1.45)
                + min(12.0, max(0.0, (speed_kmh - 22.0) * 1.05))
                + min(10.0, max(0.0, (vo2_est - 48.0) * 0.75))
                + 4.5
            )
            row_dict = {
                "daily_training_load": daily_v,
                "atl": atl_v,
                "ctl28": ctl_v,
                "acwr": true_acwr,
                "load_spike_ratio": spike_v,
                "monotony": min(3.5, max(0.6, float(r["monotony"]))),
                "strain": float(r["strain"]),
                "total_distance_km": dist_v,
                "top_speed_kmh": speed_kmh,
                "high_intensity_running": hir_v,
                "vo2max_est": vo2_est,
                "previous_injury_count": min(6.0, prev_inj_v),
                "active_injury_severity": 0.0,
                "recent_rpe": rpe_est,
                "fatigue": fat_v,
                "attendance_rate": 0.95,
                "baseline_fitness": min(96.0, max(35.0, base_fit)),
            }
            raw_label = int(r["injury_label"])
            y_i = 1 if (raw_label == 1 or _clinical_injury_label(row_dict) == 1) else 0
            y_p = _clinical_readiness_target(row_dict)

            csv_rows.append(row_dict)
            csv_inj_labels.append(y_i)
            csv_perf_targets.append(y_p)
            csv_weights.append(1.0)

    all_rows = club_rows + csv_rows
    df_all = pd.DataFrame(all_rows)
    y_inj_series = pd.Series(club_inj_labels + csv_inj_labels, name="injury_label")
    y_perf_series = pd.Series(club_perf_targets + csv_perf_targets, name="readiness_target")
    weights_series = pd.Series(club_weights + csv_weights, name="sample_weight")

    meta = {
        "total_samples": len(df_all),
        "club_db_samples": len(club_rows),
        "csv_samples": len(csv_rows),
    }
    return df_all, y_inj_series, y_perf_series, weights_series, meta
