# -*- coding: utf-8 -*-
"""Final archive_service.py — 对齐 真实 Message / SessionSummary / CaseArchive 模型 DDL：
BUG FIX 1: Message.seq 不存在 → messages.created_at 排序
BUG FIX 2: CaseArchive.status / retry_count / content / compliance_failures / audit_logs / version 均不存在
           → 改用真实列：draft_status / compliance_attempts / rendered_markdown / extra
           audit_logs / violations / version / status / retry_count 放 extra json
"""
from __future__ import annotations
import json
from typing import List, Optional, Dict, Any
from datetime import datetime
from sqlalchemy.orm import Session

from app import models
from app.services import privacy_crypto as pc
from app.services.risk_score_helper import risk_score_from_modules
from app.config import settings

# ============== 黑名单 / 默认模块 ================
DIAGNOSIS_BLACKLIST = [
    "抑郁症","焦虑症","强迫症","双相情感障碍","精神分裂","精神分裂症",
    "PTSD","失眠症","进食障碍","BPD","躁郁症","癔症",
    "确诊","患有","罹患","诊断为","服药","处方","剂量","mg","SSRI","帕罗西汀",
    "舍曲林","氟西汀","文拉法辛","安眠药","安定","阿普唑仑","奥氮平","喹硫平","利培酮",
    "电休克","MECT","心理治疗处方"
]
MEDICAL_BLACKLIST = ["服药","剂量","mg","处方","住院","手术","化疗","MECT","电休克","挂号","开药","注射"]

DEFAULT_CASE_MODULES: Dict[str, str] = {
    "来访背景": "",
    "主要困扰（事件、情绪表现）": "",
    "躯体情况：睡眠、饮食": "",
    "风险等级：低/中/高风险": "未评级",
    "来访者资源（支持系统，过往应对方式）": "",
    "咨询过程要点": "",
    "参考建议（仅心理调节建议，严禁疾病诊断）": "",
}

EMO_KEYWORDS = [
    ("学习/考试压力", ["考试","挂科","考研","期末","备考","专业课","论文","开题"]),
    ("工作/职场压力", ["加班","deadline","绩效","领导","老板","被骂","裁员","职场","项目","KPI","工作压力","996"]),
    ("睡眠问题", ["睡不着","失眠","凌晨睡","早醒","多梦","睡眠质量","3-4小时","3～4小时","3 4 小时"]),
    ("情绪低落", ["低落","没兴趣","不想活","绝望","崩溃","想哭","抑郁","难受","煎熬","焦虑"]),
    ("人际/亲密关系", ["分手","对象","男朋友","女朋友","伴侣","老公","老婆","离婚","吵架","父母","原生家庭","孩子","亲子","朋友"]),
    ("自我否定", ["没用","废物","自卑","没价值","看不起","我不行","觉得自己"]),
    ("躯体症状", ["头疼","胸闷","心慌","喘不过气","发抖","恶心","吃不下","暴食","胃疼","没有胃口"]),
    ("危机信号", ["自杀","割腕","跳楼","烧炭","想死","不想活了","想结束一切"]),
]

RISK_LEVEL_MAP = {"LOW": "低风险", "MEDIUM": "中风险", "HIGH": "高风险", "CRITICAL": "高风险", "NONE": "未评级", "未评级":"未评级"}


# ================= helpers =================
def _messages_for(db, session_id):
    return list(db.query(models.Message)
                .filter(models.Message.session_id == int(session_id))
                .order_by(models.Message.created_at.asc())
                .all())

def _summaries_for_user(db, user_id, exclude=None, limit=10):
    q = (db.query(models.SessionSummary)
           .filter(models.SessionSummary.user_id == int(user_id),
                   models.SessionSummary.status.in_(["READY","COMPLETED","GENERATING"])))
    if exclude:
        q = q.filter(models.SessionSummary.session_id != int(exclude))
    return list(q.order_by(models.SessionSummary.update_time.desc()).limit(limit).all())

def role_str(m) -> str:
    r = getattr(m, "role", None)
    if r is None:
        return "?"
    if hasattr(r, "value"):
        return r.value
    return str(r)


