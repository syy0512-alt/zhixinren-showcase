# -*- coding: utf-8 -*-
"""档案生成路由：根据用户多源数据生成心理档案（后台任务模式，支持用户切换界面）"""
from __future__ import annotations

import json
import asyncio
from typing import List, Dict, Any, Optional
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field

from .. import models
from ..models.chat import SessionType
from ..dependencies import get_db, get_current_user, require_roles, generate_trace_id
from ..schemas.common import ApiResponse
from ..services import privacy_crypto as pc
from ..config import settings
from ..database import SessionLocal

router = APIRouter(prefix="", tags=["ArchiveGenerate"])

# ============================================================================
# Redis 任务存储（替代内存字典，容器重启后任务不丢失）
# ============================================================================
_redis_client = None
_redis_init_tried = False
_TASK_TTL = 600  # 10 分钟过期


def _get_redis():
    """懒加载 Redis 连接，失败时返回 None"""
    global _redis_client, _redis_init_tried
    if _redis_init_tried:
        return _redis_client
    _redis_init_tried = True
    try:
        import redis as redis_lib
        _redis_client = redis_lib.Redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            socket_timeout=1.5,
            socket_connect_timeout=1.5,
        )
        _redis_client.ping()
        print(f"[archive_generate] Redis connected: {settings.REDIS_URL}")
    except Exception as e:
        _redis_client = None
        print(f"[archive_generate] Redis unavailable, tasks will use memory fallback: {e}")
    return _redis_client


def _task_key(task_id: str) -> str:
    return f"zxr:archive_task:{task_id}"


def _save_task(task_id: str, task_data: Dict[str, Any]):
    """保存任务状态到 Redis"""
    r = _get_redis()
    if r is not None:
        try:
            r.setex(_task_key(task_id), _TASK_TTL, json.dumps(task_data, ensure_ascii=False, default=str))
            return
        except Exception as e:
            print(f"[archive_generate] redis save failed: {e}")
    # Redis 不可用时退化为内存字典
    _archive_tasks[task_id] = task_data


def _load_task(task_id: str) -> Optional[Dict[str, Any]]:
    """从 Redis 加载任务状态"""
    r = _get_redis()
    if r is not None:
        try:
            raw = r.get(_task_key(task_id))
            if raw:
                return json.loads(raw)
        except Exception as e:
            print(f"[archive_generate] redis load failed: {e}")
    # Redis 不可用时从内存字典读取
    return _archive_tasks.get(task_id)


def _update_task_field(task_id: str, field: str, value: Any):
    """更新任务的某个字段"""
    task = _load_task(task_id)
    if task is None:
        return
    task[field] = value
    _save_task(task_id, task)


# 内存字典作为 Redis 不可用时的降级方案
_archive_tasks: Dict[str, Dict[str, Any]] = {}


class ArchiveGenerateRequest(BaseModel):
    user_id: int = Field(..., description="目标用户ID")
    data_sources: List[str] = Field(
        default=["ai_chat", "human_chat", "knowledge_query", "user_profile", "mbti_result"],
        description="数据来源：ai_chat / human_chat / knowledge_query / user_profile / mbti_result",
    )


def _role_str(m) -> str:
    r = getattr(m, "role", None)
    if r is None:
        return "?"
    return r.value if hasattr(r, "value") else str(r)


