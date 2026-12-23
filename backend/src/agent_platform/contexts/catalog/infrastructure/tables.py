"""catalog schema 的表定义。"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.contexts.catalog.domain.enums import (
    McpProbeVerdict,
    McpServerStatus,
    ModelStatus,
    ProbeVerdict,
    PromptStatus,
    ProviderStatus,
    RiskLevel,
    SkillStatus,
    ToolStatus,
    ToolType,
)
from agent_platform.shared.base import Base, CreatedAtMixin, IdMixin, TimestampMixin

SCHEMA = "catalog"


class ModelProvider(Base, IdMixin, TimestampMixin):
    """供应商。tenant_id 为 NULL 时表示平台级共享供应商。"""

    __tablename__ = "model_provider"
    __table_args__ = ({"schema": SCHEMA},)

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    adapter: Mapped[str] = mapped_column(String(64), nullable=False, default="openai_compatible")
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    # 区域只用于展示与筛选，不参与路由；自由文本以免限制私有部署
    region: Mapped[str | None] = mapped_column(String(32))
    secret_ref_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    status: Mapped[ProviderStatus] = mapped_column(
        Enum(ProviderStatus, native_enum=False, length=32),
        nullable=False,
        default=ProviderStatus.ACTIVE,
    )


class Model(Base, IdMixin, TimestampMixin):
    __tablename__ = "model"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_model_tenant_id_code"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    provider_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.model_provider.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(160), nullable=False)
    ctx_window: Mapped[int | None] = mapped_column(Integer)
    modalities: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    capabilities: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    param_template: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    price: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[ModelStatus] = mapped_column(
        Enum(ModelStatus, native_enum=False, length=32), nullable=False, default=ModelStatus.ACTIVE
    )


class ModelProbe(Base, IdMixin, CreatedAtMixin):
    """连通性探测记录：供应商级探测的 model_id 为 NULL，与模型级共用一张表。"""

    __tablename__ = "model_probe"
    __table_args__ = (
        Index("ix_model_probe_tenant_created", "tenant_id", "created_at"),
        Index("ix_model_probe_tenant_model", "tenant_id", "model_id"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    provider_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(f"{SCHEMA}.model_provider.id", ondelete="CASCADE"),
        nullable=False,
    )
    model_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.model.id", ondelete="CASCADE")
    )
    verdict: Mapped[ProbeVerdict] = mapped_column(
        Enum(ProbeVerdict, native_enum=False, length=32), nullable=False
    )
    status_code: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    observed_models: Mapped[list[str] | None] = mapped_column(JSONB)
    observed_model_name: Mapped[str | None] = mapped_column(String(160))
    error_code: Mapped[str | None] = mapped_column(String(64))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class Prompt(Base, IdMixin, TimestampMixin):
    __tablename__ = "prompt"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_prompt_tenant_id_code"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[PromptStatus] = mapped_column(
        Enum(PromptStatus, native_enum=False, length=32), nullable=False, default=PromptStatus.ACTIVE
    )


class PromptVersion(Base, IdMixin, CreatedAtMixin):
    """版本一经写入不可修改；对比与快照都指向具体版本行。"""

    __tablename__ = "prompt_version"
    __table_args__ = (
        UniqueConstraint("prompt_id", "version_no", name="uq_prompt_version_prompt_id_version_no"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    prompt_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.prompt.id", ondelete="CASCADE"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    messages: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    variables: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class McpServer(Base, IdMixin, TimestampMixin):
    """MCP 接入点登记行：一套连接配置的复用锚点。

    删除只写 deleted_at 墓碑，编码随之释放；探活记录因外键而保留。
    """

    __tablename__ = "mcp_server"
    __table_args__ = (
        # 与 tool 一致：唯一性只约束未删除的行，删除后同一 code 可立即复用。
        Index(
            "uq_mcp_server_tenant_id_code_active",
            "tenant_id",
            "code",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_mcp_server_deleted_at",
            "deleted_at",
            postgresql_where=text("deleted_at IS NOT NULL"),
        ),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # 连接字段与 MCP 工具 spec 的同名字段结构完全一致，导入时可浅拷贝。
    transport: Mapped[str] = mapped_column(String(32), nullable=False, default="streamable_http")
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    auth: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    headers: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    timeout_s: Mapped[float] = mapped_column(Float, nullable=False, default=15.0)
    status: Mapped[McpServerStatus] = mapped_column(
        Enum(McpServerStatus, native_enum=False, length=32),
        nullable=False,
        default=McpServerStatus.ACTIVE,
    )
    # 非空即视为已删除；探活失败不改这一列，也不改 status。
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class McpServerProbe(Base, IdMixin, CreatedAtMixin):
    """接入点探活记录：只追加，列表与详情按时间取最近一条。"""

    __tablename__ = "mcp_server_probe"
    __table_args__ = (
        Index("ix_mcp_server_probe_tenant_created", "tenant_id", "created_at"),
        Index("ix_mcp_server_probe_tenant_server", "tenant_id", "server_id"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    server_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(f"{SCHEMA}.mcp_server.id", ondelete="CASCADE"),
        nullable=False,
    )
    verdict: Mapped[McpProbeVerdict] = mapped_column(
        Enum(McpProbeVerdict, native_enum=False, length=32), nullable=False
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 只存截断摘要：远端原始响应体不出探活层
    error_summary: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class Tool(Base, IdMixin, TimestampMixin):
    """工具注册行。

    删除只写 deleted_at 墓碑，是终态且不回收：版本、授权、调用记录与 Agent
    版本快照都依赖这一行继续存在，物理删除会让这些弱引用永久悬空。
    """

    __tablename__ = "tool"
    __table_args__ = (
        # 编码在删除后立即释放，唯一性只约束未删除的行。
        Index(
            "uq_tool_tenant_id_code_active",
            "tenant_id",
            "code",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # 按墓碑扫描的成本只与墓碑数相关；默认查询都带 deleted_at is null。
        Index(
            "ix_tool_deleted_at",
            "deleted_at",
            postgresql_where=text("deleted_at IS NOT NULL"),
        ),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    type: Mapped[ToolType] = mapped_column(
        Enum(ToolType, native_enum=False, length=32), nullable=False, default=ToolType.HTTP
    )
    status: Mapped[ToolStatus] = mapped_column(
        Enum(ToolStatus, native_enum=False, length=32), nullable=False, default=ToolStatus.ACTIVE
    )
    # 非空即视为已删除；删除不改 status，保证「停用」与「已删除」正交。
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 来源接入点：仅批量导入写入，接入点被删后置空而不影响工具与版本。
    mcp_server_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.mcp_server.id", ondelete="SET NULL")
    )


class ToolVersion(Base, IdMixin, CreatedAtMixin):
    __tablename__ = "tool_version"
    __table_args__ = (
        UniqueConstraint("tool_id", "version_no", name="uq_tool_version_tool_id_version_no"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    tool_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.tool.id", ondelete="CASCADE"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    spec: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    risk_level: Mapped[RiskLevel] = mapped_column(
        Enum(RiskLevel, native_enum=False, length=32), nullable=False, default=RiskLevel.READ_ONLY
    )
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ToolGrant(Base, IdMixin, CreatedAtMixin):
    """租户内对某个工具的调用授权；没有授权不允许被 Agent 引用。"""

    __tablename__ = "tool_grant"
    __table_args__ = (
        UniqueConstraint("tenant_id", "tool_id", name="uq_tool_grant_tenant_id_tool_id"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    tool_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.tool.id", ondelete="CASCADE"), nullable=False
    )
    granted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class Skill(Base, IdMixin, TimestampMixin):
    """Skill 逻辑身份：编码、名称、面向模型的触发描述、负责人、标签与状态。

    删除只写 deleted_at 墓碑，编码随之释放；历史版本与授权行保留，
    供已生成的 Agent 版本继续追溯。
    """

    __tablename__ = "skill"
    __table_args__ = (
        Index(
            "uq_skill_tenant_id_code_active",
            "tenant_id",
            "code",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_skill_deleted_at",
            "deleted_at",
            postgresql_where=text("deleted_at IS NOT NULL"),
        ),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    # 面向模型的触发描述：必填且不得为空白，模型只能依据它判断何时使用该 Skill
    description: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[SkillStatus] = mapped_column(
        Enum(SkillStatus, native_enum=False, length=32),
        nullable=False,
        default=SkillStatus.DRAFT,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class SkillVersion(Base, IdMixin, CreatedAtMixin):
    """Skill 版本不可变：正文、工具引用、加载模式与风险聚合随版本固化。"""

    __tablename__ = "skill_version"
    __table_args__ = (
        UniqueConstraint("skill_id", "version_no", name="uq_skill_version_skill_id_version_no"),
        UniqueConstraint("skill_id", "config_hash", name="uq_skill_version_skill_id_config_hash"),
        Index(
            "ix_skill_version_tool_refs",
            "tool_refs",
            postgresql_using="gin",
            postgresql_ops={"tool_refs": "jsonb_path_ops"},
        ),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    skill_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.skill.id", ondelete="CASCADE"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # tool_refs: [{tool_id, tool_code, tool_version_id, version_no, risk_level}]
    tool_refs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    load_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="always")
    risk_level: Mapped[RiskLevel] = mapped_column(
        Enum(RiskLevel, native_enum=False, length=32), nullable=False, default=RiskLevel.READ_ONLY
    )
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))


class SkillGrant(Base, IdMixin, CreatedAtMixin):
    """租户内对某个 Skill 的使用授权；没有授权不允许被 Agent 引用。"""

    __tablename__ = "skill_grant"
    __table_args__ = (
        UniqueConstraint("tenant_id", "skill_id", name="uq_skill_grant_tenant_id_skill_id"),
        {"schema": SCHEMA},
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    skill_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey(f"{SCHEMA}.skill.id", ondelete="CASCADE"), nullable=False
    )
    granted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
