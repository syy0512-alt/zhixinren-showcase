# -*- coding: utf-8 -*-
""" item7: 危机干预全面升级 - 三级响应 / 人工兜底 / 追踪闭环

响应级别：
  L1 = AI 自动介入（即时响应）
  L2 = 咨询师人工接手（15 分钟 SLA）
  L3 = 超管升级 / 外部转介（30 分钟 SLA）

状态机：OPEN → ACKNOWLEDGED → IN_PROGRESS → FOLLOW_UP → RESOLVED → CLOSED

接口：
  GET    /events                      危机事件列表（分页 + 状态/级别/关键字筛选）
  POST   /hook                        外部 webhook 写入（x-api-token 校验）
  PATCH  /events/{id}                 更新事件状态/接手
  POST   /events/{id}/escalate        升级（L1→L2→L3），记录升级原因
  POST   /events/{id}/assign          指派咨询师
  POST   /events/{id}/follow-up       添加回访记录 + 设置下次回访时间
  GET    /stats                        按状态/级别统计
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, Header, Query, Request, Body
from sqlalchemy import or_, func
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..dependencies import get_db, get_current_user, generate_trace_id
from ..schemas.common import ApiResponse
from ..services.notification_service import create_crisis_notifications


router = APIRouter(prefix="", tags=["Crisis"])


# 简单 webhook token
def _webhook_token() -> str:
    return getattr(settings, "CRISIS_WEBHOOK_TOKEN", None) or (getattr(settings, "JWT_SECRET", "") or "")[:16] or "dev-crisis-token"


# SLA 阈值（分钟）：L1=即时 / L2=15 / L3=30
SLA_MINUTES = {"L1": 5, "L2": 15, "L3": 30}


def _serialize_event(e: models.CrisisEvent, db: Session) -> dict:
    """序列化危机事件，附带 SLA 状态与角色信息。"""
    user = db.query(models.User).filter(models.User.id == e.user_id).first() if e.user_id else None
    assignee = db.query(models.User).filter(models.User.id == e.assignee_id).first() if e.assignee_id else None
    counselor = db.query(models.User).filter(models.User.id == e.assigned_counselor_id).first() if e.assigned_counselor_id else None

    # 计算 SLA 状态：未解决时距 triggered_at 是否超期
    sla_status = "ok"
    sla_overdue_minutes = 0
    if e.status not in (models.CrisisStatus.RESOLVED, models.CrisisStatus.CLOSED) and e.triggered_at:
        level_val = e.level.value if hasattr(e.level, "value") else str(e.level or "L1")
        threshold = SLA_MINUTES.get(level_val, 30)
        elapsed = (datetime.utcnow() - e.triggered_at).total_seconds() / 60
        sla_overdue_minutes = max(0, int(elapsed - threshold))
        if elapsed > threshold:
            sla_status = "overdue"
        elif elapsed > threshold * 0.8:
            sla_status = "warning"

    return {
        "id": e.id,
        "user_id": e.user_id,
        "username": user.username if user else None,
        "user_nickname": user.nickname if user else None,
        "session_id": e.session_id,
        "input_text": e.input_text,
        "reason": e.reason,
        "crisis_response": e.crisis_response,
        "status": e.status.value if e.status else None,
        "risk_level": e.risk_level,
        "level": e.level.value if hasattr(e.level, "value") else str(e.level or "L1"),
        "assignee_id": e.assignee_id,
        "assignee_name": assignee.nickname or assignee.username if assignee else None,
        "assigned_counselor_id": e.assigned_counselor_id,
        "counselor_name": counselor.nickname or counselor.username if counselor else None,
        "escalation_reason": e.escalation_reason,
        "escalation_count": e.escalation_count,
        "triggered_at": e.triggered_at.isoformat() if e.triggered_at else None,
        "acknowledged_at": e.acknowledged_at.isoformat() if e.acknowledged_at else None,
        "resolved_at": e.resolved_at.isoformat() if e.resolved_at else None,
        "follow_up_at": e.follow_up_at.isoformat() if e.follow_up_at else None,
        "follow_up_notes": e.follow_up_notes or [],
        "sla_status": sla_status,
        "sla_overdue_minutes": sla_overdue_minutes,
        "timestamp": e.timestamp.isoformat() if e.timestamp else None,
    }


@router.get("/events", response_model=ApiResponse[dict])
def list_events(
    status: Optional[str] = Query(None),
    level: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ item7: 危机事件列表（按 ID 倒序，最新在前）"""
    q = db.query(models.CrisisEvent)
    # t11: 危机干预对心理咨询师全权开放，超管/咨询师可查看所有事件
    if current_user.role not in (models.RoleEnum.SUPER_ADMIN, models.RoleEnum.COUNSELOR):
        q = q.filter(
            or_(
                models.CrisisEvent.user_id == current_user.id,
                models.CrisisEvent.assignee_id == current_user.id,
                models.CrisisEvent.assigned_counselor_id == current_user.id,
            )
        )
    if status:
        try:
            q = q.filter(models.CrisisEvent.status == models.CrisisStatus(status))
        except Exception:
            raise HTTPException(40001, f"非法 status: {status}")
    if level:
        try:
            q = q.filter(models.CrisisEvent.level == models.CrisisLevel(level))
        except Exception:
            raise HTTPException(40001, f"非法 level: {level}")
    if keyword:
        like = f"%{keyword}%"
        q = q.filter(
            or_(
                models.CrisisEvent.input_text.like(like),
                models.CrisisEvent.reason.like(like),
            )
        )
    total = q.count()
    items = (
        q.order_by(models.CrisisEvent.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return ApiResponse(
        data={
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": [_serialize_event(e, db) for e in items],
        },
        trace_id=generate_trace_id(),
    )


@router.post("/hook", response_model=ApiResponse[dict])
async def crisis_hook(
    request: Request,
    x_api_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """ 外部 webhook：校验 x-api-token，写入 crisis_events。"""
    trace_id = generate_trace_id()
    expected = _webhook_token()
    if not expected or not x_api_token:
        raise HTTPException(40101, "缺少鉴权 header: x-api-token")
    if not secrets.compare_digest(str(x_api_token), expected):
        raise HTTPException(40102, "x-api-token 不匹配")

    try:
        payload = await request.json()
    except Exception as e:
        raise HTTPException(40001, f"非法 JSON body: {e}") from e

    if not isinstance(payload, dict):
        raise HTTPException(40001, "body 必须是 JSON 对象")

    user_id = payload.get("user_id")
    session_id = payload.get("session_id")
    input_text = payload.get("input_text") or payload.get("text") or ""
    reason = payload.get("reason") or payload.get("summary") or f"hook@{datetime.now().isoformat()}"
    crisis_response = payload.get("crisis_response") or None
    status_raw = payload.get("status", "OPEN")
    try:
        status_enum = models.CrisisStatus(status_raw)
    except Exception:
        status_enum = models.CrisisStatus.OPEN

    # item7: 风险等级 + 初始响应级别
    risk_level_raw = (payload.get("risk_level") or "HIGH").upper()
    if risk_level_raw not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        risk_level_raw = "HIGH"
    initial_level = models.CrisisLevel.L3 if risk_level_raw == "CRITICAL" else models.CrisisLevel.L1

    event = models.CrisisEvent(
        user_id=int(user_id) if user_id else None,
        session_id=int(session_id) if session_id else None,
        input_text=input_text,
        reason=reason,
        crisis_response=crisis_response,
        status=status_enum,
        risk_level=risk_level_raw,
        level=initial_level,
        triggered_at=datetime.utcnow(),
        timestamp=datetime.utcnow(),
    )
    db.add(event)
    db.commit()
    db.refresh(event)

    # 通知超管/咨询师
    try:
        u = None
        if event.user_id:
            u = db.query(models.User).filter(models.User.id == event.user_id).first()
        nickname = (u.nickname or u.username) if u else "未知"
        create_crisis_notifications(db, event.id, nickname, reason)
    except Exception as _ne:
        print(f"[crisis_hook] notify failed: {_ne}")

    return ApiResponse(data={"id": event.id, "status": event.status.value}, trace_id=trace_id)


@router.patch("/events/{id}", response_model=ApiResponse[dict])
def update_event(
    id: int,
    body: dict = Body(...),
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ item7: 更新危机事件状态/接手。仅超管/咨询师可用。 """
    if current_user.role not in (models.RoleEnum.SUPER_ADMIN, models.RoleEnum.COUNSELOR):
        raise HTTPException(40301, "仅超级管理员/心理咨询师可操作")
    e = db.query(models.CrisisEvent).filter(models.CrisisEvent.id == int(id)).first()
    if not e:
        raise HTTPException(40401, "危机事件不存在")

    new_status = body.get("status")
    if new_status:
        try:
            e.status = models.CrisisStatus(new_status)
        except Exception:
            raise HTTPException(40001, f"非法 status: {new_status}")
        # 时间戳更新
        if e.status == models.CrisisStatus.ACKNOWLEDGED and not e.acknowledged_at:
            e.acknowledged_at = datetime.utcnow()
        elif e.status == models.CrisisStatus.RESOLVED and not e.resolved_at:
            e.resolved_at = datetime.utcnow()
            # 解决后 24h 自动进入跟进
            if not e.follow_up_at:
                e.follow_up_at = datetime.utcnow() + timedelta(hours=24)
                e.status = models.CrisisStatus.FOLLOW_UP

    # 自动接手：当前用户作为 assignee
    if body.get("acknowledge") and not e.assignee_id:
        e.assignee_id = current_user.id
        if not e.acknowledged_at:
            e.acknowledged_at = datetime.utcnow()
        if e.status == models.CrisisStatus.OPEN:
            e.status = models.CrisisStatus.ACKNOWLEDGED

    db.commit()
    db.refresh(e)
    return ApiResponse(data=_serialize_event(e, db), trace_id=generate_trace_id())


@router.post("/events/{id}/escalate", response_model=ApiResponse[dict])
def escalate_event(
    id: int,
    body: dict = Body(...),
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ item7: 升级响应级别（L1→L2→L3）。"""
    if current_user.role not in (models.RoleEnum.SUPER_ADMIN, models.RoleEnum.COUNSELOR):
        raise HTTPException(40301, "仅超级管理员/心理咨询师可操作")
    e = db.query(models.CrisisEvent).filter(models.CrisisEvent.id == int(id)).first()
    if not e:
        raise HTTPException(40401, "危机事件不存在")

    current_level = e.level.value if hasattr(e.level, "value") else str(e.level or "L1")
    next_level_map = {"L1": models.CrisisLevel.L2, "L2": models.CrisisLevel.L3, "L3": models.CrisisLevel.L3}
    if current_level == "L3":
        raise HTTPException(40001, "已是最高响应级别 L3，无法继续升级")
    e.level = next_level_map[current_level]
    e.escalation_count = (e.escalation_count or 0) + 1
    if body.get("reason"):
        # 追加升级原因到 escalation_reason
        prev = (e.escalation_reason or "")
        ts = datetime.utcnow().isoformat()
        e.escalation_reason = f"{prev}\n[{ts}] {body.get('reason')}".strip()
    # 升级到 L2 时自动指派当前操作者为咨询师
    if e.level == models.CrisisLevel.L2 and not e.assigned_counselor_id:
        e.assigned_counselor_id = current_user.id
    # 升级到 L3 时标记超管需要介入（assignee_id 留待超管认领）
    if e.level == models.CrisisLevel.L3 and not e.acknowledged_at:
        e.acknowledged_at = datetime.utcnow()
    db.commit()
    db.refresh(e)
    return ApiResponse(data=_serialize_event(e, db), trace_id=generate_trace_id())


@router.post("/events/{id}/assign", response_model=ApiResponse[dict])
def assign_counselor(
    id: int,
    body: dict = Body(...),
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ item7: 指派/变更咨询师。仅超管可用。 """
    if current_user.role != models.RoleEnum.SUPER_ADMIN:
        raise HTTPException(40301, "仅超级管理员可指派咨询师")
    e = db.query(models.CrisisEvent).filter(models.CrisisEvent.id == int(id)).first()
    if not e:
        raise HTTPException(40401, "危机事件不存在")
    counselor_id = int(body.get("counselor_id") or 0)
    if not counselor_id:
        raise HTTPException(40001, "缺少 counselor_id")
    cu = db.query(models.User).filter(models.User.id == counselor_id, models.User.role == models.RoleEnum.COUNSELOR).first()
    if not cu:
        raise HTTPException(40001, "咨询师不存在")
    e.assigned_counselor_id = counselor_id
    # 指派后自动进入处理中
    if e.status in (models.CrisisStatus.OPEN, models.CrisisStatus.ACKNOWLEDGED):
        e.status = models.CrisisStatus.IN_PROGRESS
    db.commit()
    db.refresh(e)
    return ApiResponse(data=_serialize_event(e, db), trace_id=generate_trace_id())


@router.post("/events/{id}/follow-up", response_model=ApiResponse[dict])
def add_follow_up(
    id: int,
    body: dict = Body(...),
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ item7: 添加回访记录 + 设置下次回访时间。闭环追踪关键。 """
    if current_user.role not in (models.RoleEnum.SUPER_ADMIN, models.RoleEnum.COUNSELOR):
        raise HTTPException(40301, "仅超级管理员/心理咨询师可操作")
    e = db.query(models.CrisisEvent).filter(models.CrisisEvent.id == int(id)).first()
    if not e:
        raise HTTPException(40401, "危机事件不存在")
    note = (body.get("note") or "").strip()
    if not note:
        raise HTTPException(40001, "回访记录不能为空")
    next_hours = int(body.get("next_hours") or 0)
    # 追加到 follow_up_notes（JSON 列表）
    notes = list(e.follow_up_notes or [])
    notes.append({
        "at": datetime.utcnow().isoformat(),
        "by": current_user.id,
        "by_name": current_user.nickname or current_user.username,
        "note": note[:1000],
        "next_hours": next_hours,
    })
    e.follow_up_notes = notes
    if next_hours > 0:
        e.follow_up_at = datetime.utcnow() + timedelta(hours=next_hours)
    # 如果当前是 RESOLVED，回访操作进入 FOLLOW_UP
    if e.status == models.CrisisStatus.RESOLVED:
        e.status = models.CrisisStatus.FOLLOW_UP
    db.commit()
    db.refresh(e)
    return ApiResponse(data=_serialize_event(e, db), trace_id=generate_trace_id())


@router.get("/stats", response_model=ApiResponse[dict])
def crisis_stats(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """ item7: 危机事件按状态/级别统计（超管可见全量）。 """
    if current_user.role != models.RoleEnum.SUPER_ADMIN:
        raise HTTPException(40301, "仅超级管理员可查看统计")
    by_status = (
        db.query(models.CrisisEvent.status, func.count(models.CrisisEvent.id))
        .group_by(models.CrisisEvent.status)
        .all()
    )
    by_level = (
        db.query(models.CrisisEvent.level, func.count(models.CrisisEvent.id))
        .group_by(models.CrisisEvent.level)
        .all()
    )
    by_risk = (
        db.query(models.CrisisEvent.risk_level, func.count(models.CrisisEvent.id))
        .group_by(models.CrisisEvent.risk_level)
        .all()
    )
    sla_overdue = (
        db.query(func.count(models.CrisisEvent.id))
        .filter(
            models.CrisisEvent.status.in_([
                models.CrisisStatus.OPEN,
                models.CrisisStatus.ACKNOWLEDGED,
                models.CrisisStatus.IN_PROGRESS,
                models.CrisisStatus.FOLLOW_UP,
            ]),
            models.CrisisEvent.triggered_at.isnot(None),
            models.CrisisEvent.triggered_at < datetime.utcnow() - timedelta(minutes=30),
        )
        .scalar()
    ) or 0
    return ApiResponse(
        data={
            "by_status": {(s.value if hasattr(s, "value") else str(s)): int(c) for s, c in by_status},
            "by_level": {(l.value if hasattr(l, "value") else str(l)): int(c) for l, c in by_level},
            "by_risk": {(str(r) if r else "UNKNOWN"): int(c) for r, c in by_risk},
            "sla_overdue_count": int(sla_overdue),
        },
        trace_id=generate_trace_id(),
    )