def _collect_user_data(db: Session, user_id: int, data_sources: List[str]) -> Dict[str, Any]:
    collected: Dict[str, Any] = {}
    print(f"[archive_generate] _collect_user_data start: user_id={user_id}, data_sources={data_sources}")

    # 1. 用户基本信息
    if "user_profile" in data_sources:
        user = db.query(models.User).filter(models.User.id == user_id).first()
        if user:
            collected["user_profile"] = {
                "id": user.id,
                "username": user.username,
                "nickname": user.nickname,
                "bio": user.bio or "",
                "email": user.email,
                "phone": user.phone,
                "role": user.role.value if hasattr(user.role, "value") else str(user.role),
                "org_type": user.org_type,
                "org_name": user.org_name,
                "created_at": user.created_at.isoformat() if user.created_at else None,
            }
            print(f"[archive_generate] user_profile collected: username={user.username}")

    # 2. AI咨询对话记录
    if "ai_chat" in data_sources:
        # 查询所有会话（不限制类型，便于调试）
        all_sessions_count = db.query(models.Session).filter(models.Session.user_id == user_id).count()
        print(f"[archive_generate] Total sessions for user {user_id}: {all_sessions_count}")
        
        ai_sessions = (
            db.query(models.Session)
            .filter(models.Session.user_id == user_id, models.Session.session_type == SessionType.AI)
            .order_by(models.Session.created_at.desc())
            .limit(20)
            .all()
        )
        print(f"[archive_generate] AI sessions found: {len(ai_sessions)}")
        ai_chats = []
        for sess in ai_sessions:
            messages = (
                db.query(models.Message)
                .filter(models.Message.session_id == sess.id)
                .order_by(models.Message.created_at.asc())
                .all()
            )
            print(f"[archive_generate] AI session {sess.id}: {len(messages)} messages")
            ai_chats.append({
                "session_id": sess.id,
                "title": sess.title,
                "created_at": sess.created_at.isoformat() if sess.created_at else None,
                "messages": [
                    {"role": _role_str(m), "content": m.content or "", "created_at": m.created_at.isoformat() if m.created_at else None}
                    for m in messages
                ],
            })
        collected["ai_chat"] = ai_chats
        print(f"[archive_generate] ai_chat collected: {len(ai_chats)} sessions, total messages: {sum(len(c['messages']) for c in ai_chats)}")

    # 3. 人工咨询对话记录
    if "human_chat" in data_sources:
        human_sessions = (
            db.query(models.Session)
            .filter(models.Session.user_id == user_id, models.Session.session_type == SessionType.HUMAN)
            .order_by(models.Session.created_at.desc())
            .limit(20)
            .all()
        )
        print(f"[archive_generate] Human sessions found: {len(human_sessions)}")
        human_chats = []
        for sess in human_sessions:
            messages = (
                db.query(models.Message)
                .filter(models.Message.session_id == sess.id)
                .order_by(models.Message.created_at.asc())
                .all()
            )
            print(f"[archive_generate] Human session {sess.id}: {len(messages)} messages")
            human_chats.append({
                "session_id": sess.id,
                "title": sess.title,
                "counselor_id": sess.counselor_id,
                "created_at": sess.created_at.isoformat() if sess.created_at else None,
                "messages": [
                    {"role": _role_str(m), "content": m.content or "", "sender_id": m.sender_id, "created_at": m.created_at.isoformat() if m.created_at else None}
                    for m in messages
                ],
            })
        collected["human_chat"] = human_chats
        print(f"[archive_generate] human_chat collected: {len(human_chats)} sessions, total messages: {sum(len(c['messages']) for c in human_chats)}")

    # 4. 知识库查询记录
    if "knowledge_query" in data_sources:
        try:
            kb_events = (
                db.query(models.MonitorEvent)
                .filter(models.MonitorEvent.user_id == user_id, models.MonitorEvent.event_type == "kb_retrieval")
                .order_by(models.MonitorEvent.created_at.desc())
                .limit(30)
                .all()
            )
            collected["knowledge_query"] = [
                {"query": e.query_text, "hits": e.kb_hits, "created_at": e.created_at.isoformat() if e.created_at else None}
                for e in kb_events if e.query_text
            ]
        except Exception as e:
            print(f"[archive_generate] load kb queries failed: {e}")
            collected["knowledge_query"] = []

    # 5. MBTI / 测评结果
    if "mbti_result" in data_sources:
        try:
            mbti_profile = (
                db.query(models.MbtiProfile)
                .filter(models.MbtiProfile.user_id == user_id)
                .order_by(models.MbtiProfile.created_at.desc())
                .first()
            )
            collected["mbti_result"] = {
                "code": mbti_profile.code,
                "code_with_t": mbti_profile.code_with_t,
                "code_label": mbti_profile.code_label,
                "version": mbti_profile.version,
                "created_at": mbti_profile.created_at.isoformat() if mbti_profile.created_at else None,
            } if mbti_profile else None

            assessments = (
                db.query(models.AssessmentResult)
                .filter(models.AssessmentResult.user_id == user_id)
                .order_by(models.AssessmentResult.created_at.desc())
                .limit(10)
                .all()
            )
            collected["assessment_results"] = [
                {
                    "scale_code": a.scale_code,
                    "scale_name": a.scale_name,
                    "total_score": a.total_score,
                    "severity": a.severity,
                    "suggestion": a.suggestion,
                    "created_at": a.created_at.isoformat() if a.created_at else None,
                }
                for a in assessments
            ]
        except Exception as e:
            print(f"[archive_generate] load mbti/assessments failed: {e}")
            collected["mbti_result"] = None
            collected["assessment_results"] = []

    # 6. 情绪日记(近30天,最多10条)
    try:
        from datetime import timedelta
        since_30d = datetime.utcnow() - timedelta(days=30)
        diaries = (
            db.query(models.MoodDiary)
            .filter(models.MoodDiary.user_id == user_id, models.MoodDiary.diary_date >= since_30d)
            .order_by(models.MoodDiary.diary_date.desc())
            .limit(10)
            .all()
        )
        collected["emotion_diary"] = [
            {
                "diary_date": d.diary_date.isoformat() if d.diary_date else None,
                "mood_score": d.mood_score,
                "mood_label": d.mood_label,
                "trigger": d.trigger,
                "content": d.content,
            }
            for d in diaries
        ]
        print(f"[archive_generate] emotion_diary collected: {len(diaries)} entries")
    except Exception as e:
        print(f"[archive_generate] load emotion_diary failed: {e}")
        collected["emotion_diary"] = []

    return collected