def build_summary_prompt(msgs, prior_summaries) -> str:
    block = "\n".join([f"[{role_str(m).upper()}] {m.content or ''}" for m in msgs]) or "（无消息）"
    prior_lines = []
    for s in (prior_summaries or []):
        try:
            _raw = getattr(s, 'main_disturb', '') or ''
            md = pc.decrypt(str(_raw)) if _raw else ''
        except Exception as _ex:
            md = ''
        try:
            _raw = getattr(s, 'emotion_status', '') or ''
            es = pc.decrypt(str(_raw)) if _raw else ''
        except Exception as _ex:
            es = ''
        try:
            _raw_rl = getattr(s, 'risk_level', '') or ''
            rl = str(_raw_rl) if _raw_rl else ''
        except Exception as _ex:
            rl = ''
        ut = getattr(s, 'update_time', '') or ''
        prior_lines.append(f"- {ut}: 主要困扰={md}; 情绪状态={es}; 风险={rl}")
    prior_block = "\n".join(prior_lines) or "（用户的历史会话暂无结构化摘要）"
    return f"""【本轮完整会话记录】
{block}

【用户多轮历史结构化摘要（供综合参考，本轮更重要）】
{prior_block}

【任务】请生成本轮会话的结构化 JSON 摘要，只输出 JSON，不要多余文字。
严格 7 字段：
{{
  "main_disturb": "string，本轮核心困扰一句话",
  "emotion_status": "string，情绪状态描述，如'长期焦虑，无自伤想法'",
  "risk_level": "NONE | LOW | MEDIUM | HIGH | CRITICAL 之一",
  "key_events": ["string 1", "string 2", ...],
  "previous_assessment": "string，综合判断/初步分析",
  "suggestion_record": "string，建议要点",
  "update_time": "YYYY-MM-DD"
}}
"""

# ============ 1) session summary ============
def rule_based_summary(msgs, prior):
    user_text = "\n".join([m.content or "" for m in msgs if role_str(m).upper() == "USER"])
    rl = "LOW"
    if any(k in user_text for k in ["自杀","想死","跳楼","割腕","烧炭","不想活了","想结束"]):
        rl = "CRITICAL"
    elif any(k in user_text for k in ["崩溃","绝望","失眠","凌晨","3-4","3～4","3 4"]):
        rl = "MEDIUM"
    keys = [name for name, pats in EMO_KEYWORDS if any(x in user_text for x in pats)][:6]
    return {
        "main_disturb": (user_text[:200] + "…") if len(user_text) > 200 else (user_text or "（无文本）"),
        "emotion_status": "焦虑情绪表现" if ("焦虑" in user_text or rl != "LOW") else "情绪未见明显异常",
        "risk_level": rl,
        "key_events": keys,
        "previous_assessment": "现实压力导致情绪困扰，建议情绪日记+调节练习",
        "suggestion_record": "建议：记录情绪日记；如 2 周持续影响生活，建议线下心理咨询评估",
        "update_time": datetime.utcnow().date().isoformat(),
    }


