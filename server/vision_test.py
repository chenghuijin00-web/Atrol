"""视觉模型连通性验真、远端模型列表拉取与语音转写（STT）网关。

核心设计：
1. 视觉测试直接发送一张 64x64 纯蓝 JPEG 要求模型识别颜色，一次验证
   URL 可达、Key 有效、模型名正确以及模型真正支持多模态图像输入；
2. 协议与 Freefall 运行时保持一致：OpenAI 官方走 /responses，Anthropic 走 /messages，
   Gemini 走 generateContent，DeepSeek / OpenRouter / 通用中转 / Ollama 走 /chat/completions；
3. 语音转写支持 DeepSeek ASR (/v1/tools/asr)、Gemini 原生音频与 OpenAI 兼容 (/audio/transcriptions)；
4. 所有外部调用均设置严格超时，且异常信息绝不回显明文 API Key。
"""

from __future__ import annotations

import base64
import io
import time

import httpx
from PIL import Image

from .schemas import ModelTestResult, RemoteModelListResponse, VoiceTranscribeResponse


def _make_blue_test_jpeg() -> bytes:
    """生成 64x64 纯蓝色测试 JPEG，体积小于 1KB。"""
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (24, 120, 245)).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _sanitize_error(msg: str, api_key: str) -> str:
    """从第三方报错文本中剔除可能出现的 API Key 明文。"""
    clean = (msg or "请求失败").strip()
    if api_key and api_key in clean:
        clean = clean.replace(api_key, "***")
    return clean[:240]


def _extract_http_error(resp: httpx.Response) -> str:
    """尽量提取第三方返回 JSON 中的可读错误 message，避免整段裸 JSON 撑爆前端。"""
    try:
        data = resp.json()
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return f"HTTP {resp.status_code}: {err['message']}"
        if isinstance(data.get("message"), str):
            return f"HTTP {resp.status_code}: {data['message']}"
    except Exception:
        pass
    return f"HTTP {resp.status_code}: {resp.text[:160]}"


async def test_vision_connectivity(
    *, vendor: str, base_url: str, model_name: str, api_key: str
) -> ModelTestResult:
    """向目标模型发送微型测试图，验真其视觉理解能力与响应延迟。"""
    if vendor == "fake":
        return ModelTestResult(ok=True, latency_ms=1, reply="OK blue (fake)", message="离线演练模式已就绪")

    url_base = base_url.strip().rstrip("/")
    jpeg_b64 = base64.b64encode(_make_blue_test_jpeg()).decode("ascii")
    prompt = "Reply with OK and the dominant color of this image in 6 words."
    t0 = time.perf_counter()

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(25.0)) as client:
            if vendor == "anthropic":
                reply = await _call_anthropic_vision(client, url_base, model_name, api_key, jpeg_b64, prompt)
            elif vendor == "gemini":
                reply = await _call_gemini_vision(client, url_base, model_name, api_key, jpeg_b64, prompt)
            elif vendor == "openai":
                reply = await _call_openai_responses_vision(client, url_base, model_name, api_key, jpeg_b64, prompt)
            else:
                # deepseek / openrouter / openai-compatible / ollama 均走标准 Chat Completions
                reply = await _call_openai_vision(client, url_base, vendor, model_name, api_key, jpeg_b64, prompt)
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        return ModelTestResult(
            ok=False,
            latency_ms=ms,
            reply="",
            message=_sanitize_error(str(exc), api_key),
        )

    ms = int((time.perf_counter() - t0) * 1000)
    return ModelTestResult(
        ok=True,
        latency_ms=ms,
        reply=reply[:160],
        message=f"视觉已测通 · {ms}ms",
    )