def _build_archive_prompt(user_data: Dict[str, Any]) -> str:
    parts = []

    if user_data.get("user_profile"):
        p = user_data["user_profile"]
        parts.append(
            f"【用户基本信息】\n"
            f"用户ID: {p.get('id')}\n用户名: {p.get('username')}\n昵称: {p.get('nickname')}\n"
            f"角色: {p.get('role')}\n机构: {p.get('org_name') or '无'}\n注册时间: {p.get('created_at')}"
        )

    if user_data.get("ai_chat"):
        lines = []
        for chat in user_data["ai_chat"][:10]:  # 增加到10个会话
            lines.append(f"\n会话#{chat['session_id']} [{chat.get('title') or '无标题'}] ({chat.get('created_at')}):")
            for msg in chat["messages"][:30]:  # 增加到30条消息
                role = "用户" if msg["role"] == "USER" else "AI"
                # 去掉200字限制，保留完整内容
                content = msg['content'] or ''
                lines.append(f"  [{role}] {content}")
        if lines:
            parts.append("【AI咨询对话记录】\n" + "\n".join(lines))

    if user_data.get("human_chat"):
        lines = []
        for chat in user_data["human_chat"][:10]:  # 增加到10个会话
            lines.append(f"\n人工会话#{chat['session_id']} [{chat.get('title') or '无标题'}] ({chat.get('created_at')}):")
            for msg in chat["messages"][:30]:  # 增加到30条消息
                role = "用户" if msg["role"] == "USER" else "咨询师"
                # 去掉200字限制，保留完整内容
                content = msg['content'] or ''
                lines.append(f"  [{role}] {content}")
        if lines:
            parts.append("【人工咨询对话记录】\n" + "\n".join(lines))

    if user_data.get("knowledge_query"):
        query_lines = [f"- {q['query']} (命中{q.get('hits', 0)}条)" for q in user_data["knowledge_query"][:10]]
        if query_lines:
            parts.append("【知识库查询记录】\n" + "\n".join(query_lines))

    if user_data.get("mbti_result"):
        mbti = user_data["mbti_result"]
        parts.append(f"【MBTI测评结果】\n类型: {mbti.get('code_with_t')} ({mbti.get('code_label')})\n测评时间: {mbti.get('created_at')}")

    if user_data.get("assessment_results"):
        assess_lines = [
            f"- {a['scale_name']}: 得分{a['total_score']}, 程度{a.get('severity', '未知')}"
            for a in user_data["assessment_results"][:5]
        ]
        if assess_lines:
            parts.append("【其他心理测评结果】\n" + "\n".join(assess_lines))

    prompt = "\n\n".join(parts) if parts else "（暂无用户数据）"
    prompt += """

【任务】基于以上用户数据生成完整的心理档案，严格按以下 7 模块 JSON 输出，不要多余文字，禁止确诊类词汇。
输出 JSON schema:
{
  "来访背景": "string",
  "主要困扰（事件、情绪表现）": "string",
  "躯体情况：睡眠、饮食": "string",
  "风险等级：低/中/高风险": "低风险/中风险/高风险",
  "来访者资源（支持系统，过往应对方式）": "string",
  "咨询过程要点": "string",
  "参考建议（仅心理调节建议，严禁疾病诊断）": "string"
}
"""
    return prompt


def _truncate(text: str, max_len: int) -> str:
    """按字符截断,超出加截断标记。Dify start 节点 max_length 按字符计。"""
    if not text:
        return ""
    if len(text) <= max_len:
        return text
    return text[:max_len - 8] + "…[截断]"


def _build_structured_inputs(user_data: Dict[str, Any], user_id: int) -> Dict[str, str]:
    """构建 Dify 工作流的结构化输入(4 类数据 + user_id)。

    对齐 case-archive-dual-agent.dify.yml 的 start 节点变量:
    user_profile / chat_history / knowledge_chunks / emotion_diary / user_id
    """
    # 1. 用户个人资料(基本信息 + MBTI + 测评)
    profile_parts = []
    if user_data.get("user_profile"):
        p = user_data["user_profile"]
        profile_parts.append(
            f"用户ID: {p.get('id')}\n用户名: {p.get('username')}\n昵称: {p.get('nickname')}\n"
            f"角色: {p.get('role')}\n机构: {p.get('org_name') or '无'}\n注册时间: {p.get('created_at')}\n"
            f"自我介绍: {p.get('bio') or '未填写'}"
        )
    if user_data.get("mbti_result"):
        mbti = user_data["mbti_result"]
        profile_parts.append(f"MBTI类型: {mbti.get('code_with_t')} ({mbti.get('code_label')})")
    if user_data.get("assessment_results"):
        for a in user_data["assessment_results"][:5]:
            sug = (a.get('suggestion') or '无')[:200]
            profile_parts.append(f"- {a['scale_name']}: 得分{a['total_score']}, 程度{a.get('severity', '未知')}。解读:{sug}")
    user_profile_text = "\n".join(profile_parts) if profile_parts else "（暂无用户资料）"

    # 2. 咨询对话记录(AI + 人工)
    chat_lines = []
    if user_data.get("ai_chat"):
        for chat in user_data["ai_chat"][:10]:
            chat_lines.append(f"\n[AI会话#{chat['session_id']}] {chat.get('title') or '无标题'} ({chat.get('created_at')}):")
            for msg in chat["messages"][:30]:
                role = "用户" if msg["role"] == "USER" else "AI"
                chat_lines.append(f"  [{role}] {msg['content'] or ''}")
    if user_data.get("human_chat"):
        for chat in user_data["human_chat"][:10]:
            chat_lines.append(f"\n[人工会话#{chat['session_id']}] {chat.get('title') or '无标题'} ({chat.get('created_at')}):")
            for msg in chat["messages"][:30]:
                role = "用户" if msg["role"] == "USER" else "咨询师"
                chat_lines.append(f"  [{role}] {msg['content'] or ''}")
    chat_history_text = "\n".join(chat_lines) if chat_lines else "（暂无咨询对话记录）"

    # 3. 知识库检索结果
    kb_lines = []
    if user_data.get("knowledge_query"):
        for q in user_data["knowledge_query"][:10]:
            kb_lines.append(f"- 查询: {q['query']} (命中{q.get('hits', 0)}条)")
    knowledge_chunks_text = "\n".join(kb_lines) if kb_lines else "（暂无知识库检索记录）"

    # 4. 情绪日记(从 MoodDiary 表读取真实数据)
    diary_lines = []
    for d in user_data.get("emotion_diary", [])[:10]:
        date_str = (d.get("diary_date") or "")[:10]
        diary_lines.append(
            f"- {date_str} 情绪{d.get('mood_score')}/10({d.get('mood_label') or '未标注'}) "
            f"触发:{d.get('trigger') or '无'} 内容:{d.get('content') or ''}"
        )
    emotion_diary_text = "\n".join(diary_lines) if diary_lines else "（暂无情绪日记数据）"

    # 对齐 Dify start 节点 max_length:user_profile=8000, chat_history=20000, knowledge_chunks=8000, emotion_diary=8000, user_id=64
    return {
        "user_profile": _truncate(user_profile_text, 8000),
        "chat_history": _truncate(chat_history_text, 20000),
        "knowledge_chunks": _truncate(knowledge_chunks_text, 8000),
        "emotion_diary": _truncate(emotion_diary_text, 8000),
        "user_id": _truncate(str(user_id), 64),
    }