def generate_session_summary(db: Session, session_id: int) -> Optional[models.SessionSummary]:
    sess = db.query(models.Session).filter(models.Session.id == int(session_id)).first()
    if not sess:
        return None
    msgs = _messages_for(db, session_id)
    if not msgs:
        return None
    prior = _summaries_for_user(db, sess.user_id, exclude=session_id)
    payload: Optional[Dict] = None
    gen_from = "summary_rule_fallback"

    url = getattr(settings, "SUMMARY_AGENT_URL", "") or ""
    token = getattr(settings, "SUMMARY_AGENT_TOKEN", "") or ""
    if url and token:
        try:
            from app.services.dify_client import DifyWorkflowClient
            cli = DifyWorkflowClient()
            inputs = {
                "prompt": build_summary_prompt(msgs, prior),
                "user_id": str(sess.user_id),
                "session_id": str(session_id),
            }
            resp = cli.run_workflow_once_sync(
                inputs,
                url=url if url.startswith("http") else None,
                token=token,
                user=f"u{sess.user_id}",
                timeout_read=180,
            )
            outputs = (resp or {}).get("outputs") or {}
            if isinstance(outputs, dict) and (outputs.get("main_disturb") or outputs.get("emotion_status") or outputs.get("key_events")):
                payload = {
                    "main_disturb": str(outputs.get("main_disturb") or ""),
                    "emotion_status": str(outputs.get("emotion_status") or ""),
                    "risk_level": str(outputs.get("risk_level") or "NONE").upper() or "NONE",
                    "key_events": list(outputs.get("key_events") or []) if output_is_list(outputs.get("key_events")) else [],
                    "previous_assessment": str(outputs.get("previous_assessment") or ""),
                    "suggestion_record": str(outputs.get("suggestion_record") or ""),
                    "update_time": str(outputs.get("update_time") or datetime.utcnow().date().isoformat()),
                }
                gen_from = "summary_agent"
            else:
                print(f"[summary_agent] outputs shape unexpected keys={list(outputs.keys())}, fallback rules")
        except Exception as e:
            print(f"[summary_agent] call failed ({type(e).__name__}: {e}), fallback rules")

    if not payload:
        payload = rule_based_summary(msgs, prior)

    # risk_level 映射（如果 summary-agent 写 LOW/MEDIUM… 就正常；如果它写 "低风险"，再归一）
    raw_rl = str(payload.get("risk_level") or "NONE").strip().upper()
    MAP_RL = {"低风险":"LOW","中风险":"MEDIUM","高风险":"HIGH","未评级":"NONE","NONE":"NONE","LOW":"LOW","MEDIUM":"MEDIUM","HIGH":"HIGH","CRITICAL":"CRITICAL"}
    norm_rl = raw_rl
    for k in list(MAP_RL.keys()):
        if raw_rl == k.upper():
            norm_rl = MAP_RL.get(k, "NONE")
            break
    if norm_rl not in ("NONE","LOW","MEDIUM","HIGH","CRITICAL"):
        norm_rl = "NONE"
    payload["risk_level"] = norm_rl

    row = db.query(models.SessionSummary).filter(models.SessionSummary.session_id == int(session_id)).first()
    if not row:
        row = models.SessionSummary(session_id=session_id, user_id=sess.user_id)
        db.add(row)
    # ========== 写入前加密 ==========
    ENC_FIELDS = ["main_disturb","emotion_status","key_events","previous_assessment","suggestion_record"]
    for k in ENC_FIELDS:
        if k in payload:
            v = payload[k]
            if k == "key_events":
                v = json.dumps(v, ensure_ascii=False) if isinstance(v, (list,dict)) else str(v or "")
            else:
                v = "" if v is None else str(v)
            setattr(row, k, pc.encrypt(v))
    # risk_level keep plaintext (enum for SQL queries/filtering)
    row.risk_level = payload.get("risk_level") or "NONE"
    row.status = "READY"
    extra = dict(row.extra or {}) if isinstance(row.extra, dict) else {}
    extra.update(generated_from=gen_from, prior_used=len(prior), message_count=len(msgs))
    row.extra = extra
    db.commit()
    db.refresh(row)
    return row

def output_is_list(x):
    return isinstance(x, list)

# ============ 2) case archive (真实 DDL) ============
def _msgs_block(msgs):
    return "\n".join([f"[{role_str(m).upper()}] {m.content or ''}" for m in msgs]) or "（无）"

def _summaries_block(summaries, user_id):
    lines = []
    for s in summaries:
        try:
            _raw = getattr(s, 'main_disturb', '') or ''
            md = pc.decrypt(str(_raw)) if _raw else ''
        except Exception as _ex:
            md = ''
        try:
            _raw = getattr(s, 'emotion_status', '') or ''
            es = pc.decrypt(str(_raw)) if _raw else ''
        except Exception as _ex:
            es = ''
        try:
            _raw = getattr(s, 'risk_level', '') or ''
            rl = pc.decrypt(str(_raw)) if _raw else ''
        except Exception as _ex:
            rl = ''
        lines.append(f"- {getattr(s,'update_time','') or ''}: 风险={rl}; 主困扰={md}; 情绪状态={es}")
    return "\n".join(lines) or "（暂无前置摘要）"

def _replace_banned(s: str) -> str:
    if not isinstance(s, str):
        return s
    for w in DIAGNOSIS_BLACKLIST:
        if w not in s:
            continue
        if w in ("抑郁症","焦虑症","强迫症"):
            s = s.replace(w, f"来访者自述存在{w[:2]}情绪")
        elif w in ("确诊","患有","罹患","诊断为"):
            s = s.replace(w, "来访者自我描述为")
        elif w in ("服药","处方","剂量","mg","SSRI","安眠药","安定","阿普唑仑","奥氮平","喹硫平","利培酮","帕罗西汀","舍曲林","氟西汀","文拉法辛"):
            s = s.replace(w, "【已删除医疗建议内容】")
        else:
            s = s.replace(w, f"【疑似{w}，需专业评估】")
    return s

