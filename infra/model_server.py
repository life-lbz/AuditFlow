"""本地模型服务：在一台 GPU 机器上加载四个模型并提供 OpenAI 兼容接口。

加载的模型：
- qwen2.5-3b-instruct     文本决策、字段抽取、结论验证
- qwen2.5-vl-3b-instruct  单据图像 OCR 与多模态抽取
- bge-m3                  制度与查询向量化
- bge-reranker-base       检索结果重排

对外接口：
- GET  /health
- GET  /v1/models
- POST /v1/chat/completions
- POST /v1/embeddings
- POST /rerank 与 /v1/rerank

启动方式：`python -m infra.model_server`，权重目录见 models/README.md。
服务默认只监听回环地址，由本机或内网访问，不直接暴露公网。
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import time
import traceback
from pathlib import Path
from typing import Any

import torch
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from PIL import Image
from transformers import (
    AutoModel,
    AutoModelForCausalLM,
    AutoModelForSequenceClassification,
    AutoProcessor,
    AutoTokenizer,
)

try:  # transformers >= 4.49 提供 Qwen2.5-VL 专用类
    from transformers import Qwen2_5_VLForConditionalGeneration as _VLModel
except ImportError:  # 新版本可用通用多模态类
    from transformers import AutoModelForImageTextToText as _VLModel

MODELS_DIR = Path(os.environ.get("MODEL_DIR", "models"))
TEXT_DIR = MODELS_DIR / os.environ.get("TEXT_MODEL_DIR", "qwen2.5-3b-instruct")
VL_DIR = MODELS_DIR / os.environ.get("VL_MODEL_DIR", "qwen2.5-vl-3b-instruct")
EMBED_DIR = MODELS_DIR / os.environ.get("EMBED_MODEL_DIR", "bge-m3")
RERANK_DIR = MODELS_DIR / os.environ.get("RERANK_MODEL_DIR", "bge-reranker-base")
HOST = os.environ.get("MODEL_HOST", "127.0.0.1")
PORT = int(os.environ.get("MODEL_PORT", "8001"))
DEVICE = "cuda:0" if torch.cuda.is_available() else "cpu"
DTYPE = torch.bfloat16 if DEVICE.startswith("cuda") else torch.float32

app = FastAPI(title="AuditFlow Model Server")
_GPU_LOCK = asyncio.Lock()

STATE: dict[str, Any] = {}


def log(message: str) -> None:
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}", flush=True)


def load_models() -> None:
    """按顺序加载四个模型，任一模型缺失时给出明确的目录提示。"""
    for path in (TEXT_DIR, VL_DIR, EMBED_DIR, RERANK_DIR):
        if not path.exists():
            raise FileNotFoundError(f"模型目录不存在：{path}，请参考 models/README.md 下载权重")

    log(f"device={DEVICE} dtype={DTYPE}，开始加载模型")
    STATE["text_tokenizer"] = AutoTokenizer.from_pretrained(str(TEXT_DIR), trust_remote_code=True)
    STATE["text_model"] = AutoModelForCausalLM.from_pretrained(
        str(TEXT_DIR), torch_dtype=DTYPE, device_map={"": 0} if DEVICE.startswith("cuda") else None
    ).eval()
    log("文本模型加载完成")

    STATE["vl_processor"] = AutoProcessor.from_pretrained(str(VL_DIR), trust_remote_code=True)
    STATE["vl_model"] = _VLModel.from_pretrained(
        str(VL_DIR),
        torch_dtype=DTYPE,
        device_map={"": 0} if DEVICE.startswith("cuda") else None,
        trust_remote_code=True,
    ).eval()
    log("视觉模型加载完成")

    STATE["emb_tokenizer"] = AutoTokenizer.from_pretrained(str(EMBED_DIR), trust_remote_code=True)
    STATE["emb_model"] = AutoModel.from_pretrained(
        str(EMBED_DIR), torch_dtype=DTYPE, device_map={"": 0} if DEVICE.startswith("cuda") else None
    ).eval()
    STATE["emb_dim"] = int(STATE["emb_model"].config.hidden_size)
    log("向量模型加载完成")

    STATE["rr_tokenizer"] = AutoTokenizer.from_pretrained(str(RERANK_DIR), trust_remote_code=True)
    STATE["rr_model"] = AutoModelForSequenceClassification.from_pretrained(
        str(RERANK_DIR), torch_dtype=DTYPE, device_map={"": 0} if DEVICE.startswith("cuda") else None
    ).eval()
    log("重排模型加载完成")


def _decode_image(url: str) -> Image.Image:
    """支持 data:base64 内联图片与 http(s) 图片地址。"""
    if url.startswith("data:"):
        payload = url.split(",", 1)[1]
    else:
        import httpx

        payload = base64.b64encode(httpx.get(url, timeout=30).content).decode()
    return Image.open(io.BytesIO(base64.b64decode(payload))).convert("RGB")


def _normalize_vl_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[Image.Image]]:
    """把 OpenAI 的 image_url 内容转换为 Qwen2.5-VL 模板要求的 image 占位。"""
    images: list[Image.Image] = []
    normalized: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            normalized.append(
                {"role": message.get("role", "user"), "content": [{"type": "text", "text": content}]}
            )
            continue
        parts: list[dict[str, Any]] = []
        for part in content or []:
            if part.get("type") == "image_url":
                images.append(_decode_image(part["image_url"]["url"]))
                parts.append({"type": "image"})
            else:
                parts.append({"type": "text", "text": part.get("text", "")})
        normalized.append({"role": message.get("role", "user"), "content": parts})
    return normalized, images


def _generate_text(messages: list[dict[str, Any]], max_new_tokens: int, temperature: float) -> tuple[str, int, int]:
    tokenizer = STATE["text_tokenizer"]
    model = STATE["text_model"]
    text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = tokenizer(text, return_tensors="pt").to(model.device)
    with torch.inference_mode():
        output = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=temperature > 0,
            temperature=max(temperature, 0.01),
            pad_token_id=tokenizer.eos_token_id,
        )
    generated = output[0][inputs["input_ids"].shape[-1]:]
    content = tokenizer.decode(generated, skip_special_tokens=True)
    return content, int(inputs["input_ids"].shape[-1]), int(generated.shape[-1])


def _generate_vl(messages: list[dict[str, Any]], max_new_tokens: int, temperature: float) -> tuple[str, int, int]:
    processor = STATE["vl_processor"]
    model = STATE["vl_model"]
    normalized, images = _normalize_vl_messages(messages)
    text = processor.apply_chat_template(normalized, tokenize=False, add_generation_prompt=True)
    inputs = processor(text=[text], images=images or None, return_tensors="pt").to(model.device)
    with torch.inference_mode():
        output = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=temperature > 0,
            temperature=max(temperature, 0.01),
        )
    generated = output[0][inputs["input_ids"].shape[-1]:]
    content = processor.tokenizer.decode(generated, skip_special_tokens=True)
    prompt_tokens = int(inputs["input_ids"].shape[-1])
    return content, prompt_tokens, int(generated.shape[-1])


def _embed(texts: list[str]) -> list[list[float]]:
    """批量向量化，按均值池化后做 L2 归一化。"""
    tokenizer = STATE["emb_tokenizer"]
    model = STATE["emb_model"]
    vectors: list[list[float]] = []
    for start in range(0, len(texts), 8):
        batch_texts = texts[start:start + 8]
        batch = tokenizer(
            batch_texts, padding=True, truncation=True, max_length=1024, return_tensors="pt"
        ).to(model.device)
        with torch.inference_mode():
            output = model(**batch)
        mask = batch["attention_mask"].unsqueeze(-1)
        pooled = (output.last_hidden_state * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
        pooled = torch.nn.functional.normalize(pooled, p=2, dim=1)
        vectors.extend(pooled.float().cpu().tolist())
    return vectors


def _rerank(query: str, documents: list[str], top_n: int) -> list[dict[str, Any]]:
    """按查询与文档的相关性打分并返回前 top_n 条。"""
    tokenizer = STATE["rr_tokenizer"]
    model = STATE["rr_model"]
    scores: list[float] = []
    for start in range(0, len(documents), 16):
        batch_docs = documents[start:start + 16]
        batch = tokenizer(
            [[query, doc] for doc in batch_docs],
            padding=True,
            truncation=True,
            max_length=512,
            return_tensors="pt",
        ).to(model.device)
        with torch.inference_mode():
            logits = model(**batch).logits.view(-1)
        scores.extend(torch.sigmoid(logits).float().cpu().tolist())
    order = sorted(range(len(documents)), key=lambda index: -scores[index])[:top_n]
    return [{"index": index, "relevance_score": scores[index]} for index in order]


@app.on_event("startup")
def _startup() -> None:
    load_models()
    log(f"模型服务就绪，监听 {HOST}:{PORT}")


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "device": DEVICE,
        "models": [
            TEXT_DIR.name,
            VL_DIR.name,
            EMBED_DIR.name,
            RERANK_DIR.name,
        ],
        "embedding_dim": STATE.get("emb_dim", 0),
    }


@app.get("/v1/models")
async def models() -> dict[str, Any]:
    now = int(time.time())
    names = [TEXT_DIR.name, VL_DIR.name, EMBED_DIR.name, RERANK_DIR.name]
    return {
        "object": "list",
        "data": [{"id": name, "object": "model", "created": now, "owned_by": "auditflow"} for name in names],
    }


@app.post("/v1/chat/completions")
async def chat_completions(body: dict[str, Any]) -> Any:
    messages = body.get("messages") or []
    model_name = str(body.get("model") or "")
    max_new_tokens = int(body.get("max_tokens") or 1024)
    temperature = float(body.get("temperature") or 0.0)
    use_vl = "vl" in model_name.lower() or any(
        isinstance(message.get("content"), list)
        and any(part.get("type") == "image_url" for part in message["content"])
        for message in messages
    )
    try:
        async with _GPU_LOCK:
            content, prompt_tokens, completion_tokens = await asyncio.to_thread(
                _generate_vl if use_vl else _generate_text,
                messages,
                max_new_tokens,
                temperature,
            )
    except Exception as exc:  # noqa: BLE001 - 推理异常统一返回 500
        log(f"chat 失败: {exc}\n{traceback.format_exc()}")
        return JSONResponse(status_code=500, content={"error": {"message": str(exc)}})
    return {
        "id": f"chatcmpl-{int(time.time() * 1000)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model_name or (VL_DIR.name if use_vl else TEXT_DIR.name),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


@app.post("/v1/embeddings")
@app.post("/embeddings")
async def embeddings(body: dict[str, Any]) -> Any:
    texts = body.get("input") or []
    if isinstance(texts, str):
        texts = [texts]
    try:
        async with _GPU_LOCK:
            vectors = await asyncio.to_thread(_embed, [str(text) for text in texts])
    except Exception as exc:  # noqa: BLE001
        log(f"embedding 失败: {exc}\n{traceback.format_exc()}")
        return JSONResponse(status_code=500, content={"error": {"message": str(exc)}})
    return {
        "object": "list",
        "model": body.get("model") or EMBED_DIR.name,
        "data": [
            {"object": "embedding", "index": index, "embedding": vector}
            for index, vector in enumerate(vectors)
        ],
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }


@app.post("/rerank")
@app.post("/v1/rerank")
async def rerank(body: dict[str, Any]) -> Any:
    query = str(body.get("query") or "")
    documents = [str(doc) for doc in (body.get("documents") or [])]
    top_n = int(body.get("top_n") or len(documents) or 1)
    try:
        async with _GPU_LOCK:
            results = await asyncio.to_thread(_rerank, query, documents, top_n)
    except Exception as exc:  # noqa: BLE001
        log(f"rerank 失败: {exc}\n{traceback.format_exc()}")
        return JSONResponse(status_code=500, content={"error": {"message": str(exc)}})
    return {"model": body.get("model") or RERANK_DIR.name, "results": results}


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