def _build_disease_prompt(user_data: Dict[str, Any], risk_level: str) -> str:
    parts = []
    if user_data.get("ai_chat"):
        user_texts = []
        for chat in user_data["ai_chat"]:
            for msg in chat["messages"]:
                if msg["role"] == "USER":
                    user_texts.append(msg["content"] or "")
        if user_texts:
            parts.append("【用户自述内容】\n" + "\n".join(user_texts[:20]))

    if user_data.get("assessment_results"):
        assess_lines = [
            f"- {a['scale_name']}: {a.get('severity', '未知')} (得分{a['total_score']})"
            for a in user_data["assessment_results"]
        ]
        if assess_lines:
            parts.append("【测评结果】\n" + "\n".join(assess_lines))

    prompt = "\n\n".join(parts) if parts else "（暂无用户数据）"
    prompt += f"""

【任务】该用户风险等级为"{risk_level}"（高风险），请基于以上信息分析可能存在的心理疾病风险（如精神病、狂躁症等）。
注意：仅作为参考提示，不作为医学诊断。

输出JSON格式：
{{
  "possible_disorders": ["可能的心理疾病1", "可能的心理疾病2"],
  "risk_factors": ["风险因素1", "风险因素2"],
  "recommendations": ["建议1", "建议2"],
  "disclaimer": "本分析仅为AI辅助参考，不构成医学诊断，建议寻求专业精神科医生评估"
}}
"""
    return prompt


def _render_archive_markdown(modules: Dict[str, str]) -> str:
    lines = []
    for key, value in modules.items():
        # 去掉#号，直接使用key作为标题
        lines.append(f"{key}\n\n{value}\n")
    lines.append(
        "---\n\n【重要声明】本档案仅为 AI 咨询过程参考记录，不构成医学诊断，"
        "不能替代精神科医生与线下心理咨询师的专业评估，"
        "如情绪持续恶化请及时前往正规医疗机构就诊。\n"
    )
    return "\n".join(lines)


