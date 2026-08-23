# 联网个性化旅行规划 Agent

基于 LangGraph 构建的旅行规划应用。用户填写目的地、预算、出行日期和偏好后，系统结合攻略、交通、地图与天气信息生成结构化行程；自由对话可持续补充偏好和旅行反馈。

## 核心能力

- **双路径编排**：结构化表单进入显式规划流程，自由对话进入工具调用循环。
- **多 Agent 协作**：Planner 生成行程草案，Critic 评审预算、时间与通勤等软约束；确定性规则校验路线、时间、预算与来源关联。
- **长期记忆**：以用户画像和旅行反馈组织记忆，通过 `user_id` 实现跨会话语义召回与隔离。
- **多源旅行数据**：接入 Tavily 攻略、JUHE 车次、高德 MCP 的 POI、天气、酒店与路线信息；结果保留来源与查询时间。
- **可视化界面**：Flet 前端展示行程卡片、规划说明、来源链接和高德地图路线。

## 架构流程

```text
旅行请求
  -> 记忆召回
  -> 攻略 / 交通 / POI / 酒店 / 天气查询
  -> Planner 生成结构化草案
  -> 路线与行程构建
  -> 确定性校验
  -> Critic 评审与一次修订
  -> 规划说明与前端展示
  -> 旅行反馈写入长期记忆
```

## 技术栈

- Python 3.11+
- LangGraph、LangMem、LangChain MCP Adapters
- Pydantic、Chroma、httpx
- OpenAI 兼容模型接口（Qwen / DeepSeek）
- Flet、flet-webview、高德 JS API

## 安装

```powershell
conda activate agent
pip install -e .
Copy-Item .env.example .env
$env:PYTHONPATH = "src"
```

在 `.env` 中填写模型、嵌入模型与外部旅行数据服务的配置。`CHAT_PROVIDER` 使用 `qwen` 或 `deepseek`；Planner 与记忆提取使用 Qwen，Critic 默认使用 DeepSeek。

## 启动

在两个终端中启动后端与前端：

```powershell
# 终端 1：LangGraph Server
conda activate agent
$env:PYTHONPATH = "src"
langgraph dev --no-browser --no-reload --port 2024
```

```powershell
# 终端 2：Flet Web 前端
conda activate agent
$env:PYTHONPATH = "src"
python -m travel_app.main
```

前端默认连接 `http://127.0.0.1:2024`。高德 JS API 的 Key 与安全密钥由前端地图渲染使用；部署时应在高德控制台配置可用来源。

## 外部服务

| 服务 | 用途 |
| --- | --- |
| Qwen | Planner、自由对话、记忆提取与嵌入 |
| DeepSeek | Critic 评审 |
| Tavily | 攻略检索 |
| JUHE | 火车车次查询 |
| 高德 MCP / JS API | POI、天气、路线与地图展示 |

各服务的访问凭据由运行者自行配置，并应遵守对应服务的使用条款与配额规则。