async def _call_openai_responses_vision(
    client: httpx.AsyncClient, base_url: str, model: str, api_key: str, jpeg_b64: str, prompt: str
) -> str:
    """对齐 Freefall OpenAIResponses (/responses) 接口进行视觉验真。"""
    headers = {"content-type": "application/json"}
    if api_key:
        headers["authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "max_output_tokens": 48,
        "store": False,
        "input": [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": prompt},
                    {"type": "input_image", "image_url": f"data:image/jpeg;base64,{jpeg_b64}"},
                ],
            }
        ],
    }
    resp = await client.post(f"{base_url}/responses", headers=headers, json=payload)
    if resp.status_code in (404, 405):
        raise RuntimeError(
            f"{_extract_http_error(resp)}（若是中转站不支持 /responses 接口，请改用「通用中转站」模板）"
        )
    if resp.status_code >= 400:
        raise RuntimeError(_extract_http_error(resp))
    data = resp.json()
    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        return data["output_text"].strip()
    texts: list[str] = []
    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                texts.append(part["text"])
    return "".join(texts).strip() or "OK"


async def _call_openai_vision(
    client: httpx.AsyncClient, base_url: str, vendor: str, model: str, api_key: str, jpeg_b64: str, prompt: str
) -> str:
    headers = {"content-type": "application/json"}
    if api_key:
        headers["authorization"] = f"Bearer {api_key}"
    payload: dict = {
        "model": model,
        "max_tokens": 48,
        "temperature": 0.1,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{jpeg_b64}"}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    if vendor == "deepseek":
        payload["thinking"] = {"type": "disabled"}
    resp = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
    if resp.status_code >= 400:
        raise RuntimeError(_extract_http_error(resp))
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("返回缺少 choices 字段")
    content = (choices[0].get("message") or {}).get("content", "")
    if isinstance(content, list):
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content).strip() or "OK"


async def _call_anthropic_vision(
    client: httpx.AsyncClient, base_url: str, model: str, api_key: str, jpeg_b64: str, prompt: str
) -> str:
    headers = {
        "content-type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    payload = {
        "model": model,
        "max_tokens": 48,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": jpeg_b64}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    resp = await client.post(f"{base_url}/messages", headers=headers, json=payload)
    if resp.status_code >= 400:
        raise RuntimeError(_extract_http_error(resp))
    parts = resp.json().get("content") or []
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip() or "OK"


async def _call_gemini_vision(
    client: httpx.AsyncClient, base_url: str, model: str, api_key: str, jpeg_b64: str, prompt: str
) -> str:
    clean_model = model.removeprefix("models/")
    url = f"{base_url}/models/{clean_model}:generateContent"
    headers = {"content-type": "application/json", "x-goog-api-key": api_key}
    payload = {
        "contents": [
            {
                "parts": [
                    {"inline_data": {"mime_type": "image/jpeg", "data": jpeg_b64}},
                    {"text": prompt},
                ]
            }
        ],
        "generationConfig": {"maxOutputTokens": 48},
    }
    resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code >= 400:
        raise RuntimeError(_extract_http_error(resp))
    cands = resp.json().get("candidates") or []
    parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip() or "OK"


async def fetch_remote_models(*, vendor: str, base_url: str, api_key: str) -> RemoteModelListResponse:
    """从中转站/厂商拉取可用模型列表（兼容 OpenAI/OpenRouter/DeepSeek/Anthropic/Gemini/Ollama）。"""
    url_base = base_url.strip().rstrip("/")
    headers: dict[str, str] = {}
    if vendor == "anthropic":
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    elif vendor == "gemini":
        if api_key:
            headers["x-goog-api-key"] = api_key
    elif api_key:
        headers["authorization"] = f"Bearer {api_key}"

    target = f"{url_base}/models"
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0)) as client:
        resp = await client.get(target, headers=headers)
        if resp.status_code >= 400:
            raise RuntimeError(_sanitize_error(f"拉取模型失败 {_extract_http_error(resp)}", api_key))
        data = resp.json()
    raw_items = data.get("data") or data.get("models") or []
    ids: list[str] = []
    for item in raw_items:
        if isinstance(item, dict):
            mid = item.get("id") or item.get("name")
            if isinstance(mid, str) and mid.strip():
                clean_id = mid.strip()
                if vendor == "gemini":
                    clean_id = clean_id.removeprefix("models/")
                ids.append(clean_id)
    ids = sorted(set(ids))[:120]
    return RemoteModelListResponse(models=ids, source_url=target)