@router.post("/archive/generate")
async def generate_archive(
    req: ArchiveGenerateRequest,
    current_user: models.User = Depends(require_roles("SUPER_ADMIN", "COUNSELOR")),
    db: Session = Depends(get_db),
):
    """生成用户心理档案（SSE流式返回进度）"""
    trace_id = generate_trace_id()
    user_id = req.user_id
    data_sources = req.data_sources

    target_user = db.query(models.User).filter(models.User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="目标用户不存在")

    async def event_stream():
        stages = [
            {"stage": 1, "name": "数据收集", "status": "pending", "detail": "从各数据源提取用户信息"},
            {"stage": 2, "name": "信息整合", "status": "pending", "detail": "综合判断用户风险等级"},
            {"stage": 3, "name": "档案生成", "status": "pending", "detail": "书写档案信息"},
            {"stage": 4, "name": "风险评级", "status": "pending", "detail": "评定A/B/C/D级"},
            {"stage": 5, "name": "疾病预判", "status": "pending", "detail": "D级用户额外分析"},
        ]

        def _send_progress(stage_idx: int, status: str, detail: str = ""):
            stages[stage_idx]["status"] = status
            if detail:
                stages[stage_idx]["detail"] = detail
            return f"data: {json.dumps({'type': 'progress', 'stages': stages}, ensure_ascii=False)}\n\n"

        try:
            # 阶段1: 数据收集
            yield _send_progress(0, "running", "正在收集用户数据...")
            await asyncio.sleep(0.1)

            user_data = _collect_user_data(db, user_id, data_sources)
            source_count = sum(1 for k in data_sources if user_data.get(k))
            yield _send_progress(0, "completed", f"已收集{source_count}个数据源的信息")

            # 阶段2: 信息整合
            yield _send_progress(1, "running", "正在整合信息...")
            await asyncio.sleep(0.1)
            archive_prompt = _build_archive_prompt(user_data)
            yield _send_progress(1, "completed", "信息整合完成")

            # 阶段3: 档案生成
            yield _send_progress(2, "running", "正在调用AI生成档案...")
            await asyncio.sleep(0.1)

            archive_modules = {}
            dify_success = False
            try:
                from ..services.dify_client import DifyWorkflowClient
                cli = DifyWorkflowClient()
                inputs = _build_structured_inputs(user_data, user_id)
                resp = cli.run_workflow_once_sync(
                    inputs,
                    url=settings.CASE_DRAFT_AGENT_URL if settings.CASE_DRAFT_AGENT_URL.startswith("http") else None,
                    token=settings.CASE_AGENT_TOKEN,
                    user=f"u{user_id}",
                    timeout_read=60,
                )
                outputs = (resp or {}).get("outputs") or {}
                if isinstance(outputs, dict):
                    modules_resp = outputs.get("modules")
                    if isinstance(modules_resp, dict):
                        archive_modules = modules_resp
                        dify_success = True
                    else:
                        keys = [
                            "来访背景", "主要困扰（事件、情绪表现）", "躯体情况：睡眠、饮食",
                            "风险等级：低/中/高风险", "来访者资源（支持系统，过往应对方式）",
                            "咨询过程要点", "参考建议（仅心理调节建议，严禁疾病诊断）",
                        ]
                        archive_modules = {k: str(outputs.get(k, "")) for k in keys}
                        dify_success = True
            except Exception as e:
                print(f"[archive_generate] Dify call failed: {e}")

            # Dify 调用失败时，回退到本地规则生成
            if not dify_success:
                print(f"[archive_generate] Fallback to local rule-based generation")
                # 从用户数据中提取信息生成档案
                user_texts = []
                ai_texts = []
                if user_data.get("ai_chat"):
                    for chat in user_data["ai_chat"]:
                        for msg in chat.get("messages", []):
                            if msg.get("role") == "USER":
                                user_texts.append(msg.get("content", ""))
                            elif msg.get("role") == "ASSISTANT":
                                ai_texts.append(msg.get("content", ""))

                if user_data.get("human_chat"):
                    for chat in user_data["human_chat"]:
                        for msg in chat.get("messages", []):
                            if msg.get("role") == "USER":
                                user_texts.append(msg.get("content", ""))
                            elif msg.get("role") == "COUNSELOR":
                                ai_texts.append(msg.get("content", ""))

                user_all = "\n".join(user_texts)
                ai_all = "\n".join(ai_texts)

                # 风险等级判断
                risk = "低风险"
                if any(k in user_all for k in ["自杀", "想死", "跳楼", "割腕", "烧炭", "不想活"]):
                    risk = "高风险"
                elif any(k in user_all for k in ["低落", "绝望", "崩溃", "凌晨", "3-4", "3～4"]):
                    risk = "中风险"

                # 睡眠和饮食情况
                sleep_notes = "、".join([x for x in ["失眠", "早醒", "多梦", "熬夜", "凌晨才睡"] if x in user_all]) or "未描述明显睡眠问题"
                food_notes = "、".join([x for x in ["食欲下降", "吃不下", "暴食"] if x in user_all]) or "未描述"

                # 构建档案模块
                archive_modules = {
                    "来访背景": f"会话数据来源: {', '.join(data_sources)}，共{len(user_texts)}条用户消息",
                    "主要困扰（事件、情绪表现）": (user_all[:800] + "…") if len(user_all) > 800 else (user_all or "（无文本）"),
                    "躯体情况：睡眠、饮食": f"睡眠：{sleep_notes}；饮食：{food_notes}",
                    "风险等级：低/中/高风险": risk,
                    "来访者资源（支持系统，过往应对方式）": "（建议咨询师进一步采集家庭/朋友/过往疗法等资源）",
                    "咨询过程要点": (ai_all[:1000] + "…") if len(ai_all) > 1000 else (ai_all or "（无）"),
                    "参考建议（仅心理调节建议，严禁疾病诊断）": "建议：记录情绪日记；如困扰持续 2 周以上影响生活，建议前往正规心理咨询评估。"
                }

            yield _send_progress(2, "completed", "档案初稿生成完成")

            # 阶段4: 风险评级
            yield _send_progress(3, "running", "正在进行风险评级...")
            await asyncio.sleep(0.1)

            risk_level = archive_modules.get("风险等级：低/中/高风险", "未评级")
            risk_grade_map = {"高风险": "A", "中风险": "B", "低风险": "C", "未评级": "D"}
            risk_grade = risk_grade_map.get(risk_level, "D")

            yield _send_progress(3, "completed", f"风险评级完成: {risk_grade}级")

            # 阶段5: 疾病预判（D级风险用户额外判断可能产生的心理疾病）
            disease_analysis = None
            if risk_grade == "A":
                yield _send_progress(4, "running", "正在进行疾病风险预判...")
                await asyncio.sleep(0.1)

                try:
                    disease_prompt = _build_disease_prompt(user_data, risk_level)
                    from ..services.dify_client import DifyWorkflowClient
                    cli = DifyWorkflowClient()
                    inputs = {"disease_prompt": disease_prompt, "user_id": str(user_id)}
                    resp = cli.run_workflow_once_sync(
                        inputs,
                        url=settings.CASE_DRAFT_AGENT_URL if settings.CASE_DRAFT_AGENT_URL.startswith("http") else None,
                        token=settings.CASE_AGENT_TOKEN,
                        user=f"u{user_id}",
                        timeout_read=180,
                    )
                    outputs = (resp or {}).get("outputs") or {}
                    if isinstance(outputs, dict):
                        disease_analysis = {
                            "possible_disorders": outputs.get("possible_disorders", []),
                            "risk_factors": outputs.get("risk_factors", []),
                            "recommendations": outputs.get("recommendations", []),
                            "disclaimer": outputs.get("disclaimer", "本分析仅为AI辅助参考"),
                        }
                except Exception as e:
                    print(f"[archive_generate] disease analysis failed: {e}")
                    disease_analysis = {
                        "possible_disorders": [],
                        "risk_factors": [],
                        "recommendations": ["建议寻求专业精神科医生评估"],
                        "disclaimer": "疾病预判失败，建议寻求专业评估",
                    }

                yield _send_progress(4, "completed", "疾病风险预判完成")
            else:
                yield _send_progress(4, "completed", "非D级风险用户，无需疾病预判")

            # 渲染Markdown
            rendered_md = _render_archive_markdown(archive_modules)

            # 保存档案到数据库（使用最新会话ID）
            latest_session = None
            if user_data.get("ai_chat"):
                latest_session = user_data["ai_chat"][0]
            elif user_data.get("human_chat"):
                latest_session = user_data["human_chat"][0]

            session_id = latest_session["session_id"] if latest_session else None
            archive_id = None

            if session_id:
                archive = (
                    db.query(models.CaseArchive)
                    .filter(models.CaseArchive.user_id == user_id, models.CaseArchive.session_id == session_id)
                    .first()
                )
                if not archive:
                    archive = models.CaseArchive(
                        user_id=user_id,
                        session_id=session_id,
                        modules=archive_modules,
                        rendered_markdown=pc.encrypt(rendered_md),  # 加密存储
                        draft_status=models.CaseStatus.COMPLIANT,
                        generated_by="AGENT",
                        generated_at=datetime.utcnow(),
                        review_risk_grade=risk_grade,
                    )
                    db.add(archive)
                else:
                    archive.modules = archive_modules
                    archive.rendered_markdown = pc.encrypt(rendered_md)  # 加密存储
                    archive.draft_status = models.CaseStatus.COMPLIANT
                    archive.review_risk_grade = risk_grade
                    archive.generated_at = datetime.utcnow()

                if disease_analysis:
                    extra = dict(archive.extra or {})
                    extra["disease_analysis"] = disease_analysis
                    archive.extra = extra

                db.commit()
                db.refresh(archive)
                archive_id = archive.id

            # 发送完成事件
            result = {
                "type": "complete",
                "archive_id": archive_id,
                "user_id": user_id,
                "risk_grade": risk_grade,
                "modules": archive_modules,
                "rendered_markdown": rendered_md,
                "disease_analysis": disease_analysis,
            }
            yield f"data: {json.dumps(result, ensure_ascii=False)}\n\n"

        except Exception as e:
            error_result = {"type": "error", "message": str(e)}
            yield f"data: {json.dumps(error_result, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.get("/archive/users", response_model=ApiResponse[List[dict]])
