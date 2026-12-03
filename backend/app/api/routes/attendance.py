from typing import cast
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.api.crud_utils import register_crud
from app.core.roles import has_permission
from app.db.base import get_db
from app.models import Athlete, Attendance, User
from app.schemas import AttendanceCreate, AttendanceOut, AttendanceUpdate

router = APIRouter(prefix="/attendance", tags=["attendance"])


@router.post("", response_model=AttendanceOut)
def mark_attendance(
    payload: AttendanceCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_role: str = getattr(current_user.role, "value", str(current_user.role))
    can_write_any = has_permission(user_role, "attendance:write")
    can_write_self = has_permission(user_role, "attendance:write:self")

    if not can_write_any and not can_write_self:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission 'attendance:write' required",
        )

    is_self_only = not can_write_any and can_write_self
    if is_self_only:
        own_athlete = db.query(Athlete).filter(Athlete.user_id == current_user.id).first()
        if not own_athlete or payload.athlete_id != cast(int, own_athlete.id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Athletes can only submit attendance or RPE for their own profile",
            )

    existing = db.query(Attendance).filter(
        Attendance.athlete_id == payload.athlete_id,
        Attendance.session_id == payload.session_id,
    ).first()
    if existing:
        # Coaches/staff/admins can update status & minutes_late; athletes only update their own RPE
        if not is_self_only:
            setattr(existing, "status", payload.status)
            if payload.minutes_late is not None:
                setattr(existing, "minutes_late", payload.minutes_late)
        if payload.rpe is not None:
            setattr(existing, "rpe", payload.rpe)
        db.commit()
        db.refresh(existing)
        return existing

    att = Attendance(**payload.model_dump())
    db.add(att)
    db.commit()
    db.refresh(att)
    return att


@router.get("", response_model=list[AttendanceOut])
def list_attendance(
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("attendance:read")),
    session_id: int | None = None,
):
    q = db.query(Attendance)
    if session_id:
        q = q.filter(Attendance.session_id == session_id)
    return q.all()


register_crud(router, Attendance, AttendanceOut, AttendanceUpdate, "attendance")