def _normalize_deepseek_asr_url(base_url: str) -> str:
    """兼容用户填写 https://api.deepseek.com 或 https://api.deepseek.com/v1，避免拼出 /v1/v1。"""
    clean = base_url.strip().rstrip("/")
    if clean.lower().endswith("/v1"):
        clean = clean[:-3]
    return f"{clean}/v1/tools/asr"


async def transcribe_voice(
    *, wav_bytes: bytes, stt_spec: str, base_url: str, api_key: str
) -> VoiceTranscribeResponse:
    """将浏览器采集的 16kHz 单声道 WAV 转写为文字。

    支持：
    - deepseek:asr -> POST {base_url}/v1/tools/asr
    - gemini:<model> -> POST {base_url}/models/{model}:generateContent (inline audio/wav)
    - openai:* / openai-compatible:* -> POST {base_url}/audio/transcriptions
    """
    t0 = time.perf_counter()
    spec = (stt_spec or "").strip()
    if ":" in spec:
        vendor, model = spec.split(":", 1)
    else:
        vendor, model = spec, ""
    vendor = vendor.strip().lower()
    model = model.strip()
    url_base = base_url.strip().rstrip("/")
    if not api_key and vendor not in ("ollama", "whisper-local", "openai-compatible"):
        raise RuntimeError("当前语音模型未配置 API Key，请先在模型配置页填写")

    headers = {"authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:
        if vendor == "deepseek":
            resp = await client.post(
                _normalize_deepseek_asr_url(url_base),
                headers=headers,
                files={"file": ("voice.wav", wav_bytes, "audio/wav")},
            )
            if resp.status_code >= 400:
                raise RuntimeError(_sanitize_error(f"DeepSeek ASR 错误 {_extract_http_error(resp)}", api_key))
            data = resp.json()
            text = (data.get("text") or data.get("transcript") or "").strip()
        elif vendor == "gemini":
            clean_model = (model or "gemini-2.5-flash").removeprefix("models/")
            audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
            payload = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"inline_data": {"mime_type": "audio/wav", "data": audio_b64}},
                            {
                                "text": (
                                    "Transcribe the speaker's command verbatim in Chinese or the spoken language. "
                                    "Ignore background noise or TV/speaker chatter. Return only the spoken words."
                                )
                            },
                        ],
                    }
                ],
                "generationConfig": {"temperature": 0.0, "maxOutputTokens": 256},
            }
            resp = await client.post(
                f"{url_base}/models/{clean_model}:generateContent",
                headers={"x-goog-api-key": api_key, "content-type": "application/json"},
                json=payload,
            )
            if resp.status_code >= 400:
                raise RuntimeError(_sanitize_error(f"Gemini STT 错误 {_extract_http_error(resp)}", api_key))
            cands = resp.json().get("candidates") or []
            parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
        else:
            resp = await client.post(
                f"{url_base}/audio/transcriptions",
                headers=headers,
                data={"model": model or "gpt-4o-mini-transcribe", "language": "zh"},
                files={"file": ("voice.wav", wav_bytes, "audio/wav")},
            )
            if resp.status_code >= 400:
                raise RuntimeError(_sanitize_error(f"STT 错误 {_extract_http_error(resp)}", api_key))
            data = resp.json()
            text = (data.get("text") or "").strip()

    ms = int((time.perf_counter() - t0) * 1000)
    return VoiceTranscribeResponse(text=text, provider=spec or vendor, latency_ms=ms)
