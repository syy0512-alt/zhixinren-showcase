# -*- coding: utf-8 -*-
"""意图分类服务：判断用户问题属于药物、疾病还是行业知识领域"""
from __future__ import annotations

import re
from typing import List, Dict, Any
from enum import Enum


class KnowledgeDomain(str, Enum):
    """知识领域枚举"""
    MEDICATION = "medication"      # 药物知识
    DISEASE = "disease"            # 疾病知识
    INDUSTRY = "industry"          # 行业知识
    GENERAL = "general"            # 通用知识（需要多库检索）
    UNKNOWN = "unknown"            # 无法分类


class IntentClassifier:
    """意图分类器：基于关键词规则和轻量模型判断知识领域"""
    
    # 药物相关关键词
    MEDICATION_KEYWORDS = [
        # 药物类别
        "药物", "药品", "用药", "服药", "吃药", "处方", "处方药",
        "SSRI", "SNRI", "抗抑郁药", "抗焦虑药", "安眠药", "镇静剂",
        # 具体药物
        "舍曲林", "氟西汀", "帕罗西汀", "西酞普兰", "艾司西酞普兰",
        "文拉法辛", "度洛西汀", "米氮平", "安非他酮",
        "阿普唑仑", "氯硝西泮", "劳拉西泮", "地西泮",
        "碳酸锂", "丙戊酸钠", "拉莫三嗪",
        "喹硫平", "奥氮平", "利培酮", "阿立哌唑",
        "唑吡坦", "右佐匹克隆",
        "哌甲酯", "托莫西汀",
        # 药物相关问题
        "副作用", "不良反应", "禁忌", "相互作用", "剂量", "用量",
        "半衰期", "代谢", "血药浓度", "停药", "戒断",
        "适应症", "用法", "疗程", "起效时间",
    ]
    
    # 疾病相关关键词
    DISEASE_KEYWORDS = [
        # 疾病名称
        "抑郁症", "抑郁障碍", "焦虑症", "焦虑障碍", "双相情感障碍", "双相障碍",
        "强迫症", "OCD", "PTSD", "创伤后应激障碍",
        "精神分裂症", "人格障碍", "边缘型人格障碍",
        "进食障碍", "神经性厌食症", "神经性贪食症",
        "ADHD", "注意缺陷多动障碍", "多动症",
        "失眠症", "嗜睡症", "睡眠障碍",
        "恐慌症", "社交恐惧症", "特定恐惧症",
        "物质滥用", "酒精依赖", "药物依赖",
        # 症状描述
        "症状", "诊断", "病因", "流行病学", "患病率", "发病率",
        "病程", "预后", "复发", "缓解",
        "情绪低落", "兴趣减退", "快感缺失",
        "焦虑", "紧张", "恐惧", "担心",
        "强迫思维", "强迫行为", "侵入性思维",
        "幻觉", "妄想", "思维紊乱",
        "自杀", "自伤", "自残",
        # 诊断标准
        "DSM", "ICD", "诊断标准", "诊断依据",
    ]
    
    # 行业知识相关关键词
    INDUSTRY_KEYWORDS = [
        # 职业相关
        "心理咨询师", "心理治疗师", "精神科医生", "督导",
        "认证", "资格", "执照", "注册",
        "培训", "学习", "教育", "课程",
        "伦理", "职业道德", "保密", "知情同意",
        "咨询设置", "咨询费用", "咨询时长",
        # 流派技术
        "精神分析", "心理动力学", "认知行为疗法", "CBT",
        "人本主义", "来访者中心", "家庭治疗",
        "DBT", "辩证行为疗法", "ACT", "接纳承诺疗法",
        "EMDR", "眼动脱敏",
        # 实践相关
        "个案概念化", "咨询记录", "咨询技术",
        "倾听", "共情", "移情", "反移情",
        "督导", "个人体验", "继续教育",
        "执业", "开业", "私人执业",
        # 行业发展
        "行业现状", "发展趋势", "就业前景",
    ]
    
    # 跨领域关键词（触发多库检索）
    CROSS_DOMAIN_PATTERNS = [
        r"治疗.*(?:抑郁|焦虑|双相|强迫)",  # "治疗抑郁症"
        r"(?:抑郁|焦虑|双相).*药物",       # "抑郁症药物"
        r"(?:抑郁|焦虑|双相).*的药",       # "抑郁的药"、"焦虑的药"
        r"如何成为.*咨询师",              # "如何成为心理咨询师"
        r"咨询师.*(?:抑郁|焦虑)来访者",   # "咨询师如何帮助抑郁来访者"
    ]

    # 规范化模式：去除关键词中间的"的/了/着/过"等助词，提高匹配率
    NORMALIZE_PATTERNS = [
        (r"(.{2,4})的(药|症|障碍|疗法|治疗)", r"\1\2"),  # "抗抑郁的药" → "抗抑郁药"
    ]
    
    def classify(self, query: str) -> Dict[str, Any]:
        """
        分类用户问题的知识领域
        
        Args:
            query: 用户问题文本
            
        Returns:
            {
                "domain": KnowledgeDomain,
                "confidence": float,  # 0-1
                "reason": str,
                "cross_domain": bool  # 是否需要多库检索
            }
        """
        query_lower = query.lower()
        
        # 查询规范化：去除关键词中间的助词，提高匹配率
        normalized_query = query_lower
        for pattern, replacement in self.NORMALIZE_PATTERNS:
            normalized_query = re.sub(pattern, replacement, normalized_query)
        
        # 检查是否跨领域（使用原始查询和规范化后的查询都检查）
        for pattern in self.CROSS_DOMAIN_PATTERNS:
            if re.search(pattern, query, re.IGNORECASE) or re.search(pattern, normalized_query, re.IGNORECASE):
                return {
                    "domain": KnowledgeDomain.GENERAL,
                    "confidence": 0.8,
                    "reason": f"匹配跨领域模式: {pattern}",
                    "cross_domain": True
                }
        
        # 统计各领域关键词命中（同时检查原始查询和规范化后的查询）
        medication_hits = sum(1 for kw in self.MEDICATION_KEYWORDS if kw in query_lower or kw in normalized_query)
        disease_hits = sum(1 for kw in self.DISEASE_KEYWORDS if kw in query_lower or kw in normalized_query)
        industry_hits = sum(1 for kw in self.INDUSTRY_KEYWORDS if kw in query_lower or kw in normalized_query)
        
        total_hits = medication_hits + disease_hits + industry_hits
        
        # 无命中，返回通用
        if total_hits == 0:
            return {
                "domain": KnowledgeDomain.GENERAL,
                "confidence": 0.5,
                "reason": "无关键词命中，使用通用检索",
                "cross_domain": True
            }
        
        # 计算各领域得分
        scores = {
            KnowledgeDomain.MEDICATION: medication_hits / total_hits,
            KnowledgeDomain.DISEASE: disease_hits / total_hits,
            KnowledgeDomain.INDUSTRY: industry_hits / total_hits,
        }
        
        # 找出最高得分领域
        max_domain = max(scores, key=scores.get)
        max_score = scores[max_domain]
        
        # 判断是否需要多库检索（多个领域得分接近）
        sorted_scores = sorted(scores.values(), reverse=True)
        cross_domain = len(sorted_scores) >= 2 and sorted_scores[1] >= 0.3
        
        # 计算置信度
        confidence = min(1.0, max_score * 2)  # 归一化到 0-1
        
        return {
            "domain": max_domain,
            "confidence": confidence,
            "reason": f"关键词命中: 药物={medication_hits}, 疾病={disease_hits}, 行业={industry_hits}",
            "cross_domain": cross_domain
        }
    
    def get_search_domains(self, classification: Dict[str, Any]) -> List[KnowledgeDomain]:
        """
        根据分类结果确定需要检索的知识库
        
        Args:
            classification: classify() 的返回值
            
        Returns:
            需要检索的知识库领域列表
        """
        if classification["cross_domain"]:
            # 跨领域检索：返回所有相关库
            return [KnowledgeDomain.MEDICATION, KnowledgeDomain.DISEASE, KnowledgeDomain.INDUSTRY]
        else:
            # 单库检索：只返回主要领域
            return [classification["domain"]]


# 模块级单例
intent_classifier = IntentClassifier()
