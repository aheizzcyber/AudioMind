# AudioMind · 中文音乐知识问答与音频分析

在教材里查「频谱主峰是什么意思」，再用自己的录音观察主峰落在哪里。AudioMind 将带引用的音乐知识问答、私有音频实验和检索评估放在同一个 Web 工作站中。

**这是公开源码版。** 仓库不包含运行中的服务、真实教材、评估答案、私人录音、用户数据、模型权重、云端实例配置或外部处理授权。用自有录音可以独立体验音频分析。完整知识问答需要另行配置自有语料和检索服务。

## 功能与技术

| 模块 | 实现 |
| --- | --- |
| 音频实验室 | WAV / MP3 解码、重采样、Hann 窗、STFT 功率谱、Mel 频谱、波形包络、主峰和 RMS |
| 后台任务 | MySQL 记录任务与请求 ID，独立 CPU Worker 计算，前端轮询，条件写入避免删除后结果复现 |
| 知识问答 | BGE-M3 向量检索、BM25 术语检索、Milvus RRF 融合、可选 BGE-Reranker 精排、MySQL 父块回查 |
| 对话 | 会话历史、SSE 事件、引用展示、与音频分析结果关联的本地追问 |
| 访问控制 | JWT、刷新令牌轮换、CSRF、登录限流、对象归属校验、来源和片段授权 |
| 评估 | 检索消融、Hit Rate、Recall@K、MRR、延迟、实验对照、CSV 导出及可选 RAGAS 接口 |

```mermaid
flowchart TD
    UI["React · TypeScript · ECharts"] --> API["FastAPI · 身份与资源权限"]
    API --> J["音频上传与分析任务"]
    J --> W["CPU Worker · FFmpeg + PyTorch"]
    W --> P["波形 / STFT / Mel / 统计值"]
    P --> A["本地分析追问"]
    API --> Q["教材问答"]
    Q --> M["Milvus · Dense + BM25 + RRF"]
    M --> R["可选精排与 MySQL 父块回查"]
    R --> G{"外部处理授权"}
    G -->|通过| L["生成与引用校验"]
    G -->|未获许可| X["本地摘录或证据不足"]
```

## 一个可复查的音频例子

对 10 秒、16 kHz 的 440 Hz 纯音，默认使用 1,024 点 FFT 和 256 点帧移。每格相距 15.625 Hz，最接近输入的格点为 437.5 Hz。完整 STFT 功率谱为 513 × 626，展示矩阵为 192 × 256。统计值从原始计算结果提取，图表只使用抽样数据。主峰不能直接等同于基频或音准判定。

## 本地开发

以下为 Windows PowerShell 示例，使用 Python 3.12、Node.js 24 和 Docker Compose。请在新目录、独立数据库和未占用的端口运行。先阅读 [环境模板](.env.example) 和 [容器配置](deploy/docker-compose.yml)。

### 1. 安装依赖

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.in -r backend/requirements-audio-win-64.lock
.\.venv\Scripts\python.exe -m pip install torch==2.5.1 --index-url https://download.pytorch.org/whl/cpu
npm --prefix frontend ci
```

后端另附 Windows 依赖锁供核对。MP3 需要本机 FFmpeg 和同目录的 ffprobe。若工具不在 PATH 中，可在本机配置 `AUDIO_FFMPEG_PATH`  指向可执行文件。基础音频计算无需下载大语言模型。

### 2. 准备本地配置

```powershell
Copy-Item -LiteralPath .env.example -Destination .env
Copy-Item -LiteralPath configs/llm_source_policy.example.json -Destination configs/llm_source_policy.json
```

只在首次创建时复制。用密码管理器为 `MYSQL_PASSWORD`、`MYSQL_ROOT_PASSWORD` 和 `JWT_SECRET` 分别生成随机值，JWT 密钥至少 32 个字符。Compose 插值还需要 `MINIO_ROOT_USER` 和 `MINIO_ROOT_PASSWORD`，即使只启动 database 配置组也请填写。不要提交本地配置。授权模板为空，默认不允许把知识正文发送给外部 LLM。

### 3. 启动

先启动开发数据库。Compose 项目名采用独立的 `audiomind-public`，请检查宿主机端口。

```powershell
docker compose --env-file .env -p audiomind-public -f deploy/docker-compose.yml --profile database up -d mysql redis
```

数据库就绪后，分别在三个仓库根目录终端运行以下三条命令。等待 API 初始化账号、会话和音频表后再运行 Worker。

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
.\.venv\Scripts\python.exe -m backend.app.audio_worker
npm --prefix frontend run dev
```

打开 [前端](http://127.0.0.1:5173) 注册本地账号。用自制录音测试音频实验室。需要管理员时运行 `.\.venv\Scripts\python.exe -m scripts.init_admin` 交互式初始化，无默认账号密码。

[进程存活](http://127.0.0.1:8000/api/v1/health/live) 和 [完整依赖状态](http://127.0.0.1:8000/api/v1/health) 分开检查。没有配置 Milvus 或 Ollama 时，完整健康检查可能返回 503。

停止前端、Worker 和 API 时在各自终端按 Ctrl+C。停止数据库并保留数据卷可运行

```powershell
docker compose --env-file .env -p audiomind-public -f deploy/docker-compose.yml --profile database stop mysql redis
```

## 接入自己的知识库

1. 按顺序核对并应用 [文档与分块表](backend/migrations/001_documents_chunks.sql) 和 [批次表](backend/migrations/002_import_runs.sql)。只使用专用开发数据库。
2. [交接校验器](scripts/integration_validator.py) 和 [合成夹具](tests/unit/test_integration_validator.py) 给出了输入约束与示例。请自行准备有处理权限的数据，检查排除项和许可。
3. 配置 Ollama 的 BGE-M3、Milvus 的连接参数与专用 `MILVUS_COLLECTION`。云端连接可能产生费用，先确认存储许可与预算。可选精排使用本地模型目录 `RERANKER_MODEL_PATH`。
4. [导入预检](scripts/cloud_ingestion_preflight.py) 和 [导入调度器](scripts/knowledge_ingestion_orchestrator.py) 以本地交接目录与清单为输入。先检查预演，写入模式会修改数据库和索引。不要直接在共享或生产数据上运行。
5. 生成、查询转换和评估是独立处理用途。配置模型凭据不会自动启用任何来源。详见 [传输策略](backend/app/llm_policy.py) 和 [上下文构建](backend/app/authorized_context.py)。精排、增强检索和生成不可用时，请分别检查降级状态。

## 验证与目录

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit -q
npm --prefix frontend run build
```

仅依赖私有评估集的检查在两个切分文件都不在时跳过。集成和浏览器用例需要自备隔离测试服务及测试账号，部分用例会写测试数据。RAGAS 依赖建议用独立评估环境，避免与 API 依赖冲突。未运行的实验不代表零分。

- [音频计算](backend/app/audio_dsp.py) · [任务处理](backend/app/audio_worker.py) · [音频界面](frontend/src/AudioLab.tsx)
- [检索与回答](backend/app/rag_engine.py) · [聊天界面](frontend/src/ChatPanel.tsx) · [评估模块](backend/evaluation)
- [API 入口](backend/app/main.py) · [数据迁移](backend/migrations) · [测试](tests)

公开的是源代码。使用者需自行确认语料、模型和第三方依赖的许可及数据处理范围。
