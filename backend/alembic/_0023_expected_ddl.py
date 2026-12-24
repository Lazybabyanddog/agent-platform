# 由当前模型生成的单组织基线 DDL（仅用于 0023 重建，勿手改）
EXPECTED_DDL: dict[str, list[str]] = {
    "agent": [
        """CREATE TABLE agent.agent (
	code VARCHAR(64) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	description TEXT, 
	type VARCHAR(32) NOT NULL, 
	owner_id UUID, 
	tags JSONB NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	deleted_at TIMESTAMP WITH TIME ZONE, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_agent PRIMARY KEY (id)
);
CREATE INDEX ix_agent_deleted_at ON agent.agent (deleted_at);
CREATE UNIQUE INDEX uq_agent_code_active ON agent.agent (code) WHERE deleted_at IS NULL;""",
        """CREATE TABLE agent.agent_version (
	agent_id UUID NOT NULL, 
	version_no INTEGER NOT NULL, 
	snapshot_schema_version INTEGER NOT NULL, 
	snapshot JSONB NOT NULL, 
	config_hash VARCHAR(64) NOT NULL, 
	note VARCHAR(500), 
	created_by UUID, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_agent_version PRIMARY KEY (id), 
	CONSTRAINT uq_agent_version_agent_id_version_no UNIQUE (agent_id, version_no), 
	CONSTRAINT fk_agent_version_agent_id_agent FOREIGN KEY(agent_id) REFERENCES agent.agent (id) ON DELETE CASCADE
);""",
        """CREATE TABLE agent.agent_release (
	agent_id UUID NOT NULL, 
	agent_version_id UUID NOT NULL, 
	env VARCHAR(32) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	released_by UUID, 
	released_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_agent_release PRIMARY KEY (id), 
	CONSTRAINT fk_agent_release_agent_id_agent FOREIGN KEY(agent_id) REFERENCES agent.agent (id) ON DELETE CASCADE, 
	CONSTRAINT fk_agent_release_agent_version_id_agent_version FOREIGN KEY(agent_version_id) REFERENCES agent.agent_version (id) ON DELETE RESTRICT
);
CREATE INDEX ix_agent_release_agent_env_released ON agent.agent_release (agent_id, env, released_at);""",
        """CREATE TABLE agent.agent_version_binding (
	agent_version_id UUID NOT NULL, 
	role VARCHAR(32) NOT NULL, 
	resource_type VARCHAR(32) NOT NULL, 
	resource_id UUID NOT NULL, 
	resource_version_id UUID, 
	overrides JSONB NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_agent_version_binding PRIMARY KEY (id), 
	CONSTRAINT uq_agent_version_binding_role_resource UNIQUE (agent_version_id, role, resource_id), 
	CONSTRAINT fk_agent_version_binding_agent_version_id_agent_version FOREIGN KEY(agent_version_id) REFERENCES agent.agent_version (id) ON DELETE CASCADE
);""",
        """CREATE TABLE agent.agent_release_pointer (
	agent_id UUID NOT NULL, 
	env VARCHAR(32) NOT NULL, 
	release_id UUID NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_agent_release_pointer PRIMARY KEY (agent_id, env), 
	CONSTRAINT fk_agent_release_pointer_agent_id_agent FOREIGN KEY(agent_id) REFERENCES agent.agent (id) ON DELETE CASCADE, 
	CONSTRAINT fk_agent_release_pointer_release_id_agent_release FOREIGN KEY(release_id) REFERENCES agent.agent_release (id) ON DELETE RESTRICT
);""",
    ],
    "catalog": [
        """CREATE TABLE catalog.mcp_server (
	code VARCHAR(64) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	description TEXT, 
	transport VARCHAR(32) NOT NULL, 
	url VARCHAR(1024) NOT NULL, 
	auth JSONB NOT NULL, 
	headers JSONB NOT NULL, 
	timeout_s FLOAT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	deleted_at TIMESTAMP WITH TIME ZONE, 
	created_by UUID, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_mcp_server PRIMARY KEY (id)
);
CREATE INDEX ix_mcp_server_deleted_at ON catalog.mcp_server (deleted_at) WHERE deleted_at IS NOT NULL;
CREATE UNIQUE INDEX uq_mcp_server_code_active ON catalog.mcp_server (code) WHERE deleted_at IS NULL;""",
        """CREATE TABLE catalog.model_provider (
	name VARCHAR(120) NOT NULL, 
	adapter VARCHAR(64) NOT NULL, 
	base_url VARCHAR(512) NOT NULL, 
	region VARCHAR(32), 
	secret_ref_id UUID, 
	status VARCHAR(32) NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_model_provider PRIMARY KEY (id)
);""",
        """CREATE TABLE catalog.prompt (
	code VARCHAR(64) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	description TEXT, 
	status VARCHAR(32) NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_prompt PRIMARY KEY (id), 
	CONSTRAINT uq_prompt_code UNIQUE (code)
);""",
        """CREATE TABLE catalog.skill (
	code VARCHAR(64) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	description TEXT NOT NULL, 
	owner_id UUID, 
	tags JSONB NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	deleted_at TIMESTAMP WITH TIME ZONE, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_skill PRIMARY KEY (id)
);
CREATE INDEX ix_skill_deleted_at ON catalog.skill (deleted_at) WHERE deleted_at IS NOT NULL;
CREATE UNIQUE INDEX uq_skill_code_active ON catalog.skill (code) WHERE deleted_at IS NULL;""",
        """CREATE TABLE catalog.mcp_server_probe (
	server_id UUID NOT NULL, 
	verdict VARCHAR(32) NOT NULL, 
	latency_ms INTEGER NOT NULL, 
	tool_count INTEGER NOT NULL, 
	error_summary VARCHAR(200), 
	created_by UUID, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_mcp_server_probe PRIMARY KEY (id), 
	CONSTRAINT fk_mcp_server_probe_server_id_mcp_server FOREIGN KEY(server_id) REFERENCES catalog.mcp_server (id) ON DELETE CASCADE
);
CREATE INDEX ix_mcp_server_probe_created ON catalog.mcp_server_probe (created_at);
CREATE INDEX ix_mcp_server_probe_server ON catalog.mcp_server_probe (server_id);""",
        """CREATE TABLE catalog.model (
	provider_id UUID NOT NULL, 
	code VARCHAR(64) NOT NULL, 
	model_name VARCHAR(160) NOT NULL, 
	ctx_window INTEGER, 
	modalities JSONB NOT NULL, 
	capabilities JSONB NOT NULL, 
	param_template JSONB NOT NULL, 
	price JSONB NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_model PRIMARY KEY (id), 
	CONSTRAINT uq_model_code UNIQUE (code), 
	CONSTRAINT fk_model_provider_id_model_provider FOREIGN KEY(provider_id) REFERENCES catalog.model_provider (id) ON DELETE RESTRICT
);""",
        """CREATE TABLE catalog.prompt_version (
	prompt_id UUID NOT NULL, 
	version_no INTEGER NOT NULL, 
	messages JSONB NOT NULL, 
	variables JSONB NOT NULL, 
	config_hash VARCHAR(64) NOT NULL, 
	note VARCHAR(500), 
	created_by UUID, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_prompt_version PRIMARY KEY (id), 
	CONSTRAINT uq_prompt_version_prompt_id_version_no UNIQUE (prompt_id, version_no), 
	CONSTRAINT fk_prompt_version_prompt_id_prompt FOREIGN KEY(prompt_id) REFERENCES catalog.prompt (id) ON DELETE CASCADE
);""",
        """CREATE TABLE catalog.skill_grant (
	skill_id UUID NOT NULL, 
	granted_by UUID, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_skill_grant PRIMARY KEY (id), 
	CONSTRAINT uq_skill_grant_skill_id UNIQUE (skill_id), 
	CONSTRAINT fk_skill_grant_skill_id_skill FOREIGN KEY(skill_id) REFERENCES catalog.skill (id) ON DELETE CASCADE
);""",
        """CREATE TABLE catalog.skill_version (
	skill_id UUID NOT NULL, 
	version_no INTEGER NOT NULL, 
	body TEXT NOT NULL, 
	tool_refs JSONB NOT NULL, 
	load_mode VARCHAR(32) NOT NULL, 
	risk_level VARCHAR(32) NOT NULL, 
	config_hash VARCHAR(64) NOT NULL, 
	note VARCHAR(500), 
	created_by UUID, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_skill_version PRIMARY KEY (id), 
	CONSTRAINT uq_skill_version_skill_id_version_no UNIQUE (skill_id, version_no), 
	CONSTRAINT uq_skill_version_skill_id_config_hash UNIQUE (skill_id, config_hash), 
	CONSTRAINT fk_skill_version_skill_id_skill FOREIGN KEY(skill_id) REFERENCES catalog.skill (id) ON DELETE CASCADE
);
CREATE INDEX ix_skill_version_tool_refs ON catalog.skill_version USING gin (tool_refs jsonb_path_ops);""",
        """CREATE TABLE catalog.tool (
	code VARCHAR(64) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	description TEXT, 
	type VARCHAR(32) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	deleted_at TIMESTAMP WITH TIME ZONE, 
	mcp_server_id UUID, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_tool PRIMARY KEY (id), 
	CONSTRAINT fk_tool_mcp_server_id_mcp_server FOREIGN KEY(mcp_server_id) REFERENCES catalog.mcp_server (id) ON DELETE SET NULL
);
CREATE INDEX ix_tool_deleted_at ON catalog.tool (deleted_at) WHERE deleted_at IS NOT NULL;
CREATE UNIQUE INDEX uq_tool_code_active ON catalog.tool (code) WHERE deleted_at IS NULL;""",
        """CREATE TABLE catalog.model_probe (
	provider_id UUID NOT NULL, 
	model_id UUID, 
	verdict VARCHAR(32) NOT NULL, 
	status_code INTEGER, 
	latency_ms INTEGER NOT NULL, 
	observed_models JSONB, 
	observed_model_name VARCHAR(160), 
	error_code VARCHAR(64), 
	actor_id UUID, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_model_probe PRIMARY KEY (id), 
	CONSTRAINT fk_model_probe_provider_id_model_provider FOREIGN KEY(provider_id) REFERENCES catalog.model_provider (id) ON DELETE CASCADE, 
	CONSTRAINT fk_model_probe_model_id_model FOREIGN KEY(model_id) REFERENCES catalog.model (id) ON DELETE CASCADE
);
CREATE INDEX ix_model_probe_created ON catalog.model_probe (created_at);
CREATE INDEX ix_model_probe_model ON catalog.model_probe (model_id);""",
        """CREATE TABLE catalog.tool_grant (
	tool_id UUID NOT NULL, 
	granted_by UUID, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_tool_grant PRIMARY KEY (id), 
	CONSTRAINT uq_tool_grant_tool_id UNIQUE (tool_id), 
	CONSTRAINT fk_tool_grant_tool_id_tool FOREIGN KEY(tool_id) REFERENCES catalog.tool (id) ON DELETE CASCADE
);""",
        """CREATE TABLE catalog.tool_version (
	tool_id UUID NOT NULL, 
	version_no INTEGER NOT NULL, 
	spec JSONB NOT NULL, 
	risk_level VARCHAR(32) NOT NULL, 
	config_hash VARCHAR(64) NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_tool_version PRIMARY KEY (id), 
	CONSTRAINT uq_tool_version_tool_id_version_no UNIQUE (tool_id, version_no), 
	CONSTRAINT fk_tool_version_tool_id_tool FOREIGN KEY(tool_id) REFERENCES catalog.tool (id) ON DELETE CASCADE
);""",
    ],
    "execution": [
        """CREATE TABLE execution.worker_instance (
	worker_id VARCHAR(128) NOT NULL, 
	hostname VARCHAR(256) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	max_concurrency INTEGER NOT NULL, 
	running_count INTEGER DEFAULT '0' NOT NULL, 
	cpu_usage NUMERIC(5, 2), 
	memory_usage NUMERIC(5, 2), 
	last_heartbeat TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_worker_instance PRIMARY KEY (id), 
	CONSTRAINT uq_worker_instance_worker_id UNIQUE (worker_id)
);
CREATE INDEX ix_worker_instance_status_heartbeat ON execution.worker_instance (status, last_heartbeat);""",
        """CREATE TABLE execution.execution_session (
	agent_id UUID NOT NULL, 
	env VARCHAR(16) NOT NULL, 
	session_key VARCHAR(128) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	agent_release_id UUID, 
	agent_version_id UUID, 
	preview_snapshot JSONB, 
	title VARCHAR(120), 
	turn_count INTEGER DEFAULT '0' NOT NULL, 
	created_by UUID, 
	status VARCHAR(16) DEFAULT 'IDLE' NOT NULL, 
	busy_since TIMESTAMP WITH TIME ZONE, 
	lease_expires_at TIMESTAMP WITH TIME ZONE, 
	heartbeat_at TIMESTAMP WITH TIME ZONE, 
	last_active_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	deleted_at TIMESTAMP WITH TIME ZONE, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_execution_session PRIMARY KEY (id), 
	CONSTRAINT ck_execution_session_session_binding_matches_kind CHECK ((kind = 'INVOKE' AND agent_release_id IS NOT NULL AND agent_version_id IS NOT NULL AND preview_snapshot IS NULL) OR (kind = 'PREVIEW' AND agent_release_id IS NULL AND agent_version_id IS NULL AND preview_snapshot IS NOT NULL)), 
	CONSTRAINT fk_execution_session_agent_id_agent FOREIGN KEY(agent_id) REFERENCES agent.agent (id) ON DELETE CASCADE, 
	CONSTRAINT fk_execution_session_agent_release_id_agent_release FOREIGN KEY(agent_release_id) REFERENCES agent.agent_release (id) ON DELETE RESTRICT, 
	CONSTRAINT fk_execution_session_agent_version_id_agent_version FOREIGN KEY(agent_version_id) REFERENCES agent.agent_version (id) ON DELETE RESTRICT
);
CREATE INDEX ix_execution_session_agent_active ON execution.execution_session (agent_id, last_active_at);
CREATE INDEX ix_execution_session_agent_owner_active ON execution.execution_session (agent_id, kind, created_by, last_active_at);
CREATE INDEX ix_execution_session_deleted_at ON execution.execution_session (deleted_at) WHERE deleted_at IS NOT NULL;
CREATE INDEX ix_execution_session_expires_at ON execution.execution_session (expires_at);
CREATE UNIQUE INDEX uq_execution_session_scope_active ON execution.execution_session (agent_id, env, kind, session_key) WHERE deleted_at IS NULL;""",
        """CREATE TABLE execution.run (
	agent_id UUID NOT NULL, 
	kind VARCHAR(16) DEFAULT 'INVOKE' NOT NULL, 
	agent_release_id UUID, 
	agent_version_id UUID, 
	execution_session_id UUID, 
	preview_snapshot JSONB, 
	config_hash VARCHAR(64), 
	env VARCHAR(16) NOT NULL, 
	caller_type VARCHAR(16) NOT NULL, 
	caller_id UUID NOT NULL, 
	session_id VARCHAR(128), 
	input JSONB NOT NULL, 
	applied_skills JSONB, 
	status VARCHAR(16) NOT NULL, 
	trace_id VARCHAR(36) NOT NULL, 
	started_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	finished_at TIMESTAMP WITH TIME ZONE, 
	error JSONB, 
	worker_id VARCHAR(128), 
	attempt_no INTEGER DEFAULT '0' NOT NULL, 
	lease_expires_at TIMESTAMP WITH TIME ZONE, 
	heartbeat_at TIMESTAMP WITH TIME ZONE, 
	cancel_requested_at TIMESTAMP WITH TIME ZONE, 
	cancel_reason VARCHAR(256), 
	queued_at TIMESTAMP WITH TIME ZONE, 
	dispatched_at TIMESTAMP WITH TIME ZONE, 
	id UUID NOT NULL, 
	CONSTRAINT pk_run PRIMARY KEY (id), 
	CONSTRAINT ck_run_run_binding_matches_kind CHECK ((kind = 'INVOKE' AND agent_release_id IS NOT NULL AND agent_version_id IS NOT NULL AND preview_snapshot IS NULL) OR (kind = 'PREVIEW' AND agent_release_id IS NULL AND agent_version_id IS NULL AND preview_snapshot IS NOT NULL)), 
	CONSTRAINT fk_run_agent_release_id_agent_release FOREIGN KEY(agent_release_id) REFERENCES agent.agent_release (id) ON DELETE RESTRICT, 
	CONSTRAINT fk_run_agent_version_id_agent_version FOREIGN KEY(agent_version_id) REFERENCES agent.agent_version (id) ON DELETE RESTRICT, 
	CONSTRAINT fk_run_execution_session_id_execution_session FOREIGN KEY(execution_session_id) REFERENCES execution.execution_session (id) ON DELETE SET NULL
);
CREATE INDEX ix_run_agent_kind_started ON execution.run (agent_id, kind, started_at);
CREATE INDEX ix_run_agent_started ON execution.run (agent_id, started_at);
CREATE INDEX ix_run_trace ON execution.run (trace_id);""",
        """CREATE TABLE execution.checkpoint_ref (
	run_id UUID NOT NULL, 
	thread_id VARCHAR(128) NOT NULL, 
	checkpoint_id VARCHAR(128) NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_checkpoint_ref PRIMARY KEY (id), 
	CONSTRAINT uq_checkpoint_ref_run_id UNIQUE (run_id), 
	CONSTRAINT fk_checkpoint_ref_run_id_run FOREIGN KEY(run_id) REFERENCES execution.run (id) ON DELETE CASCADE
);""",
        """CREATE TABLE execution.execution_event (
	run_id UUID NOT NULL, 
	seq INTEGER NOT NULL, 
	type VARCHAR(64) NOT NULL, 
	payload JSONB NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_execution_event PRIMARY KEY (id), 
	CONSTRAINT uq_execution_event_run_id_seq UNIQUE (run_id, seq), 
	CONSTRAINT fk_execution_event_run_id_run FOREIGN KEY(run_id) REFERENCES execution.run (id) ON DELETE CASCADE
);
CREATE INDEX ix_execution_event_run_seq ON execution.execution_event (run_id, seq);""",
    ],
    "insight": [
        """CREATE TABLE insight.run_metric_bucket (
	agent_id UUID NOT NULL, 
	bucket_start TIMESTAMP WITH TIME ZONE NOT NULL, 
	bucket_minutes INTEGER NOT NULL, 
	total INTEGER NOT NULL, 
	succeeded INTEGER NOT NULL, 
	failed INTEGER NOT NULL, 
	sessions INTEGER NOT NULL, 
	input_tokens INTEGER NOT NULL, 
	output_tokens INTEGER NOT NULL, 
	p50_latency_ms NUMERIC(18, 2), 
	p95_latency_ms NUMERIC(18, 2), 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_run_metric_bucket PRIMARY KEY (id), 
	CONSTRAINT uq_run_metric_bucket_key UNIQUE (agent_id, bucket_start, bucket_minutes)
);
CREATE INDEX ix_run_metric_bucket_start ON insight.run_metric_bucket (bucket_start);""",
        """CREATE TABLE insight.llm_call (
	run_id UUID NOT NULL, 
	trace_id VARCHAR(128) NOT NULL, 
	span_id VARCHAR(32) NOT NULL, 
	parent_span_id VARCHAR(32), 
	model_id UUID NOT NULL, 
	model_name VARCHAR(200) NOT NULL, 
	input_tokens INTEGER NOT NULL, 
	output_tokens INTEGER NOT NULL, 
	cost_estimate NUMERIC(18, 8), 
	latency_ms INTEGER NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	error_code VARCHAR(64), 
	tool_count INTEGER, 
	request_summary JSONB NOT NULL, 
	response_summary JSONB NOT NULL, 
	request_body JSONB, 
	response_body TEXT, 
	started_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	ended_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_llm_call PRIMARY KEY (id), 
	CONSTRAINT fk_llm_call_run_id_run FOREIGN KEY(run_id) REFERENCES execution.run (id) ON DELETE CASCADE
);
CREATE INDEX ix_llm_call_run_started ON insight.llm_call (run_id, started_at);
CREATE INDEX ix_llm_call_trace ON insight.llm_call (trace_id);""",
        """CREATE TABLE insight.node_span (
	run_id UUID NOT NULL, 
	trace_id VARCHAR(128) NOT NULL, 
	span_id VARCHAR(32) NOT NULL, 
	parent_span_id VARCHAR(32), 
	node_name VARCHAR(64) NOT NULL, 
	seq INTEGER NOT NULL, 
	retry_no INTEGER NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	io_summary JSONB NOT NULL, 
	started_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	ended_at TIMESTAMP WITH TIME ZONE, 
	latency_ms INTEGER, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_node_span PRIMARY KEY (id), 
	CONSTRAINT fk_node_span_run_id_run FOREIGN KEY(run_id) REFERENCES execution.run (id) ON DELETE CASCADE
);
CREATE INDEX ix_node_span_run_seq ON insight.node_span (run_id, seq);
CREATE INDEX ix_node_span_trace ON insight.node_span (trace_id);""",
        """CREATE TABLE insight.tool_call (
	run_id UUID NOT NULL, 
	trace_id VARCHAR(128) NOT NULL, 
	span_id VARCHAR(32) NOT NULL, 
	parent_span_id VARCHAR(32), 
	tool_id UUID, 
	tool_code VARCHAR(96) NOT NULL, 
	tool_version_id UUID NOT NULL, 
	request_digest VARCHAR(64) NOT NULL, 
	response_digest VARCHAR(64) NOT NULL, 
	request_summary JSONB NOT NULL, 
	response_summary JSONB NOT NULL, 
	request_body JSONB, 
	response_body JSONB, 
	latency_ms INTEGER NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	error_code VARCHAR(64), 
	error_message TEXT, 
	started_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	ended_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_tool_call PRIMARY KEY (id), 
	CONSTRAINT fk_tool_call_run_id_run FOREIGN KEY(run_id) REFERENCES execution.run (id) ON DELETE CASCADE
);
CREATE INDEX ix_tool_call_run_started ON insight.tool_call (run_id, started_at);
CREATE INDEX ix_tool_call_tool_started ON insight.tool_call (tool_id, started_at);
CREATE INDEX ix_tool_call_trace ON insight.tool_call (trace_id);""",
    ],
    "platform": [
        """CREATE TABLE platform.api_key (
	key_id VARCHAR(64) NOT NULL, 
	secret_hash VARCHAR(128) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	scopes JSONB NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE, 
	status VARCHAR(32) NOT NULL, 
	last_used_at TIMESTAMP WITH TIME ZONE, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_api_key PRIMARY KEY (id), 
	CONSTRAINT uq_api_key_key_id UNIQUE (key_id), 
	CONSTRAINT ck_api_key_key_id_min_len CHECK (length(key_id) >= 8)
);""",
        """CREATE TABLE platform.audit_log (
	actor_type VARCHAR(32) NOT NULL, 
	actor_id UUID, 
	action VARCHAR(96) NOT NULL, 
	resource_type VARCHAR(64) NOT NULL, 
	resource_id UUID, 
	result VARCHAR(32) NOT NULL, 
	detail JSONB, 
	trace_id VARCHAR(128), 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_audit_log PRIMARY KEY (id)
);
CREATE INDEX ix_audit_log_created ON platform.audit_log (created_at);
CREATE INDEX ix_audit_log_resource ON platform.audit_log (resource_type, resource_id);
CREATE INDEX ix_audit_log_resource_id ON platform.audit_log (resource_id);""",
        """CREATE TABLE platform.department (
	parent_id UUID, 
	name VARCHAR(120) NOT NULL, 
	sort INTEGER NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_department PRIMARY KEY (id), 
	CONSTRAINT fk_department_parent_id_department FOREIGN KEY(parent_id) REFERENCES platform.department (id) ON DELETE RESTRICT
);
CREATE INDEX ix_department_parent_id ON platform.department (parent_id);
CREATE UNIQUE INDEX uq_department_parent_name ON platform.department (parent_id, name) WHERE parent_id IS NOT NULL;
CREATE UNIQUE INDEX uq_department_root_name ON platform.department (name) WHERE parent_id IS NULL;""",
        """CREATE TABLE platform.outbox_event (
	event_type VARCHAR(96) NOT NULL, 
	payload JSONB NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	attempts INTEGER NOT NULL, 
	next_attempt_at TIMESTAMP WITH TIME ZONE, 
	sent_at TIMESTAMP WITH TIME ZONE, 
	last_error TEXT, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_outbox_event PRIMARY KEY (id)
);
CREATE INDEX ix_outbox_event_status_next_attempt ON platform.outbox_event (status, next_attempt_at);""",
        """CREATE TABLE platform.permission (
	code VARCHAR(96) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	resource_type VARCHAR(64) NOT NULL, 
	action VARCHAR(64) NOT NULL, 
	id UUID NOT NULL, 
	CONSTRAINT pk_permission PRIMARY KEY (id), 
	CONSTRAINT uq_permission_code UNIQUE (code)
);""",
        """CREATE TABLE platform.role (
	code VARCHAR(64) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	builtin BOOLEAN NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_role PRIMARY KEY (id), 
	CONSTRAINT uq_role_code UNIQUE (code)
);""",
        """CREATE TABLE platform.secret_ref (
	code VARCHAR(64) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	category VARCHAR(16), 
	backend VARCHAR(32) NOT NULL, 
	ciphertext TEXT NOT NULL, 
	key_version INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_secret_ref PRIMARY KEY (id), 
	CONSTRAINT uq_secret_ref_code UNIQUE (code), 
	CONSTRAINT uq_secret_ref_name UNIQUE (name)
);""",
        """CREATE TABLE platform.role_permission (
	role_id UUID NOT NULL, 
	permission_id UUID NOT NULL, 
	CONSTRAINT pk_role_permission PRIMARY KEY (role_id, permission_id), 
	CONSTRAINT fk_role_permission_role_id_role FOREIGN KEY(role_id) REFERENCES platform.role (id) ON DELETE CASCADE, 
	CONSTRAINT fk_role_permission_permission_id_permission FOREIGN KEY(permission_id) REFERENCES platform.permission (id) ON DELETE CASCADE
);""",
        """CREATE TABLE platform.user_account (
	email VARCHAR(320) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	display_name VARCHAR(120) NOT NULL, 
	department_id UUID, 
	status VARCHAR(32) NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_user_account PRIMARY KEY (id), 
	CONSTRAINT uq_user_account_email UNIQUE (email), 
	CONSTRAINT fk_user_account_department_id_department FOREIGN KEY(department_id) REFERENCES platform.department (id) ON DELETE SET NULL
);
CREATE INDEX ix_user_account_department_id ON platform.user_account (department_id);""",
        """CREATE TABLE platform.user_role (
	user_id UUID NOT NULL, 
	role_id UUID NOT NULL, 
	id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_user_role PRIMARY KEY (id), 
	CONSTRAINT uq_user_role_user_id_role_id UNIQUE (user_id, role_id), 
	CONSTRAINT fk_user_role_role_id_role FOREIGN KEY(role_id) REFERENCES platform.role (id) ON DELETE CASCADE
);
CREATE INDEX ix_user_role_user_id ON platform.user_role (user_id);""",
    ],
}