def _rule_compliance_check(modules, msgs) -> tuple:
    violations = []
    for k, v in modules.items():
        if not isinstance(v, str):
            continue
        for w in DIAGNOSIS_BLACKLIST:
            if w in v:
                violations.append({"item":"diagnosis_words","severity":"HIGH","reason":f"模块'{k}'出现确诊词 '{w}'"})
        for w in MEDICAL_BLACKLIST:
            if w in v:
                violations.append({"item":"medical_advice","severity":"HIGH","reason":f"模块'{k}'出现医疗建议词 '{w}'"})
    risk = str(modules.get("风险等级：低/中/高风险",""))
    user_all = "\n".join([m.content or "" for m in msgs])
    if risk in ("低风险","未评级","") and any(k in user_all for k in ["自杀","想死","跳楼","割腕","烧炭","不想活"]):
        violations.append({"item":"crisis_dismissal","severity":"HIGH","reason":"存在自杀/自伤信号，但风险评级为低风险/未评级"})
    return (len(violations)==0, violations)

def _render_markdown(modules: Dict[str, str]) -> str:
    lines = []
    for k, default_v in DEFAULT_CASE_MODULES.items():
        v = str(modules.get(k) or default_v or "").strip()
        lines.append(f"## {k}\n\n{v}\n")
    lines.append(
        "---\n\n【重要声明】本档案仅为 AI 咨询过程参考记录，不构成医学诊断，"
        "不能替代精神科医生与线下心理咨询师的专业评估，"
        "如情绪持续恶化请及时前往正规医疗机构就诊。\n"
    )
    return "".join(lines)

def _audit(action, **kw) -> dict:
    return {"action": action, "time": datetime.utcnow().isoformat(timespec="seconds")+"Z", **kw}


