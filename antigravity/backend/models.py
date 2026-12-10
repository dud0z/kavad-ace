from __future__ import annotations

import datetime
from typing import Any
from sqlalchemy import (
    BigInteger, Integer, String, Text, Boolean, DateTime, Float, ForeignKey, JSON,
    CheckConstraint, DefaultClause, ForeignKeyConstraint, Index, UniqueConstraint, text, event, inspect
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from database import Base


def utcnow() -> datetime.datetime:
    """Naive UTC timestamp (DB 저장용). API 응답에서는 UTC('Z')로 직렬화된다."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


class PathogenProfile(Base):
    __tablename__ = "pathogen_profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)  # e.g., "Target Profile A"
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)  # e.g., "TARGET-A", "TARGET-B"
    version: Mapped[str] = mapped_column(String(20), default="1.0.0", nullable=True)
    target_protein: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g., "Hemagglutinin (HA)", "Spike (S)"
    collection_rules_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)  # NCBI 검색식 빌더 입력 (organism, gene, protein_name, length_range ...)
    structure_rules_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)   # RCSB 검색 조건 (query, max_resolution, methods)
    host_categories_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)   # raw text to 17 standard category mapping rules
    cvv_config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)        # Candidate reference sequences
    hla_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)               # Target HLA alleles
    clustering_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)        # clustering params
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)

    projects: Mapped[list["Project"]] = relationship("Project", back_populates="profile")


class Project(Base):
    __tablename__ = "project"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    pathogen_profile_id: Mapped[int] = mapped_column(Integer, ForeignKey("pathogen_profile.id"), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_name: Mapped[str] = mapped_column(String(100), default="Researcher", nullable=True)
    owner_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="ACTIVE", nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)

    profile: Mapped["PathogenProfile"] = relationship("PathogenProfile", back_populates="projects")
    runs: Mapped[list["AnalysisRun"]] = relationship("AnalysisRun", back_populates="project", cascade="all, delete-orphan")


class AnalysisRun(Base):
    __tablename__ = "analysis_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    project_id: Mapped[int] = mapped_column(Integer, ForeignKey("project.id"), nullable=False)
    profile_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)  # Rule 2: Immutable snapshot of pathogen_profile
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)          # Run specific params (host_overrides, latest job pointers)
    status: Mapped[str] = mapped_column(String(50), default="INITIALIZED", nullable=True)   # INITIALIZED, STEP1_COMPLETED, STEP2_COMPLETED, etc.
    started_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)
    completed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    project: Mapped["Project"] = relationship("Project", back_populates="runs")
    jobs: Mapped[list["Job"]] = relationship("Job", back_populates="run", cascade="all, delete-orphan")
    sequences: Mapped[list["Sequence"]] = relationship("Sequence", back_populates="run", cascade="all, delete-orphan")
    structures: Mapped[list["Structure"]] = relationship("Structure", back_populates="run", cascade="all, delete-orphan")
    approvals: Mapped[list["Approval"]] = relationship("Approval", back_populates="run", cascade="all, delete-orphan")
    uploads: Mapped[list["UploadFile"]] = relationship("UploadFile", back_populates="run", cascade="all, delete-orphan")
    epitopes: Mapped[list["EpitopePrediction"]] = relationship("EpitopePrediction", back_populates="run", cascade="all, delete-orphan")


class Job(Base):
    __tablename__ = "job"

    id: Mapped[str] = mapped_column(String(50), primary_key=True, index=True)  # J-YYYYMMDD-UUID
    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("analysis_run.id"), nullable=False)
    job_type: Mapped[str] = mapped_column(String(50), nullable=False)  # NCBI_COLLECT, ALIGNMENT, RCSB_SEARCH, CHAIN_EXTRACT
    status: Mapped[str] = mapped_column(String(30), default="QUEUED", nullable=True)  # QUEUED, RUNNING, SUCCEEDED, FAILED, CANCEL_REQUESTED, CANCELLED
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=True)          # 0 ~ 100
    worker: Mapped[str] = mapped_column(String(255), default="celery", nullable=True)
    heartbeat_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)  # 별도 워커의 생존 시각, API 재시작과 구분
    gpu_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    queued_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)
    started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    error_class: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)       # 요청 파라미터 (재시도 시 그대로 재사용)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)       # 실행 결과 요약 (건수, 엔진/도구 버전, 검색식 등 - Rule 2)
    retry_of: Mapped[str | None] = mapped_column(String(50), nullable=True)   # 재시도 원본 Job ID
    log_entries: Mapped[list["JobLog"]] = relationship("JobLog", order_by="JobLog.id", cascade="all, delete-orphan")

    @property
    def logs(self) -> str:
        return "".join(entry.message for entry in self.log_entries)

    @logs.setter
    def logs(self, value: str) -> None:
        self.log_entries = [JobLog(message=value)] if value else []

    run: Mapped["AnalysisRun"] = relationship("AnalysisRun", back_populates="jobs")
    artifacts: Mapped[list["Artifact"]] = relationship("Artifact", back_populates="job", cascade="all, delete-orphan")
    reservation: Mapped["ResourceReservation | None"] = relationship(
        "ResourceReservation", back_populates="job", uselist=False, cascade="all, delete-orphan",
    )


class JobExecution(Base):
    """작업당 한 번의 격리 실행과 검증된 종료 상태를 저장한다."""
    __tablename__ = "job_execution"

    job_id: Mapped[str] = mapped_column(String(50), ForeignKey("job.id", ondelete="CASCADE"), primary_key=True)
    attempt_token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    state: Mapped[str] = mapped_column(String(30), nullable=False, default="STARTING", server_default=text("'STARTING'"))
    worker_instance: Mapped[str] = mapped_column(String(64), nullable=False)
    worker_hostname: Mapped[str | None] = mapped_column(String(255), nullable=True)
    started_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    heartbeat_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    stop_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    identity_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    limits_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    __table_args__ = (
        CheckConstraint("state IN ('STARTING','RUNNING','STOPPING','EXITED','UNVERIFIED')", name="ck_job_execution_state"),
        CheckConstraint("(state = 'EXITED' AND ended_at IS NOT NULL) OR (state <> 'EXITED' AND ended_at IS NULL)",
                        name="ck_job_execution_ended_at"),
        Index("ix_job_execution_state", "state"),
    )


class JobDispatch(Base):
    """작업 커밋과 함께 남기고 전달 성공 뒤 완료하는 발행 대기 행이다."""
    __tablename__ = "job_dispatch"

    job_id: Mapped[str] = mapped_column(String(50), ForeignKey("job.id", ondelete="CASCADE"), primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    next_attempt_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    sent_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="ck_job_dispatch_attempts"),
        Index("ix_job_dispatch_pending", "sent_at", "next_attempt_at"),
    )


class ResourcePool(Base):
    """설정으로 초기화하는 단일 실행 풀의 용량과 예약 합계를 저장한다."""
    __tablename__ = "resource_pool"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default", server_default=text("'default'"))
    ram_capacity_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    ram_reserved_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))
    slot_capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    slots_reserved: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    grades_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    default_grade: Mapped[str] = mapped_column(String(32), nullable=False)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    runtime_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    __table_args__ = (
        CheckConstraint("id = 'default'", name="ck_resource_pool_singleton"),
        CheckConstraint("ram_capacity_bytes > 0", name="ck_resource_pool_ram_capacity"),
        CheckConstraint("ram_reserved_bytes >= 0 AND ram_reserved_bytes <= ram_capacity_bytes", name="ck_resource_pool_ram_reserved"),
        CheckConstraint("slot_capacity > 0", name="ck_resource_pool_slot_capacity"),
        CheckConstraint("slots_reserved >= 0 AND slots_reserved <= slot_capacity", name="ck_resource_pool_slots_reserved"),
        CheckConstraint("policy_version >= 1", name="ck_resource_pool_policy_version"),
    )


class ResourceDevice(Base):
    """장치 UUID별 사용 허용 상태와 마지막 관측값을 저장한다."""
    __tablename__ = "resource_device"

    uuid: Mapped[str] = mapped_column(String(80), primary_key=True)
    pool_id: Mapped[str] = mapped_column(String(32), ForeignKey("resource_pool.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    reserved_slots: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    telemetry_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    observed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (
        CheckConstraint("reserved_slots >= 0 AND reserved_slots <= 1", name="ck_resource_device_reserved_slots"),
    )


class ResourceReservation(Base):
    """작업의 자원 요구와 획득·해제 근거를 작업 수명에 맞춰 저장한다."""
    __tablename__ = "resource_reservation"

    job_id: Mapped[str] = mapped_column(String(50), ForeignKey("job.id", ondelete="CASCADE"), primary_key=True)
    pool_id: Mapped[str] = mapped_column(String(32), ForeignKey("resource_pool.id", ondelete="RESTRICT"), nullable=False)
    ram_grade: Mapped[str] = mapped_column(String(32), nullable=False)
    ram_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    gpu_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    resolved_platform: Mapped[str] = mapped_column(String(16), nullable=False)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="WAITING", server_default=text("'WAITING'"))
    wait_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason_since: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    gpu_uuid: Mapped[str | None] = mapped_column(String(80), ForeignKey("resource_device.uuid", ondelete="RESTRICT"), nullable=True)
    attempt_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    reserved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    released_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    job: Mapped["Job"] = relationship("Job", back_populates="reservation")
    __table_args__ = (
        CheckConstraint("ram_bytes > 0", name="ck_resource_reservation_ram_bytes"),
        CheckConstraint("policy_version >= 1", name="ck_resource_reservation_policy_version"),
        CheckConstraint("resolved_platform IN ('CPU','Reference','CUDA')", name="ck_resource_reservation_platform"),
        CheckConstraint("state IN ('WAITING','HELD','RELEASED','UNRUNNABLE')", name="ck_resource_reservation_state"),
        CheckConstraint("gpu_required OR gpu_uuid IS NULL", name="ck_resource_reservation_gpu_requirement"),
        CheckConstraint("state <> 'HELD' OR (reserved_at IS NOT NULL AND released_at IS NULL AND (NOT gpu_required OR gpu_uuid IS NOT NULL))",
                        name="ck_resource_reservation_held"),
        CheckConstraint("state <> 'RELEASED' OR released_at IS NOT NULL", name="ck_resource_reservation_released"),
        CheckConstraint("attempt_token IS NULL OR state IN ('HELD','RELEASED')", name="ck_resource_reservation_attempt_token"),
        Index("ix_resource_reservation_queue", "state", "requested_at", "job_id"),
        Index("uq_resource_reservation_held_gpu", "gpu_uuid", unique=True,
              postgresql_where=text("state = 'HELD' AND gpu_uuid IS NOT NULL"),
              sqlite_where=text("state = 'HELD' AND gpu_uuid IS NOT NULL")),
    )


class Sequence(Base):
    __tablename__ = "sequence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("analysis_run.id"), nullable=False)
    accession: Mapped[str | None] = mapped_column(String(100), index=True, nullable=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False)  # NCBI, GISAID
    sequence: Mapped[str] = mapped_column(Text, nullable=False)
    sequence_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)  # SHA256 of sequence for deduplication
    host_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    host_normalized: Mapped[str] = mapped_column(String(100), nullable=False)  # 17 standard category
    host_match: Mapped[str] = mapped_column(String(20), default="unmapped", nullable=True)    # profile | default | standard | manual | unmapped | empty
    collection_date: Mapped[str | None] = mapped_column(String(50), nullable=True)
    country: Mapped[str | None] = mapped_column(String(100), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)
    restricted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)  # True for GISAID data (Rule 4 / Slide 5)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)     # ADAPTER_MODE=mock fixture 데이터 여부
    origin_job_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    upload_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)

    run: Mapped["AnalysisRun"] = relationship("AnalysisRun", back_populates="sequences")


class Structure(Base):
    __tablename__ = "structure"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("analysis_run.id"), nullable=False)
    source: Mapped[str] = mapped_column(String(50), default="RCSB", nullable=True)  # RCSB, EXTRACTED
    pdb_id: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution: Mapped[float | None] = mapped_column(Float, nullable=True)
    experimental_method: Mapped[str | None] = mapped_column(String(100), nullable=True)
    chain_id: Mapped[str | None] = mapped_column(String(10), nullable=True)  # Chosen chain (승인 시 설정)
    is_representative: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)  # Approved by researcher
    artifact_path: Mapped[str | None] = mapped_column(String(500), nullable=True)  # Local PDB / mmCIF file path
    artifact_id: Mapped[int | None] = mapped_column(Integer, nullable=True)        # 다운로드된 구조 파일 Artifact
    file_format: Mapped[str] = mapped_column(String(10), default="pdb", nullable=True)     # pdb | cif
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)          # chains, entities, release_date, organisms ...
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)

    run: Mapped["AnalysisRun"] = relationship("AnalysisRun", back_populates="structures")


class Approval(Base):
    __tablename__ = "approval"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("analysis_run.id"), nullable=False)
    approval_type: Mapped[str] = mapped_column(String(50), nullable=False)  # REPRESENTATIVE_STRUCTURE, HOST_MAPPING, CVV_SELECTION
    object_type: Mapped[str] = mapped_column(String(50), nullable=False)    # Structure, HostRaw, Sequence
    object_id: Mapped[str] = mapped_column(String(255), nullable=False)
    decision: Mapped[str] = mapped_column(String(20), default="APPROVED", nullable=True)   # APPROVED, REJECTED, REVOKED
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)               # Researcher domain reason / notes
    user_name: Mapped[str] = mapped_column(String(100), default="Researcher", nullable=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)

    run: Mapped["AnalysisRun"] = relationship("AnalysisRun", back_populates="approvals")


class Artifact(Base):
    __tablename__ = "artifact"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    job_id: Mapped[str] = mapped_column(String(50), ForeignKey("job.id"), nullable=False)
    type: Mapped[str] = mapped_column(String(50), nullable=False)  # FASTA, METADATA_CSV, MSA, ALIGNMENT_JSON, STRUCTURE_FILE, PDB_CHAIN
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    original_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    integrity_status: Mapped[str] = mapped_column(String(30), default="VERIFIED", nullable=False, server_default=text("'VERIFIED'"))
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mime_type: Mapped[str] = mapped_column(String(100), default="text/plain", nullable=True)
    restricted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)

    job: Mapped["Job"] = relationship("Job", back_populates="artifacts")


class UploadFile(Base):
    __tablename__ = "upload_file"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("analysis_run.id"), nullable=False)
    type: Mapped[str] = mapped_column(String(50), default="GISAID", nullable=True)  # GISAID, REFERENCE
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    saved_path: Mapped[str] = mapped_column(String(500), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    restricted: Mapped[bool] = mapped_column(Boolean, default=True, nullable=True)  # GISAID files are restricted by default
    validation_status: Mapped[str] = mapped_column(String(50), default="PENDING", nullable=True)  # VALIDATED, COMMITTED, FAILED, DISCARDED
    total_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    valid_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    warning_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    validation_report_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)
    uploaded_by: Mapped[str] = mapped_column(String(100), default="Researcher", nullable=True)
    uploaded_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), nullable=True)
    uploaded_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)
    committed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    run: Mapped["AnalysisRun"] = relationship("AnalysisRun", back_populates="uploads")


class EpitopePrediction(Base):
    __tablename__ = "epitope_prediction"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("analysis_run.id"), nullable=False)
    epitope_type: Mapped[str] = mapped_column(String(20), nullable=False)   # B_CELL, T_CELL
    batch_id: Mapped[int] = mapped_column(ForeignKey("result_batch.id"), nullable=False)
    method: Mapped[str] = mapped_column(String(50), nullable=False)         # DiscoTope-3.0, MHCFlurry
    residue_number: Mapped[int] = mapped_column(Integer, nullable=False)
    residue_code_1: Mapped[str] = mapped_column(String(5), nullable=False)  # 1-letter amino acid
    score: Mapped[float] = mapped_column(Float, nullable=False)               # B-cell score or T-cell affinity/rank
    is_epitope: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=True)          # rsa, allele, percentile_rank, length, etc.
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=True)

    run: Mapped["AnalysisRun"] = relationship("AnalysisRun", back_populates="epitopes")


class ToolVersion(Base):
    """확인 근거가 같은 도구 버전은 하나의 불변 레코드로 공유한다."""
    __tablename__ = "tool_version"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    version: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    source: Mapped[str] = mapped_column(String(80), nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    recorded_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class RunToolVersion(Base):
    """분석 생성 시점의 API 환경. 생성 이후 덮어쓰지 않는다."""
    __tablename__ = "run_tool_version"

    run_id: Mapped[int] = mapped_column(ForeignKey("analysis_run.id", ondelete="CASCADE"), primary_key=True)
    tool_version_id: Mapped[int] = mapped_column(ForeignKey("tool_version.id"), primary_key=True)
    captured_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    adapter_mode: Mapped[str] = mapped_column(String(20), nullable=False)


class JobToolVersion(Base):
    """작업 시작 시점의 실제 워커 환경. 재시도는 새 Job에 별도 기록한다."""
    __tablename__ = "job_tool_version"

    job_id: Mapped[str] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"), primary_key=True)
    tool_version_id: Mapped[int] = mapped_column(ForeignKey("tool_version.id"), primary_key=True)
    captured_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    adapter_mode: Mapped[str] = mapped_column(String(20), nullable=False)


class AppUser(Base):
    """로컬 계정. 비밀번호 원문과 세션 토큰 원문은 저장하지 않는다."""
    __tablename__ = "app_user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="researcher")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class AuthSession(Base):
    __tablename__ = "auth_session"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"), nullable=False, index=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, index=True)


class LoginThrottle(Base):
    """API 프로세스를 재시작해도 유지되는 로그인 실패 제한."""
    __tablename__ = "login_throttle"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    window_started_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class AuditEvent(Base):
    """사용자·시각·대상 식별자만 남기는 추가 전용 감사 이벤트."""
    __tablename__ = "audit_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), nullable=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    method: Mapped[str] = mapped_column(String(12), nullable=False)
    route: Mapped[str] = mapped_column(String(255), nullable=False)
    target_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow, index=True)


class AccountRequest(Base):
    """관리자 승인 전 가입·계정 수정 신청. 새 비밀번호는 해시만 보관한다."""
    __tablename__ = "account_request"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    requested_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requested_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), nullable=True)
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), nullable=True)
    processed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), nullable=True)
    admin_note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    verification_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    processed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)


class SessionPresence(Base):
    """토큰을 노출하지 않는 세션 관리 ID와 최근 접속 시각."""
    __tablename__ = "session_presence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(ForeignKey("auth_session.token_hash", ondelete="CASCADE"), unique=True, nullable=False)
    last_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    login_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    last_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)
    session_ref: Mapped[str | None] = mapped_column(String(32), nullable=True)


class AccessEvent(Base):
    """보관 기한이 있는 접속 기록. 세션 인증값·본문·검색어는 저장하지 않는다."""
    __tablename__ = "access_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id"), nullable=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    attempted_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    session_ref: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    client_ip: Mapped[str | None] = mapped_column(String(45), nullable=True, index=True)
    ip_source: Mapped[str] = mapped_column(String(12), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)
    method: Mapped[str] = mapped_column(String(12), nullable=False)
    route: Mapped[str] = mapped_column(String(255), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow, index=True)


class Notice(Base):
    """관리자가 게시하는 평문 공지. 삭제된 글도 관리·감사 관계는 보존한다."""
    __tablename__ = "notice"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    published_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow, index=True)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    deleted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"), nullable=False)
    updated_by_user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"), nullable=False)


class JobLog(Base):
    """추가만 하는 로그 조각. 목록 조회에서는 본문을 읽지 않는다."""
    __tablename__ = "job_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    __table_args__ = (Index("ix_job_log_cursor", "job_id", "id"),)


class ResultBatch(Base):
    """재등록 전의 결과도 보존하는 입력·실행 단위 이력."""
    __tablename__ = "result_batch"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("analysis_run.id"), nullable=False)
    epitope_type: Mapped[str] = mapped_column(String(20), nullable=False)
    job_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    upload_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    artifact_id: Mapped[int | None] = mapped_column(ForeignKey("artifact.id"), nullable=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, server_default=text("true"))
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    __table_args__ = (
        CheckConstraint("epitope_type IN ('B_CELL','T_CELL')", name="ck_batch_type"),
        UniqueConstraint("id", "run_id", "epitope_type", name="uq_batch_run_type"),
        Index("ix_batch_history", "run_id", "epitope_type", "id"),
        Index("uq_batch_current", "run_id", "epitope_type", unique=True,
              postgresql_where=text("is_current = true"), sqlite_where=text("is_current = 1")),
    )


class DataImport(Base):
    """원본 삭제 전 건수·체크섬·ID 매핑을 검증한 이관 증빙."""
    __tablename__ = "data_import"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class SequenceOccurrence(Base):
    """동일 서열이라도 출처·접수 이력은 버리지 않는다."""
    __tablename__ = "sequence_occurrence"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sequence_id: Mapped[int] = mapped_column(ForeignKey("sequence.id"), nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    __table_args__ = (Index("ix_sequence_occurrence_sequence", "sequence_id", "id"),)


# 필수 플래그와 상태는 ORM 외부의 SQL에도 같은 계약을 적용한다.
for _table_name, _column, _default in (
    ("sequence", "restricted", "true"), ("artifact", "restricted", "true"),
    ("upload_file", "restricted", "true"), ("structure", "is_representative", "false"),
    ("job", "status", "'QUEUED'"), ("job", "progress", "0"),
    ("project", "status", "'ACTIVE'"), ("analysis_run", "status", "'INITIALIZED'"),
    ("approval", "decision", "'APPROVED'"), ("upload_file", "validation_status", "'PENDING'"),
    ("upload_file", "total_rows", "0"), ("upload_file", "valid_rows", "0"),
    ("upload_file", "warning_rows", "0"),
):
    _column_obj = Base.metadata.tables[_table_name].c[_column]
    _column_obj.nullable = False
    _column_obj.server_default = DefaultClause(text(_default))

for _table_name, _expression, _name in (
    ("app_user", "role IN ('admin','researcher')", "ck_user_role"),
    ("project", "status IN ('ACTIVE','ARCHIVED')", "ck_project_status"),
    ("analysis_run", "status IN ('INITIALIZED','STEP1_COMPLETED','STEP2_COMPLETED','STEP3_COMPLETED','STEP4_COMPLETED')", "ck_run_status"),
    ("job", "status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCEL_REQUESTED','CANCELLED')", "ck_job_status"),
    ("job", "progress BETWEEN 0 AND 100", "ck_job_progress"),
    ("approval", "decision IN ('APPROVED','REJECTED','REVOKED')", "ck_approval_decision"),
    ("upload_file", "validation_status IN ('PENDING','VALIDATED','COMMITTED','FAILED','DISCARDED')", "ck_upload_status"),
    ("upload_file", "total_rows >= 0 AND valid_rows >= 0 AND warning_rows >= 0 AND valid_rows <= total_rows AND warning_rows <= total_rows", "ck_upload_counts"),
    ("artifact", "size_bytes >= 0", "ck_artifact_size"), ("upload_file", "size_bytes >= 0", "ck_upload_size"),
    ("artifact", "integrity_status IN ('VERIFIED','LEGACY_MISMATCH')", "ck_artifact_integrity"),
    ("login_throttle", "failed_count >= 0", "ck_throttle_count"),
    ("account_request", "kind IN ('signup','username_change','password_reset')", "ck_request_kind"),
    ("account_request", "status IN ('pending','approved','rejected')", "ck_request_status"),
    ("epitope_prediction", "epitope_type IN ('B_CELL','T_CELL')", "ck_prediction_type"),
    ("audit_event", "status_code BETWEEN 100 AND 599", "ck_audit_status"),
):
    Base.metadata.tables[_table_name].append_constraint(CheckConstraint(_expression, name=_name))

for _table_name in ("job", "upload_file"):
    Base.metadata.tables[_table_name].append_constraint(UniqueConstraint("id", "run_id", name=f"uq_{_table_name}_id_run"))
for _table_name, _key, _parent in (
    ("sequence", "origin_job_id", "job"), ("sequence", "upload_id", "upload_file"),
    ("job", "retry_of", "job"), ("result_batch", "job_id", "job"), ("result_batch", "upload_id", "upload_file"),
):
    Base.metadata.tables[_table_name].append_constraint(ForeignKeyConstraint(
        [_key, "run_id"], [f"{_parent}.id", f"{_parent}.run_id"], name=f"fk_{_table_name}_{_key}_run"))
Base.metadata.tables["structure"].append_constraint(ForeignKeyConstraint(["artifact_id"], ["artifact.id"], name="fk_structure_artifact"))
Base.metadata.tables["epitope_prediction"].append_constraint(ForeignKeyConstraint(
    ["batch_id", "run_id", "epitope_type"], ["result_batch.id", "result_batch.run_id", "result_batch.epitope_type"], name="fk_prediction_batch_scope"))
Base.metadata.tables["sequence"].append_constraint(UniqueConstraint("run_id", "sequence_hash", name="uq_sequence_run_hash"))
Index("uq_structure_representative", Structure.run_id, unique=True,
      postgresql_where=Structure.is_representative.is_(True), sqlite_where=Structure.is_representative.is_(True))
for _table_name, _columns in (
    ("analysis_run", ("project_id", "id")), ("job", ("run_id", "queued_at", "id")),
    ("sequence", ("run_id", "id")), ("structure", ("run_id", "id")),
    ("artifact", ("job_id", "created_at", "id")), ("approval", ("run_id", "created_at", "id")),
    ("upload_file", ("run_id", "id")), ("epitope_prediction", ("batch_id", "residue_number", "id")),
):
    Index(f"ix_{_table_name}_scope", *(Base.metadata.tables[_table_name].c[key] for key in _columns))
# 기본키와 완전히 같은 단일 컬럼 인덱스는 중복 생성하지 않는다.
for _table in Base.metadata.tables.values():
    for _index in list(_table.indexes):
        if [c.name for c in _index.columns] == [c.name for c in _table.primary_key.columns]:
            _table.indexes.remove(_index)


@event.listens_for(AnalysisRun, "before_update")
def _immutable_snapshot(_mapper, _connection, row):
    if inspect(row).attrs.profile_snapshot_json.history.has_changes():
        raise ValueError("기존 분석의 프로파일 스냅샷은 변경할 수 없습니다. 새 분석을 생성하세요.")
