# 模型权重目录

本目录用于放置本地部署的模型权重，**权重文件不进入版本库**（见 `.gitignore`），只保留本说明。

## 目录约定

```
models/
├── README.md                     # 本说明
├── qwen2.5-3b-instruct/          # 文本决策 / 字段抽取 / 结论验证
├── qwen2.5-vl-3b-instruct/       # 单据图像 OCR（多模态）
├── bge-m3/                       # 制度与查询向量化（1024 维）
└── bge-reranker-base/            # 检索结果重排
```

每个子目录直接放 HuggingFace 格式权重（`config.json`、`tokenizer.json`、`*.safetensors` 等），目录名可通过环境变量覆盖（见下）。

## 模型清单

| 模型 | 用途 | 参数量 | 显存（bf16） | 来源 |
|---|---|---|---|---|
| Qwen2.5-3B-Instruct | 决策、字段抽取、结论验证 | 3B | 约 6.5 GB | ModelScope / HuggingFace |
| Qwen2.5-VL-3B-Instruct | 发票与单据图像识别 | 3B | 约 7.5 GB | ModelScope / HuggingFace |
| bge-m3 | 制度切片与查询向量化 | 0.6B | 约 1.2 GB | BAAI |
| bge-reranker-base | 检索结果重排 | 0.3B | 约 0.6 GB | BAAI |

四个模型同卡加载约需 16 GB 显存，建议 24 GB 显卡；也可按需只启用文本与向量模型。

## 下载示例

```bash
# ModelScope（国内网络更稳）
pip install modelscope
modelscope download --model Qwen/Qwen2.5-3B-Instruct --local_dir models/qwen2.5-3b-instruct
modelscope download --model Qwen/Qwen2.5-VL-3B-Instruct --local_dir models/qwen2.5-vl-3b-instruct
modelscope download --model BAAI/bge-m3 --local_dir models/bge-m3
modelscope download --model BAAI/bge-reranker-base --local_dir models/bge-reranker-base

# 或 HuggingFace
huggingface-cli download Qwen/Qwen2.5-3B-Instruct --local-dir models/qwen2.5-3b-instruct
```

## 三种部署形态

### 1. 本机 GPU 部署
适用：开发机或内网服务器有可用显卡，数据不出内网。

```bash
# 先按显卡驱动与 CUDA 版本安装 torch（示例为 CUDA 12.1，实际以官方安装命令为准）
pip install torch --index-url https://download.pytorch.org/whl/cu121
# 安装本项目提供的模型服务依赖
pip install -e ".[local-model]"

# 启动模型服务（默认读取 models/，监听 127.0.0.1:8001）
python -m infra.model_server

# .env 指向本地服务
MODEL_PROVIDER=openai_compatible
MODEL_BASE_URL=http://127.0.0.1:8001/v1
VISION_BASE_URL=http://127.0.0.1:8001/v1
EMBEDDING_BASE_URL=http://127.0.0.1:8001/v1
RERANKER_BASE_URL=http://127.0.0.1:8001
```

可选环境变量：`MODEL_DIR`（默认 `models`）、`MODEL_HOST`（默认 `127.0.0.1`）、`MODEL_PORT`（默认 `8001`）、`TEXT_MODEL_DIR` / `VL_MODEL_DIR` / `EMBED_MODEL_DIR` / `RERANK_MODEL_DIR`（默认取子目录名）。

### 2. 远程 GPU 部署（当前使用）
适用：本机无显卡，模型跑在 AutoDL 等 GPU 实例上。

- 远端按上面的清单放好权重，启动同一份 `infra/model_server.py`，只监听回环地址
- 本机通过 SSH 本地端口转发接入，例如把远端 `8001` 映射到本机 `18001`
- `.env` 中 `MODEL_BASE_URL` 填 `http://127.0.0.1:18001/v1`
- 远端服务不存任何业务数据，案件与审批数据仍留在本机数据库

### 3. 无 GPU / 离线演示
- `MODEL_PROVIDER=stub`：内置确定性桩模型，用于跑通流程与自动化测试，不产生真实推理
- 或接入任意 OpenAI 兼容的第三方推理服务，填写 `MODEL_BASE_URL`、`MODEL_API_KEY`、`MODEL_NAME`

## 工程化放置建议

- 权重与代码分离：仓库只保留本说明，权重放在本地 `models/`、独立数据盘或对象存储
- 容器部署时用卷挂载：`-v /data/models:/app/models:ro`，不要把数 GB 权重打进镜像
- 生产环境更推荐用 vLLM 等推理框架独立提供 OpenAI 兼容接口，本项目的 `infra/model_server.py` 定位是轻量自托管方案
- 更换向量模型时需同步调整向量维度（默认 1024）、数据库列宽与索引，并重建制度索引：
  `python -m infra.seed.run policies`
