# -*- coding: utf-8 -*-
"""item5: AI risk score helper for case archive gauge visualization."""


def risk_score_from_modules(modules):
    """Map risk level text to 0-100 score: 0-25=D / 26-50=C / 51-75=B / 76-100=A"""
    if not isinstance(modules, dict):
        return 15
    
    # Try multiple possible key formats for risk level
    risk_text = ""
    possible_keys = [
        "风险等级：低/中/高风险",
        "风险等级",
        "风险等级：",
        "风险",
    ]
    for key in possible_keys:
        if key in modules:
            risk_text = str(modules[key] or "").strip()
            if risk_text:
                break
    
    # If still empty, search all values for risk-related text
    if not risk_text:
        for k, v in modules.items():
            v_str = str(v or "")
            if any(word in v_str for word in ["高风险", "中风险", "低风险", "未评级"]):
                risk_text = v_str
                break
    
    if not risk_text:
        return 15
    
    if "高" in risk_text or "CRITICAL" in risk_text.upper() or "HIGH" in risk_text.upper():
        return 80
    if "中" in risk_text or "MEDIUM" in risk_text.upper():
        return 60
    if "低" in risk_text or "LOW" in risk_text.upper():
        return 35
    return 15


def grade_from_score(score):
    """0-25=D / 26-50=C / 51-75=B / 76-100=A"""
    try:
        s = int(score)
    except (TypeError, ValueError):
        return None
    if s <= 25:
        return 'D'
    if s <= 50:
        return 'C'
    if s <= 75:
        return 'B'
    return 'A'