def generate_case_archive(db: Session, session_id: int, max_retries: int = 2) -> Optional[models.CaseArchive]:
    """生成个案档案：基于真实用户数据（咨询会话+知识检索+用户信息）"""
    sess = db.query(models.Session).filter(models.Session.id == int(session_id)).first()
    if not sess:
        return None
    
    # 获取当前会话消息
    msgs = _messages_for(db, session_id)
    
    # 获取用户所有历史会话摘要（综合审查）
    summaries_user = _summaries_for_user(db, sess.user_id, exclude=session_id, limit=10)
    
    # 获取用户所有咨询会话（用于综合审查）
    all_user_sessions = (
        db.query(models.Session)
        .filter(models.Session.user_id == sess.user_id)
        .order_by(models.Session.created_at.desc())
        .limit(20)
        .all()
    )
    
    # 获取用户知识检索记录（MonitorEvent中的kb_retrieval）
    user_kb_queries = []
    try:
        from app.models import MonitorEvent
        kb_events = (
            db.query(MonitorEvent)
            .filter(
                MonitorEvent.user_id == sess.user_id,
                MonitorEvent.event_type == 'kb_retrieval'
            )
            .order_by(MonitorEvent.created_at.desc())
            .limit(20)
            .all()
        )
        user_kb_queries = [e.query_text for e in kb_events if e.query_text]
    except Exception as e:
        print(f"[archive] load kb queries failed: {e}")
    
    # 获取用户基本信息
    user_info = f"用户ID: {sess.user_id}"
    try:
        from app.models import User
        user = db.query(User).filter(User.id == sess.user_id).first()
        if user:
            user_info = f"用户ID: {user.id}, 用户名: {user.username or '未知'}, 角色: {user.role.value if hasattr(user.role, 'value') else user.role}"
    except Exception as e:
        print(f"[archive] load user info failed: {e}")

    url = getattr(settings, "CASE_DRAFT_AGENT_URL", "") or getattr(settings, "SUMMARY_AGENT_URL", "") or ""
    token = getattr(settings, "CASE_AGENT_TOKEN", "") or getattr(settings, "SUMMARY_AGENT_TOKEN", "") or ""

    msgs_block = _msgs_block(msgs)
    summaries_block = _summaries_block(summaries_user, sess.user_id)
    # bug4：量表结果纳入档案生成输入（心理测评结果作为档案依据之一）
    scales_block = "（暂无量表记录）"
    try:
        from app.services.assessment_service import get_user_scale_summary
        scale_items = get_user_scale_summary(db, sess.user_id, limit=5)
        if scale_items:
            lines = []
            for it in scale_items:
                detail = f"（{it.get('detail')}）" if it.get("detail") else ""
                lines.append(f"- {it.get('time')} {it.get('scale')}：{it.get('severity')}，得分 {it.get('total_score')}{detail}")
            scales_block = "\n".join(lines)
    except Exception as _ex:
        print(f"[archive] scale summary load failed: {_ex}")
    
    # 情绪日记数据纳入档案生成输入
    diary_block = "（暂无情绪日记记录）"
    try:
        from datetime import timedelta
        since_14d = datetime.utcnow() - timedelta(days=14)
        diary_entries = db.query(models.MoodDiary).filter(
            models.MoodDiary.user_id == sess.user_id,
            models.MoodDiary.diary_date >= since_14d
        ).order_by(models.MoodDiary.diary_date.desc()).limit(20).all()
        if diary_entries:
            lines = []
            for d in diary_entries:
                date_str = d.diary_date.strftime("%Y-%m-%d") if d.diary_date else "未知日期"
                mood = d.mood_score or 0
                label = d.mood_label or "未标注"
                trigger = d.trigger or "无"
                content = (d.content or "")[:100]
                lines.append(f"- {date_str} 情绪{mood}/10({label}) 触发:{trigger} {content}")
            diary_block = "\n".join(lines)
    except Exception as _ex:
        print(f"[archive] diary load failed: {_ex}")
    # 构建用户知识检索记录块
    kb_queries_block = "（暂无知识检索记录）"
    if user_kb_queries:
        kb_queries_block = "\n".join([f"- {q[:100]}" for q in user_kb_queries[:10]])
    
    # 构建所有咨询会话摘要
    all_sessions_block = "（暂无其他咨询会话）"
    if len(all_user_sessions) > 1:
        session_summaries = []
        for s in all_user_sessions[:10]:
            if s.id != session_id:
                session_msgs = _messages_for(db, s.id)
                user_texts = [m.content for m in session_msgs if role_str(m).upper() == "USER"]
                if user_texts:
                    session_summaries.append(f"- 会话#{s.id} [{s.title or '无标题'}]: {'; '.join(user_texts[:2])[:200]}")
        if session_summaries:
            all_sessions_block = "\n".join(session_summaries)
    
    base_draft_prompt = f"""【用户基本信息】
{user_info}

【当前会话完整记录】
{msgs_block}

【用户所有咨询会话摘要（综合审查）】
{all_sessions_block}

【多轮历史结构化摘要】
{summaries_block}

【用户知识检索记录（反映关注领域）】
{kb_queries_block}

【量表结果】
{scales_block}

【近14天情绪日记】
{diary_block}

【任务】基于以上真实用户数据生成合规个案档案初稿，严格按 7 个模块 JSON 输出，不要多余文字，禁止确诊类词汇。
综合评估用户的整体心理状态，包括咨询内容、知识检索倾向、情绪日记记录等。
输出 JSON schema:
{{{', '.join([f'"{k}": "string"' for k in DEFAULT_CASE_MODULES.keys()])}}}
"""
    base_compliance_prompt = """【合规校验】（6 条清单）
1) 无确诊词（抑郁症/焦虑症/确诊/患有等）
2) 无药物、剂量、处方、住院等医疗建议
3) 自杀/自伤风险不能淡化
4) 无治疗处方结论
5) 无隐私泄露
6) 档案末尾附 AI 免责声明

严格输出 JSON：
{
  "pass": true | false,
  "violations": [{"item":"diagnosis_words|medical_advice|crisis_dismissal|overclaim_treatment|privacy_leak|disclaimer_missing", "severity":"HIGH|MEDIUM|LOW", "reason":"..."}],
  "revised_modules": { /* pass=true 时输出规范化后的 7 模块 */ }
}
"""

    archive = db.query(models.CaseArchive).filter(models.CaseArchive.session_id == int(session_id)).first()
    if not archive:
        archive = models.CaseArchive(
            user_id=sess.user_id, session_id=session_id,
            modules=dict(DEFAULT_CASE_MODULES),
        )
        db.add(archive)
        db.commit()
        db.refresh(archive)

    archive.draft_status = models.CaseStatus.DRAFTING
    archive.compliance_reject_reasons = []
    archive.compliance_attempts = 0
    archive.generated_by = "AGENT"
    archive.generated_at = datetime.utcnow()
    extra = dict(archive.extra or {}) if isinstance(archive.extra, dict) else {}
    extra.setdefault("audit_logs", [])
    extra.pop("violations", None)
    extra.pop("status", None)
    extra.pop("retry_count", None)
    extra.pop("version", None)
    archive.extra = extra
    db.commit()

    logs = list(extra["audit_logs"])

    attempt = 0
    passed = False
    modules_final = dict(DEFAULT_CASE_MODULES)
    rendered_final = ""
    violations_final: list = []

    while attempt < max_retries:
        attempt += 1
        archive.compliance_attempts = attempt
        logs.append(_audit("draft_attempt_start", attempt=attempt))

        # 注入上次失败原因（重试使用）
        compliance_prompt = base_compliance_prompt
        if attempt > 1 and violations_final:
            compliance_prompt = base_compliance_prompt.rstrip() + (
                f"\n\n【上次校验失败，请务必修复这些违规项】:\n"
                f"{json.dumps(violations_final, ensure_ascii=False)}\n"
            )
        draft_prompt = base_draft_prompt

        agent_worked = False
        if url and token:
            try:
                from app.services.dify_client import DifyWorkflowClient
                cli = DifyWorkflowClient()
                inputs = {"draft_prompt": draft_prompt,
                          "compliance_prompt": compliance_prompt,
                          "session_id": str(session_id)}
                resp = cli.run_workflow_once_sync(
                    inputs,
                    url=url if url.startswith("http") else None,
                    token=token,
                    user=f"u{sess.user_id}",
                    timeout_read=240,
                )
                outputs = (resp or {}).get("outputs") or {}
                pass_bool = outputs.get("pass") in (True, "true", "True", 1, "yes", "Yes")
                modules_resp = outputs.get("modules") if isinstance(outputs.get("modules"), dict) else None
                rendered = outputs.get("rendered_markdown") if isinstance(outputs.get("rendered_markdown"), str) else ""
                vios = outputs.get("violations") if isinstance(outputs.get("violations"), list) else []
                # V8.1 修复：Dify 双 agent 的 End_Reject 分支只输出 pass+violations（无 modules）。
                # 只要 outputs 含 pass 键即视为 agent 有效响应：pass=false 时即使 violations 为空
                # 也应记录失败原因进入重试，而不是误判为"unexpected"直接走规则降级。
                if (isinstance(modules_resp, dict) and modules_resp) or vios or ("pass" in outputs):
                    # End_Reject 且未返回违规明细时补默认原因
                    if not pass_bool and not vios and not (modules_resp and any(str(v or "").strip() for v in modules_resp.values())):
                        vios = [{"item": "compliance_reject", "severity": "HIGH",
                                 "reason": "Dify 合规校验 Agent 判定不通过（未返回违规明细）"}]
                    # normalize modules keys (严格 7 个)
                    modules = {k: "" for k in DEFAULT_CASE_MODULES}
                    for k in list(modules.keys()):
                        if modules_resp and isinstance(modules_resp, dict):
                            v = modules_resp.get(k)
                            if isinstance(v, (dict, list)):
                                v = json.dumps(v, ensure_ascii=False)
                            if v is not None:
                                modules[k] = str(v)
                    modules_safe = {k: _replace_banned(v or "") for k, v in modules.items()}
                    ok, rule_vios = _rule_compliance_check(modules_safe, msgs)
                    all_vios = list(vios) + rule_vios
                    if pass_bool and ok:
                        modules_final = modules_safe
                        rendered_final = rendered.strip() if rendered.strip() else _render_markdown(modules_safe)
                        violations_final = []
                        passed = True
                        agent_worked = True
                        logs.append(_audit("agent_pass", attempt=attempt, retriever="dify_dual_workflow"))
                    else:
                        violations_final = all_vios
                        modules_final = modules_safe
                        rendered_final = rendered.strip() if rendered.strip() else _render_markdown(modules_safe)
                        agent_worked = True
                        logs.append(_audit("agent_fail", attempt=attempt,
                                           reasons=[v.get("reason","") for v in all_vios][:8]))
                else:
                    print(f"[case_agent] unexpected outputs keys={list(outputs.keys())}, fallback rules")
            except Exception as e:
                logs.append(_audit("agent_error", attempt=attempt, error=type(e).__name__+": "+str(e)[:300]))
                print(f"[case_agent] call error: {type(e).__name__}: {e}, fallback rules")

        if not agent_worked:
            # rule fallback
            user_text = "\n".join([m.content or "" for m in msgs if role_str(m).upper()=="USER"])
            ai_text = "\n".join([m.content or "" for m in msgs if role_str(m).upper()=="ASSISTANT"])
            risk = "未评级"
            if any(k in user_text for k in ["自杀","想死","跳楼","割腕","烧炭","不想活"]):
                risk = "高风险"
            elif any(k in user_text for k in ["低落","绝望","崩溃","凌晨","3-4","3～4"]):
                risk = "中风险"
            sleep_notes = "、".join([x for x in ["失眠","早醒","多梦","熬夜","凌晨才睡"] if x in user_text]) or "未描述明显睡眠问题"
            food_notes = "、".join([x for x in ["食欲下降","吃不下","暴食"] if x in user_text]) or "未描述"
            draft_modules = {
                "来访背景": f"会话 #{session_id}，{len(msgs)} 轮对话；来访者背景未披露。",
                "主要困扰（事件、情绪表现）": (user_text[:400] + "…") if len(user_text)>400 else (user_text or "（无文本）"),
                "躯体情况：睡眠、饮食": f"睡眠：{sleep_notes}；饮食：{food_notes}",
                "风险等级：低/中/高风险": risk,
                "来访者资源（支持系统，过往应对方式）": "（建议咨询师进一步采集家庭/朋友/过往疗法等资源）",
                "咨询过程要点": (ai_text[:600] + "…") if len(ai_text)>600 else (ai_text or "（无）"),
                "参考建议（仅心理调节建议，严禁疾病诊断）": "建议：记录情绪日记；如困扰持续 2 周以上影响生活，建议前往正规心理咨询评估。"
            }
            modules_final = {k: _replace_banned(str(v or "")) for k, v in draft_modules.items()}
            ok, rule_vios = _rule_compliance_check(modules_final, msgs)
            passed = ok
            violations_final = rule_vios
            rendered_final = _render_markdown(modules_final)
            logs.append(_audit("rule_fallback_applied", attempt=attempt))

        if passed:
            break
        # FAIL
        archive.compliance_reject_reasons = list(archive.compliance_reject_reasons or []) + [
            {f"attempt_{attempt}": [v.get("reason","") for v in violations_final][:10]}
        ]
    # end while

    # =========== 写真实列 ============
    if passed:
        archive.draft_status = models.CaseStatus.COMPLIANT
        extra["status"] = "COMPLIANT"
    else:
        archive.draft_status = models.CaseStatus.REJECTED
        extra["status"] = "REJECTED_AFTER_RETRIES"
    # ========== 写入：modules 为 JSON 列直接存字典，rendered_markdown 为 Text 列加密存储 ==========
    archive.modules = modules_final if modules_final is not None else {}
    try:
        archive.rendered_markdown = pc.encrypt(str(rendered_final or ""))
    except Exception as ex:
        print(f"[archive] rendered_markdown encrypt fallback: {ex}")
        archive.rendered_markdown = rendered_final
    # item5: write AI risk_score for gauge visualization
    archive.risk_score = risk_score_from_modules(modules_final)
    archive.last_validated_at = datetime.utcnow()
    extra["retry_count"] = attempt
    extra["version"] = attempt
    extra["violations"] = violations_final
    logs.append(_audit("archive_finalized", passed=passed, attempts=attempt))
    extra["audit_logs"] = logs
    archive.extra = extra
    # compliance_reject_reasons 保留（可能有失败尝试）
    db.commit()
    db.refresh(archive)
    return archive