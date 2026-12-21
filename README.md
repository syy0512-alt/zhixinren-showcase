# 智心人 PsyCare AI

面向心理咨询机构的 AI 辅助平台，覆盖 AI 咨询、人工咨询、心理测评、危机干预、知识科普、个案档案生成与合规审查。

> 本仓库是项目的**技术展示与设计文档归档**，只包含部分关键模块和设计文档，不是可直接运行的完整部署包。代码片段保留实现思路，依赖、数据集、模型、真实配置均已移除。

## 核心能力

- **多智能体工作流**：Dify 负责咨询主链路，LangGraph 负责状态编排，风险审核与咨询回复解耦。
- **RAG 检索**：Milvus 语义召回 + BM25 关键词召回两路并行，RRF 融合 Top-15；RRF 之后条件触发 Neo4j 图谱关系匹配与扩展，一跳扩展补候选，再由 bge-reranker-v2-m3 精排。
- **双 Agent 档案合规**：档案生成 Agent 输出初稿，合规审核 Agent 对抗审查，超过重试次数进入人工审核队列。
- **危机干预**：规则 + 模型双通道判定，L0–L4 分级响应，危机工单、SLA、随访与热线卡片兜底。
- **前端**：React + TypeScript + Vite + Ant Design + ECharts，支持三种主题与 SSE 流式对话。

## 目录

```text
docs/                     设计文档与架构图
code-samples/backend/     后端关键模块（档案、危机、Dify 客户端等）
code-samples/frontend/    前端关键页面与请求封装
```

## 设计文档

- [智能体工作流技术文档](docs/智能体工作流技术文档.md)
- [系统设计说明书](docs/系统设计说明书.md)
- [需求规格说明书](docs/需求规格说明书.md)
- [项目说明书](docs/项目说明书.md)
- [系统流程图](docs/系统流程图.html)
- [智能体架构图](docs/智能体架构图.html)
- [系统部署架构图](docs/系统部署架构图.html)

## 技术栈

- 后端：FastAPI、SQLAlchemy、MySQL、Redis、Neo4j、Milvus、Dify、LangGraph
- 检索：bge-large-zh-v1.5、BM25、RRF、bge-reranker-v2-m3、Neo4j 图谱关系
- 前端：React、TypeScript、Vite、Ant Design、ECharts、SSE
- 部署：Docker Compose、Nginx

## 说明

- 仓库内不含真实用户数据、会话记录、档案内容、API Key、数据库密码。
- 文档中的接口地址、账号、密钥均为占位符。
- 本项目用于技术方案展示，不构成医疗诊断或治疗建议。