async def list_archive_users(
    current_user: models.User = Depends(require_roles("SUPER_ADMIN", "COUNSELOR")),
    db: Session = Depends(get_db),
):
    """获取可生成档案的用户列表（仅SUPER_ADMIN和COUNSELOR可访问）"""
    trace_id = generate_trace_id()
    users = (
        db.query(models.User)
        .filter(models.User.role == models.RoleEnum.USER, models.User.is_active == True)
        .order_by(models.User.created_at.desc())
        .all()
    )
    data = [
        {
            "id": u.id,
            "username": u.username,
            "nickname": u.nickname,
            "created_at": u.created_at.isoformat() if u.created_at else None,
        }
        for u in users
    ]
    return ApiResponse(data=data, trace_id=trace_id)


# ============================================================================
# t8: 后台任务模式 API（支持用户切换界面）
# ============================================================================

async def _run_archive_generation_task(task_id: str, user_id: int, data_sources: List[str]):
    """后台执行档案生成任务"""
    from ..database import SessionLocal
    
    def _update_progress(stage_idx: int, status: str, detail: str = ""):
        task = _load_task(task_id)
        if task is None:
            return
        task["stages"][stage_idx]["status"] = status
        if detail:
            task["stages"][stage_idx]["detail"] = detail
        task["updated_at"] = datetime.utcnow().isoformat()
        _save_task(task_id, task)
    
    try:
        db = SessionLocal()
        
        # 阶段1: 数据收集
        _update_progress(0, "running", "正在收集用户数据...")
        await asyncio.sleep(0.1)
        
        user_data = _collect_user_data(db, user_id, data_sources)
        source_count = sum(1 for k in data_sources if user_data.get(k))
        _update_progress(0, "completed", f"已收集{source_count}个数据源的信息")
        
        # 阶段2: 信息整合
        _update_progress(1, "running", "正在整合信息...")
        await asyncio.sleep(0.1)
        archive_prompt = _build_archive_prompt(user_data)
        _update_progress(1, "completed", "信息整合完成")
        
        # 阶段3: 档案生成
        _update_progress(2, "running", "正在调用AI生成档案...")
        await asyncio.sleep(0.1)
        
        archive_modules = {}
        try:
            from ..services.dify_client import DifyWorkflowClient
            cli = DifyWorkflowClient()
            inputs = _build_structured_inputs(user_data, user_id)
            resp = cli.run_workflow_once_sync(
                inputs,
                url=settings.CASE_DRAFT_AGENT_URL if settings.CASE_DRAFT_AGENT_URL.startswith("http") else None,
                token=settings.CASE_AGENT_TOKEN,
                user=f"u{user_id}",
                timeout_read=60,
            )
            outputs = (resp or {}).get("outputs") or {}
            if isinstance(outputs, dict):
                modules_resp = outputs.get("modules")
                if isinstance(modules_resp, dict):
                    archive_modules = modules_resp
                else:
                    keys = [
                        "来访背景", "主要困扰（事件、情绪表现）", "躯体情况：睡眠、饮食",
                        "风险等级：低/中/高风险", "来访者资源（支持系统，过往应对方式）",
                        "咨询过程要点", "参考建议（仅心理调节建议，严禁疾病诊断）",
                    ]
                    archive_modules = {k: str(outputs.get(k, "")) for k in keys}
        except Exception as e:
            dify_error_msg = f"Dify 调用失败: {e}"
            print(f"[archive_generate] {dify_error_msg}")
            # 记录真实错误到 task,前端可展示而非占位符
            _err_task = _load_task(task_id)
            if _err_task is not None:
                _err_task["error"] = dify_error_msg
                _save_task(task_id, _err_task)
            # 本地规则兜底生成基础内容(与 SSE 版一致),保证档案可用性
            user_texts = []
            ai_texts = []
            if user_data.get("ai_chat"):
                for chat in user_data["ai_chat"]:
                    for msg in chat.get("messages", []):
                        if msg.get("role") == "USER":
                            user_texts.append(msg.get("content", ""))
                        elif msg.get("role") == "ASSISTANT":
                            ai_texts.append(msg.get("content", ""))
            if user_data.get("human_chat"):
                for chat in user_data["human_chat"]:
                    for msg in chat.get("messages", []):
                        if msg.get("role") == "USER":
                            user_texts.append(msg.get("content", ""))
                        elif msg.get("role") == "COUNSELOR":
                            ai_texts.append(msg.get("content", ""))
            user_all = "\n".join(user_texts)
            ai_all = "\n".join(ai_texts)
            risk = "低风险"
            if any(k in user_all for k in ["自杀", "想死", "跳楼", "割腕", "烧炭", "不想活"]):
                risk = "高风险"
            elif any(k in user_all for k in ["低落", "绝望", "崩溃", "凌晨", "3-4", "3～4"]):
                risk = "中风险"
            sleep_notes = "、".join([x for x in ["失眠", "早醒", "多梦", "熬夜", "凌晨才睡"] if x in user_all]) or "未描述明显睡眠问题"
            food_notes = "、".join([x for x in ["食欲下降", "吃不下", "暴食"] if x in user_all]) or "未描述"
            archive_modules = {
                "来访背景": f"会话数据来源: {', '.join(data_sources)}，共{len(user_texts)}条用户消息（Dify 调用失败，已用本地规则兜底）",
                "主要困扰（事件、情绪表现）": (user_all[:800] + "…") if len(user_all) > 800 else (user_all or "（无文本）"),
                "躯体情况：睡眠、饮食": f"睡眠：{sleep_notes}；饮食：{food_notes}",
                "风险等级：低/中/高风险": risk,
                "来访者资源（支持系统，过往应对方式）": "（建议咨询师进一步采集家庭/朋友/过往疗法等资源）",
                "咨询过程要点": (ai_all[:1000] + "…") if len(ai_all) > 1000 else (ai_all or "（无）"),
                "参考建议（仅心理调节建议，严禁疾病诊断）": "建议：记录情绪日记；如困扰持续 2 周以上影响生活，建议前往正规心理咨询评估。",
            }
        
        _update_progress(2, "completed", "档案初稿生成完成")
        
        # 阶段4: 风险评级
        _update_progress(3, "running", "正在进行风险评级...")
        await asyncio.sleep(0.1)
        
        risk_level = archive_modules.get("风险等级：低/中/高风险", "未评级")
        risk_grade_map = {"高风险": "A", "中风险": "B", "低风险": "C", "未评级": "D"}
        risk_grade = risk_grade_map.get(risk_level, "D")
        
        _update_progress(3, "completed", f"风险评级完成: {risk_grade}级")
        
        # 阶段5: 疾病预判
        disease_analysis = None
        if risk_grade == "A":
            _update_progress(4, "running", "正在进行疾病风险预判...")
            await asyncio.sleep(0.1)
            
            try:
                disease_prompt = _build_disease_prompt(user_data, risk_level)
                from ..services.dify_client import DifyWorkflowClient
                cli = DifyWorkflowClient()
                inputs = {"disease_prompt": disease_prompt, "user_id": str(user_id)}
                resp = cli.run_workflow_once_sync(
                    inputs,
                    url=settings.CASE_DRAFT_AGENT_URL if settings.CASE_DRAFT_AGENT_URL.startswith("http") else None,
                    token=settings.CASE_AGENT_TOKEN,
                    user=f"u{user_id}",
                    timeout_read=180,
                )
                outputs = (resp or {}).get("outputs") or {}
                if isinstance(outputs, dict):
                    disease_analysis = {
                        "possible_disorders": outputs.get("possible_disorders", []),
                        "risk_factors": outputs.get("risk_factors", []),
                        "recommendations": outputs.get("recommendations", []),
                        "disclaimer": outputs.get("disclaimer", "本分析仅为AI辅助参考"),
                    }
            except Exception as e:
                print(f"[archive_generate] disease analysis failed: {e}")
                disease_analysis = {
                    "possible_disorders": [],
                    "risk_factors": [],
                    "recommendations": ["建议寻求专业精神科医生评估"],
                    "disclaimer": "疾病预判失败，建议寻求专业评估",
                }
            
            _update_progress(4, "completed", "疾病风险预判完成")
        else:
            _update_progress(4, "completed", "非D级风险用户，无需疾病预判")
        
        # 渲染Markdown
        rendered_md = _render_archive_markdown(archive_modules)
        
        # 保存档案到数据库
        latest_session = None
        if user_data.get("ai_chat"):
            latest_session = user_data["ai_chat"][0]
        elif user_data.get("human_chat"):
            latest_session = user_data["human_chat"][0]
        
        session_id = latest_session["session_id"] if latest_session else None
        archive_id = None
        
        if session_id:
            archive = (
                db.query(models.CaseArchive)
                .filter(models.CaseArchive.user_id == user_id, models.CaseArchive.session_id == session_id)
                .first()
            )
            if not archive:
                archive = models.CaseArchive(
                    user_id=user_id,
                    session_id=session_id,
                    modules=archive_modules,
                    rendered_markdown=pc.encrypt(rendered_md),  # 加密存储
                    draft_status=models.CaseStatus.COMPLIANT,
                    generated_by="AGENT",
                    generated_at=datetime.utcnow(),
                    review_risk_grade=risk_grade,
                )
                db.add(archive)
            else:
                archive.modules = archive_modules
                archive.rendered_markdown = pc.encrypt(rendered_md)  # 加密存储
                archive.draft_status = models.CaseStatus.COMPLIANT
                archive.review_risk_grade = risk_grade
                archive.generated_at = datetime.utcnow()
            
            if disease_analysis:
                extra = dict(archive.extra or {})
                extra["disease_analysis"] = disease_analysis
                archive.extra = extra
            
            db.commit()
            db.refresh(archive)
            archive_id = archive.id
        
        # 标记任务完成
        task = _load_task(task_id)
        if task is not None:
            task["status"] = "completed"
            task["result"] = {
                "archive_id": archive_id,
                "user_id": user_id,
                "risk_grade": risk_grade,
                "modules": archive_modules,
                "rendered_markdown": rendered_md,
                "disease_analysis": disease_analysis,
            }
            task["updated_at"] = datetime.utcnow().isoformat()
            _save_task(task_id, task)
        
        db.close()
        
    except Exception as e:
        print(f"[archive_generate] task {task_id} failed: {e}")
        task = _load_task(task_id)
        if task is not None:
            task["status"] = "failed"
            task["error"] = str(e)
            task["updated_at"] = datetime.utcnow().isoformat()
            _save_task(task_id, task)


