"""Freefall 开箱即用模型预设模板。

用户选模板后自动带出对应的协议 vendor、Base URL、推荐视觉模型与语音识别配置，
大多数官方模板仅需填入 API Key 即可一键测试视觉连通性并热同步到设备。
"""

from __future__ import annotations

from .schemas import ModelPresetTemplate

MODEL_PRESETS: list[ModelPresetTemplate] = [
    ModelPresetTemplate(
        code="deepseek",
        title="DeepSeek 官方",
        subtitle="deepseek-flash 原生视觉 + ASR 语音",
        vendor="deepseek",
        base_url="https://api.deepseek.com",
        default_model="deepseek-flash",
        recommended_models=["deepseek-flash"],
        default_stt="deepseek:asr",
        requires_key=True,
        recommended=True,
    ),
    ModelPresetTemplate(
        code="openai",
        title="OpenAI 官方",
        subtitle="GPT-4o / 多模态视觉与 Whisper",
        vendor="openai",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o",
        recommended_models=["gpt-4o", "gpt-4.1", "gpt-4o-mini"],
        default_stt="openai:gpt-4o-mini-transcribe",
        requires_key=True,
    ),
    ModelPresetTemplate(
        code="anthropic",
        title="Anthropic Claude",
        subtitle="Claude Sonnet / Haiku 高精度视觉操作",
        vendor="anthropic",
        base_url="https://api.anthropic.com/v1",
        default_model="claude-sonnet-4-5",
        recommended_models=["claude-sonnet-4-5", "claude-haiku-4-5"],
        default_stt="",
        requires_key=True,
    ),
    ModelPresetTemplate(
        code="gemini",
        title="Google Gemini",
        subtitle="Gemini 2.5 Pro / Flash 原生多模态与语音",
        vendor="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        default_model="gemini-2.5-pro",
        recommended_models=["gemini-2.5-pro", "gemini-2.5-flash"],
        default_stt="gemini:gemini-2.5-flash",
        requires_key=True,
    ),
    ModelPresetTemplate(
        code="openrouter",
        title="OpenRouter 聚合",
        subtitle="单一 Key 切换全网主流视觉模型",
        vendor="openrouter",
        base_url="https://openrouter.ai/api/v1",
        default_model="anthropic/claude-haiku-5.5",
        recommended_models=[
            "anthropic/claude-haiku-5.5",
            "anthropic/claude-sonnet-4.5",
            "openai/gpt-4o",
            "google/gemini-2.5-pro",
        ],
        default_stt="",
        requires_key=True,
    ),
    ModelPresetTemplate(
        code="relay",
        title="通用中转站",
        subtitle="OneAPI / NewAPI 等 OpenAI 兼容站",
        vendor="openai-compatible",
        base_url="https://your-relay-domain.com/v1",
        default_model="gpt-4o",
        recommended_models=["gpt-4o", "claude-sonnet-4-5", "gemini-2.5-pro", "qwen2.5-vl-72b-instruct"],
        default_stt="",
        requires_key=True,
    ),
    ModelPresetTemplate(
        code="ollama",
        title="本地 Ollama",
        subtitle="本机局域网免费离线视觉模型",
        vendor="ollama",
        base_url="http://localhost:11434/v1",
        default_model="qwen2.5vl:7b",
        recommended_models=["qwen2.5vl:7b", "qwen3-vl:8b", "llama3.2-vision:11b"],
        default_stt="",
        requires_key=False,
    ),
]

# 各 Freefall vendor 对应的环境变量名（用于 Agent 内存注入，绝不写进 config.toml）
VENDOR_KEY_ENV: dict[str, str] = {
    "deepseek": "DEEPSEEK_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "openai-compatible": "OPENAI_COMPATIBLE_API_KEY",
    "ollama": "OLLAMA_API_KEY",
}


def get_preset_map() -> dict[str, ModelPresetTemplate]:
    """返回模板编码到模板对象的索引。"""
    return {p.code: p for p in MODEL_PRESETS}
