"""服务端与前后端共享的强类型 DTO 模型。

所有数据库结构化结果与接口请求/响应均通过 Pydantic 模型承载，
禁止使用裸 dict 承接核心业务字段。
"""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator


# =========================
# 认证与账号
# =========================


class AuthBootstrapStatus(BaseModel):
    """系统初始化状态：是否已存在账号。"""

    initialized: bool
    allow_register: bool


class AuthCredentials(BaseModel):
    """注册或登录请求载荷。"""

    username: str = Field(min_length=2, max_length=32)
    password: str = Field(min_length=6, max_length=128)

    @field_validator("username")
    @classmethod
    def clean_username(cls, v: str) -> str:
        val = v.strip()
        if not val:
            raise ValueError("用户名不能为空")
        return val


class UserProfile(BaseModel):
    """当前登录用户基本信息（不含密码哈希）。"""

    id: int
    username: str
    created_at: float


class AuthResponse(BaseModel):
    """登录/注册成功返回。"""

    token: str
    user: UserProfile


# =========================
# 设备与多屏管理
# =========================


class DisplayInfo(BaseModel):
    """单个显示器几何信息。"""

    display_id: int
    x: float
    y: float
    width: int
    height: int
    is_main: bool = False
    label: str = ""


class DeviceDTO(BaseModel):
    """设备列表与详情强类型 DTO。"""

    id: str
    user_id: int
    name: str
    os_type: str
    status: Literal["online", "busy", "locked", "offline", "revoked"]
    latency_ms: int | None = None
    last_seen_at: float | None = None
    active_model_profile_id: str | None = None
    active_task_summary: str | None = None
    active_task_id: str | None = None
    approval: dict | None = None
    apps: list[dict] | None = None
    displays: list[DisplayInfo] = Field(default_factory=list)
    viewer_count: int = 0
    controller_count: int = 0
    agent_version: str = "0.1.0"
    created_at: float


class PairingCreateResponse(BaseModel):
    """创建 6 位一次性配对码返回。"""

    code: str
    expires_at: float
    command_hint: str


class PairingClaimRequest(BaseModel):
    """电脑端 Agent 使用配对码认领并绑定设备。"""

    code: str = Field(min_length=6, max_length=12)
    name: str = Field(min_length=1, max_length=64)
    os_type: str = Field(default="Windows", max_length=32)
    agent_version: str = Field(default="0.1.0", max_length=24)


class PairingClaimResponse(BaseModel):
    """配对成功后下发给电脑端 Agent 的唯一长期凭证。"""

    device_id: str
    device_token: str
    device_name: str
    user_id: int


class DeviceUpdateRequest(BaseModel):
    """修改设备别名或绑定模型方案。"""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    active_model_profile_id: str | None = None


# =========================
# 模型预设模板与配置方案
# =========================


class ModelPresetTemplate(BaseModel):
    """开箱即用的模型预设模板定义。"""

    code: str
    title: str
    subtitle: str
    vendor: str
    base_url: str
    default_model: str
    recommended_models: list[str]
    default_stt: str
    requires_key: bool
    recommended: bool = False


class ModelProfileDTO(BaseModel):
    """返回给前端的模型配置 DTO（绝不返回明文 API Key）。"""

    id: str
    user_id: int
    name: str
    template_code: str
    vendor: str
    base_url: str
    model_name: str
    stt_spec: str
    key_masked: str
    has_key: bool
    is_default: bool
    last_test_status: Literal["untested", "passed", "failed"] = "untested"
    last_test_message: str = ""
    last_test_ms: int | None = None
    updated_at: float


class ModelProfileUpsertRequest(BaseModel):
    """新增或更新模型配置方案。留空 api_key 表示编辑时保留原密钥。"""

    name: str = Field(min_length=1, max_length=64)
    template_code: str = Field(min_length=1, max_length=32)
    vendor: str = Field(min_length=1, max_length=32)
    base_url: str = Field(min_length=1, max_length=256)
    model_name: str = Field(min_length=1, max_length=128)
    stt_spec: str = Field(default="", max_length=64)
    api_key: str | None = Field(default=None, max_length=512)
    is_default: bool = False


class ModelTestRequest(BaseModel):
    """视觉连通性测试请求（可按已存 profile_id 或临时填写参数测）。"""

    profile_id: str | None = None
    vendor: str | None = None
    base_url: str | None = None
    model_name: str | None = None
    api_key: str | None = None


class ModelTestResult(BaseModel):
    """视觉连通性验真结果。"""

    ok: bool
    latency_ms: int
    reply: str
    message: str


class RemoteModelListResponse(BaseModel):
    """从中转站/厂商拉取到的模型 ID 列表。"""

    models: list[str]
    source_url: str


# =========================
# 任务执行与语音转写
# =========================


class TaskRunDTO(BaseModel):
    """历史任务执行记录强类型 DTO。"""

    id: str
    user_id: int
    device_id: str
    model_name: str
    input_type: Literal["text", "voice"]
    prompt_text: str
    display_id: int
    mode: Literal["dry-run", "live"]
    status: Literal["queued", "running", "waiting_confirm", "succeeded", "failed", "aborted"]
    step_count: int
    last_message: str
    started_at: float
    finished_at: float | None = None


class VoiceTranscribeResponse(BaseModel):
    """语音转写结果（默认填回前端输入框供用户预览确认）。"""

    text: str
    provider: str
    latency_ms: int