@router.post("/archive/generate-async", response_model=ApiResponse[dict])
async def generate_archive_async(
    req: ArchiveGenerateRequest,
    background_tasks: BackgroundTasks,
    current_user: models.User = Depends(require_roles("SUPER_ADMIN", "COUNSELOR")),
    db: Session = Depends(get_db),
):
    """t8: 异步生成用户心理档案（后台任务模式，支持用户切换界面）"""
    trace_id = generate_trace_id()
    user_id = req.user_id
    data_sources = req.data_sources
    
    target_user = db.query(models.User).filter(models.User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="目标用户不存在")
    
    # 生成任务ID
    task_id = f"archive_{user_id}_{int(datetime.utcnow().timestamp())}"
    
    # 初始化任务状态
    _save_task(task_id, {
        "task_id": task_id,
        "user_id": user_id,
        "status": "running",
        "stages": [
            {"stage": 1, "name": "数据收集", "status": "pending", "detail": "从各数据源提取用户信息"},
            {"stage": 2, "name": "信息整合", "status": "pending", "detail": "综合判断用户风险等级"},
            {"stage": 3, "name": "档案生成", "status": "pending", "detail": "书写档案信息"},
            {"stage": 4, "name": "风险评级", "status": "pending", "detail": "评定A/B/C/D级"},
            {"stage": 5, "name": "疾病预判", "status": "pending", "detail": "D级用户额外分析"},
        ],
        "result": None,
        "error": None,
        "created_at": datetime.utcnow().isoformat(),
        "updated_at": datetime.utcnow().isoformat(),
    })
    
    # 添加后台任务
    background_tasks.add_task(_run_archive_generation_task, task_id, user_id, data_sources)
    
    return ApiResponse(data={"task_id": task_id, "status": "running"}, trace_id=trace_id)


@router.get("/archive/task/{task_id}", response_model=ApiResponse[dict])
async def get_archive_task_progress(
    task_id: str,
    current_user: models.User = Depends(require_roles("SUPER_ADMIN", "COUNSELOR")),
):
    """t8: 查询档案生成任务进度。返回 next_poll_interval_ms 字段指导前端指数退避。"""
    trace_id = generate_trace_id()
    
    task = _load_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    
    # 根据已运行时间计算下次轮询间隔,前端指数退避避免疯狂轮询
    try:
        created = task.get("created_at")
        if created:
            from datetime import datetime as _dt
            ct = _dt.fromisoformat(created.replace("Z", ""))
            elapsed = (_dt.utcnow() - ct).total_seconds()
        else:
            elapsed = 0
    except Exception:
        elapsed = 0
    # 0-10s:2s,10-30s:3s,30-60s:4s,60s+:8s
    if elapsed < 10:
        next_interval = 2000
    elif elapsed < 30:
        next_interval = 3000
    elif elapsed < 60:
        next_interval = 4000
    else:
        next_interval = 8000
    task["next_poll_interval_ms"] = next_interval
    
    return ApiResponse(data=task, trace_id=trace_id)
