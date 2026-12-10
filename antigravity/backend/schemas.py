import datetime as dt
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from config import STANDARD_HOST_CATEGORIES
from adapters.md_protocol import PROTOCOL_DEFAULTS, validate_protocol, protocol_plan

# DB에는 naive UTC로 저장 → 응답은 명시적 UTC(+00:00)로 직렬화해 브라우저가 로컬 시간으로 올바르게 변환하도록 한다
UTCDateTime = Annotated[
    dt.datetime,
    PlainSerializer(lambda v: v.replace(tzinfo=dt.timezone.utc).isoformat() if v.tzinfo is None else v.isoformat(),
                    return_type=str),
]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PlatformToolResponse(BaseModel):
    name: str
    category: Literal["runtime", "package", "database"]
    version: str | None
    status: Literal["KNOWN", "UNKNOWN", "NOT_INSTALLED"]
    source: str


class PlatformVersionsResponse(BaseModel):
    application_version: str
    checked_at: UTCDateTime
    adapter_mode: str
    tools: list[PlatformToolResponse]


# --- Pathogen Profile ---
class PathogenProfileBase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    version: str = Field(default="1.0.0", max_length=20, pattern=r"^\d+\.\d+\.\d+$")
    target_protein: str = Field(min_length=1, max_length=100)
    collection_rules_json: Dict[str, Any] = Field(default_factory=dict)
    structure_rules_json: Dict[str, Any] = Field(default_factory=dict)
    host_categories_json: Dict[str, str] = Field(default_factory=dict)
    cvv_config_json: Dict[str, Any] = Field(default_factory=dict)
    hla_json: Dict[str, Any] = Field(default_factory=dict)
    clustering_json: Dict[str, Any] = Field(default_factory=dict)
    active: bool = True


class PathogenProfileCreate(PathogenProfileBase):
    @field_validator("structure_rules_json")
    @classmethod
    def _check_structure(cls, value):
        StructureSearchRequest.model_validate(value)
        return value

    @field_validator("host_categories_json")
    @classmethod
    def _check_categories(cls, v: Dict[str, str]) -> Dict[str, str]:
        invalid = sorted({c for c in v.values() if c not in STANDARD_HOST_CATEGORIES})
        if invalid:
            raise ValueError(f"표준 숙주 카테고리가 아닙니다: {invalid}")
        return v

    @field_validator("cvv_config_json")
    @classmethod
    def _check_cvv(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        if v and (not isinstance(v.get("sequence"), str) or not v["sequence"].strip()):
            raise ValueError("cvv_config_json.sequence 가 필요합니다.")
        return v


class PathogenProfileResponse(ORMModel):
    # 조회 응답에는 기존 NULL 구조 규칙을 허용하되 생성 입력은 딕셔너리만 허용한다.
    name: str
    code: str
    version: str = "1.0.0"
    target_protein: str
    collection_rules_json: Dict[str, Any] = Field(default_factory=dict)
    structure_rules_json: Optional[Dict[str, Any]] = None
    host_categories_json: Dict[str, str] = Field(default_factory=dict)
    cvv_config_json: Dict[str, Any] = Field(default_factory=dict)
    hla_json: Dict[str, Any] = Field(default_factory=dict)
    clustering_json: Dict[str, Any] = Field(default_factory=dict)
    active: bool = True
    id: int
    created_at: UTCDateTime


class PathogenProfileAdminResponse(PathogenProfileResponse):
    project_count: int = 0


class PathogenProfileUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    version: Optional[str] = Field(default=None, max_length=20, pattern=r"^\d+\.\d+\.\d+$")
    target_protein: Optional[str] = Field(default=None, min_length=1, max_length=100)
    collection_rules_json: Optional[Dict[str, Any]] = None
    structure_rules_json: Optional[Dict[str, Any]] = None
    host_categories_json: Optional[Dict[str, str]] = None
    cvv_config_json: Optional[Dict[str, Any]] = None
    hla_json: Optional[Dict[str, Any]] = None
    clustering_json: Optional[Dict[str, Any]] = None
    active: Optional[bool] = None

    @model_validator(mode="before")
    @classmethod
    def _no_explicit_null(cls, values):
        if isinstance(values, dict) and any(value is None for value in values.values()):
            raise ValueError("수정할 항목만 전달하세요. 값 삭제에는 null 대신 빈 객체를 사용하세요.")
        return values

    @field_validator("host_categories_json")
    @classmethod
    def _check_categories(cls, value):
        return PathogenProfileCreate._check_categories(value)

    @field_validator("structure_rules_json")
    @classmethod
    def _check_structure(cls, value):
        return PathogenProfileCreate._check_structure(value)

    @field_validator("cvv_config_json")
    @classmethod
    def _check_cvv(cls, value):
        return PathogenProfileCreate._check_cvv(value)


# --- Project ---
class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    pathogen_profile_id: Optional[int] = None
    target_protein: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = None
    owner_name: str = "Researcher"


class ProjectResponse(ORMModel):
    id: int
    name: str
    pathogen_profile_id: int
    description: Optional[str] = None
    owner_name: str
    status: str
    created_at: UTCDateTime
    profile: Optional[PathogenProfileResponse] = None


# --- Analysis Run ---
class RunCreate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=100)
    parameters: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("parameters")
    @classmethod
    def _custom_parameters(cls, values):
        target = values.get("target_protein")
        if target is not None and (not isinstance(target, str) or not target.strip() or len(target) > 100):
            raise ValueError("target_protein은 1~100자의 문자열이어야 합니다.")
        for key in ("custom_collection_rules", "custom_structure_rules", "custom_cvv"):
            if key in values and not isinstance(values[key], dict):
                raise ValueError(f"{key}는 JSON 객체여야 합니다.")
        if values.get("custom_cvv"):
            PathogenProfileCreate._check_cvv(values["custom_cvv"])
        if values.get("custom_structure_rules"):
            StructureSearchRequest.model_validate(values["custom_structure_rules"])
        if target is not None:
            values = {**values, "target_protein": target.strip()}
        return values


class RunResponse(ORMModel):
    id: int
    project_id: int
    profile_snapshot_json: Dict[str, Any]
    parameters_json: Optional[Dict[str, Any]] = None
    status: str
    started_at: UTCDateTime
    completed_at: Optional[UTCDateTime] = None


class ToolVersionResponse(BaseModel):
    id: int
    name: str
    category: Literal["runtime", "source", "parser", "package", "database", "external"]
    version: Optional[str]
    status: Literal["KNOWN", "UNKNOWN", "NOT_INSTALLED", "NOT_CAPTURED"]
    source: str
    details: Dict[str, Any]
    fingerprint: str


class ToolSnapshotResponse(BaseModel):
    scope: Literal["run_creation", "job_start"]
    captured_at: Optional[UTCDateTime]
    adapter_mode: Optional[str]
    tools: List[ToolVersionResponse]


# --- Job ---
class JobRetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ram_grade: str | None = Field(default=None, min_length=1, max_length=32, pattern=r"^[a-zA-Z0-9_-]+$")


class ResourceVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(strict=True, ge=1)


class ResourceCapacityRequest(ResourceVersionRequest):
    ram_capacity_bytes: int = Field(strict=True, ge=16 * 1024 ** 2, le=2 ** 50)
    slot_capacity: int = Field(strict=True, ge=1, le=64)
    grades_json: Optional[Dict[str, int]] = None
    default_grade: Optional[str] = Field(default=None, min_length=1, max_length=32, pattern=r"^[a-zA-Z0-9_-]+$")

    @field_validator("grades_json")
    @classmethod
    def _validate_grades(cls, value: Optional[Dict[str, int]]) -> Optional[Dict[str, int]]:
        import re
        if value is None:
            return None
        if not value or len(value) > 16:
            raise ValueError("RAM 등급은 1~16개 사이로 지정하세요.")
        min_bytes = 16 * 1024 ** 2
        max_bytes = 2 ** 50
        for name, amount in value.items():
            if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", name):
                raise ValueError("RAM 등급 이름은 영문·숫자·밑줄·하이픈 1~32자로 지정하세요.")
            if isinstance(amount, bool) or not isinstance(amount, int) or not (min_bytes <= amount <= max_bytes):
                raise ValueError("각 RAM 등급 용량은 16MiB 이상의 정수 바이트여야 합니다.")
        return value


class ResourceDeviceRequest(ResourceVersionRequest):
    enabled: bool = Field(strict=True)
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)


class JobResponse(ORMModel):
    id: str
    run_id: int
    job_type: str
    status: str
    progress: int
    worker: Optional[str] = None
    queued_at: UTCDateTime
    started_at: Optional[UTCDateTime] = None
    ended_at: Optional[UTCDateTime] = None
    error_class: Optional[str] = None
    error_message: Optional[str] = None
    params_json: Optional[Dict[str, Any]] = None
    result_json: Optional[Dict[str, Any]] = None
    retry_of: Optional[str] = None
    execution: Optional[Dict[str, Any]] = None
    delivery: Optional[Dict[str, Any]] = None
    resources: Optional[Dict[str, Any]] = None
    result_committed: bool = False


class JobDetailResponse(JobResponse):
    logs: Optional[str] = ""


class JobAccepted(BaseModel):
    job_id: str
    status: str
    run_id: int
    job_type: str


# --- Artifact ---
class ArtifactResponse(ORMModel):
    id: int
    job_id: str
    job_type: Optional[str] = None
    type: str
    name: str
    sha256: str
    original_sha256: Optional[str] = None
    integrity_status: str = "VERIFIED"
    size_bytes: Optional[int] = None
    mime_type: str
    restricted: bool
    created_at: UTCDateTime


# --- Sequence ---
class SequenceItem(BaseModel):
    id: int
    accession: Optional[str] = None
    source: str
    length: int
    host_raw: Optional[str] = None
    host_normalized: str
    host_match: Optional[str] = None
    collection_date: Optional[str] = None
    country: Optional[str] = None
    strain: Optional[str] = None
    restricted: bool
    is_mock: bool
    created_at: UTCDateTime


class SequencePage(BaseModel):
    total: int
    offset: int
    limit: int
    items: List[SequenceItem]


class HostDistributionItem(BaseModel):
    category: str
    count: int
    percentage: float


class HostDistributionResponse(BaseModel):
    total_count: int
    unique_count: int
    unmapped_count: int
    categories: List[str]
    distribution: List[HostDistributionItem]


class HostReportItem(BaseModel):
    host_key: str
    examples: List[str]
    count: int
    category: str
    rule: str
    sources: List[str]


class HostOverrideRequest(BaseModel):
    host_raw: str = Field(min_length=1)
    category: str
    comment: Optional[str] = None
    user_name: str = "Researcher"

    @field_validator("category")
    @classmethod
    def _check_category(cls, v: str) -> str:
        if v not in STANDARD_HOST_CATEGORIES:
            raise ValueError(f"표준 숙주 카테고리가 아닙니다: {v}")
        return v


# --- Step 1 requests ---
class NcbiCollectRequest(BaseModel):
    max_results: int = Field(default=50, ge=1, le=500)
    date_from: Optional[dt.date] = None
    date_to: Optional[dt.date] = None
    query_override: Optional[str] = Field(default=None, max_length=2000)
    organism: Optional[str] = Field(default=None, max_length=300)
    protein_name: Optional[str] = Field(default=None, max_length=300)
    gene: Optional[str] = Field(default=None, max_length=300)
    length_min: Optional[int] = Field(default=None, ge=1)
    length_max: Optional[int] = Field(default=None, ge=1)
    extra_terms: Optional[List[str]] = None

    @model_validator(mode="after")
    def _ranges(self):
        if self.length_min is not None and self.length_max is not None and self.length_min > self.length_max:
            raise ValueError("최소 길이는 최대 길이 이하여야 합니다.")
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("시작 날짜는 종료 날짜 이하여야 합니다.")
        return self


class NcbiQueryPreview(BaseModel):
    query: str
    estimated_count: Optional[int] = None
    mode: str
    error: Optional[str] = None
    is_placeholder: bool = False
    fixture_profile_code: Optional[str] = None


class ReferenceSpec(BaseModel):
    type: Literal["profile", "sequence", "custom"] = "profile"
    sequence_id: Optional[int] = None
    name: Optional[str] = None
    sequence: Optional[str] = None


class AlignmentRequest(BaseModel):
    max_sequences: int = Field(default=100, ge=1, le=500)
    reference: ReferenceSpec = Field(default_factory=ReferenceSpec)
    engine: Literal["auto", "mafft", "builtin"] = "auto"
    sources: Optional[List[Literal["NCBI", "GISAID"]]] = None


# --- Upload ---
class UploadRowPreview(BaseModel):
    row: int
    accession: Optional[str] = None
    host_raw: Optional[str] = None
    host_normalized: Optional[str] = None
    length: int = 0
    valid: bool
    issues: List[str] = Field(default_factory=list)


class UploadValidationReport(BaseModel):
    upload_id: int
    original_name: str
    sha256: str
    size_bytes: int
    total_rows: int
    valid_rows: int
    warning_rows: int
    validation_status: str
    preview_items: List[UploadRowPreview]
    warnings: List[str]


class UploadSessionCreate(BaseModel):
    original_name: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(strict=True, ge=1)


class UploadSessionJob(BaseModel):
    job_id: str
    status: str
    progress: int
    error_class: Optional[str] = None
    error_message: Optional[str] = None


class UploadSessionResponse(BaseModel):
    upload_id: int
    run_id: int
    original_name: str
    size_bytes: int
    received_bytes: int
    chunk_bytes: int
    sha256: Optional[str] = None
    status: Literal["RECEIVING", "SEALED", "VALIDATING", "VALIDATED", "COMMITTING", "COMMITTED", "FAILED", "DISCARDED", "EXPIRED"]
    expires_at: str
    report: Optional[UploadValidationReport] = None
    job: Optional[UploadSessionJob] = None
    error: Optional[str] = None


# --- Structure ---
class StructureSearchRequest(BaseModel):
    query: Optional[str] = Field(default=None, max_length=300)
    max_results: int = Field(default=8, ge=1, le=25)
    max_resolution: Optional[float] = Field(default=None, gt=0, le=20)
    methods: Optional[List[str]] = None


class StructureResponse(ORMModel):
    id: int
    run_id: int
    source: str
    pdb_id: str
    title: Optional[str] = None
    resolution: Optional[float] = None
    experimental_method: Optional[str] = None
    chain_id: Optional[str] = None
    is_representative: bool
    file_format: Optional[str] = "pdb"
    is_mock: Optional[bool] = False
    metadata_json: Dict[str, Any] = Field(default_factory=dict)
    created_at: UTCDateTime


class StructureApproveRequest(BaseModel):
    structure_id: int
    chain_id: str = Field(min_length=1, max_length=4)
    comment: str = Field(default="", max_length=2000)
    user_name: str = "Researcher"


# --- Approval ---
class ApprovalResponse(ORMModel):
    id: int
    run_id: int
    approval_type: str
    object_type: str
    object_id: str
    decision: str
    comment: Optional[str] = None
    user_name: str
    created_at: UTCDateTime


# --- Run summary (dashboard) ---
class DashboardStructure(BaseModel):
    id: int
    tab: Literal["step2", "step3"]


class DashboardActiveRun(BaseModel):
    run_id: int
    jobs: int


class DashboardResult(BaseModel):
    md: Optional[Dict[str, Any]] = None
    project_id: int
    project_name: str
    owner_name: str | None
    profile_id: int
    profile_name: str | None
    profile_code: str | None
    profile_version: str | None
    target_protein: str | None
    run_id: int | None
    latest_run_id: int | None
    run_label: str | None
    updated_at: UTCDateTime | None
    state: Literal["both", "partial", "none"]
    structure: DashboardStructure | None
    bcell_registered: bool
    tcell_registered: bool
    bcell_count: int | None
    tcell_count: int | None
    both_count: int | None
    placeholder_count: int
    sources: list[Literal["sample", "external", "computed", "unknown", "placeholder"]]
    active_runs: list[DashboardActiveRun]


class DashboardCounts(BaseModel):
    with_results: int
    both_registered: int
    without_results: int


class ResultsDashboard(BaseModel):
    total: int
    offset: int
    limit: int
    counts: DashboardCounts
    items: list[DashboardResult]


class RunSummary(BaseModel):
    run_id: int
    status: str
    adapter_mode: str
    profile: Dict[str, Any]
    sequences: Dict[str, int]
    unmapped_hosts: int
    alignment: Optional[Dict[str, Any]] = None
    structures: Dict[str, Any]
    jobs: Dict[str, int]
    artifacts: int
    data_version: str
    prediction: Optional[Dict[str, Any]] = None
    epitopes: Optional[Dict[str, Any]] = None
    md: Optional[Dict[str, Any]] = None


class MdSimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    structure_source: Literal["predicted", "representative"] = "predicted"
    duration_ns: float = Field(default=1.0, ge=0.01, le=100.0, allow_inf_nan=False, strict=True)
    temperature_k: float = Field(default=300.0, gt=0, allow_inf_nan=False, strict=True)
    compute_platform: Literal["auto", "CPU", "CUDA", "OpenCL", "HIP", "Metal"] = "auto"
    protocol: Dict[str, Any] = Field(default_factory=lambda: dict(PROTOCOL_DEFAULTS))

    @field_validator("protocol", mode="before")
    @classmethod
    def check_protocol(cls, value):
        if value is None:
            raise ValueError("고급 프로토콜 설정은 객체여야 합니다.")
        return validate_protocol(value)

    @model_validator(mode="after")
    def check_protocol_plan(self):
        protocol_plan(self.protocol, self.duration_ns)
        return self


# --- Step 3: Structure Prediction Schemas ---
class StructurePredictRequest(BaseModel):
    sequence_source: Literal["representative_chain", "profile_cvv", "consensus", "custom"] = "representative_chain"
    custom_sequence: Optional[str] = None
    num_models: int = Field(default=3, ge=1, le=5)
    num_recycles: int = Field(default=3, ge=1, le=6)


class PlddtCoordinate(BaseModel):
    chain: str
    residue_number: int
    insertion_code: str = ""
    residue: Optional[str] = None
    plddt: float


class PredictedStructureResponse(BaseModel):
    structure_id: Optional[int] = None
    #: 녹화된 fixture 기반 결과이면 True (실제 ColabFold 실행 결과가 아님)
    is_mock: bool = False
    mean_plddt: float
    ptm: Optional[float] = None
    max_pae: Optional[float] = None
    prediction_method: Optional[str] = None
    source_url: Optional[str] = None
    num_residues: int
    plddt_scores: List[float] = Field(default_factory=list)
    plddt_coordinates: List[PlddtCoordinate] = Field(default_factory=list)
    pdb_artifact_id: Optional[int] = None
    scores_artifact_id: Optional[int] = None
    created_at: Optional[str] = None


# --- Step 4: Epitope Analysis Schemas ---
class DiscoTopeUploadReport(BaseModel):
    upload_id: int
    filename: str
    validation_status: str
    sha256: str
    size_bytes: int
    existing_residues: int = 0
    total_residues: int
    predicted_epitopes: int
    chains: List[str]
    threshold: float
    preview_items: List[Dict[str, Any]]


class DiscoTopeCommitRequest(BaseModel):
    replace_existing: bool = False


class BCellPredictRequest(BaseModel):
    structure_source: Literal["predicted", "representative"] = "predicted"
    threshold: float = Field(default=0.90, ge=-10.0, le=10.0, allow_inf_nan=False)


class TCellPredictRequest(BaseModel):
    sequence_source: Literal["profile_cvv", "representative_chain", "custom"] = "profile_cvv"
    custom_sequence: Optional[str] = None
    alleles: Optional[List[str]] = None
    peptide_length: int = Field(default=9, ge=8, le=11)
    threshold_nm: float = Field(default=500.0, gt=0)


class EpitopePredictionResponse(ORMModel):
    id: int
    run_id: int
    epitope_type: str
    method: str
    residue_number: int
    residue_code_1: str
    score: float
    is_epitope: bool
    metadata_json: Dict[str, Any] = Field(default_factory=dict)
    created_at: UTCDateTime


class IntegratedEpitopeRow(BaseModel):
    pos: int
    chain_id: Optional[str] = None
    insertion_code: Optional[str] = None
    residue: str
    bcell_score: Optional[float] = None
    is_bcell_epitope: bool = False
    rsa: Optional[float] = None
    tcell_best_affinity: Optional[float] = None
    tcell_best_allele: Optional[str] = None
    tcell_peptide: Optional[str] = None
    tcell_percentile_rank: Optional[float] = None
    tcell_chain_inferred: bool = False
    is_tcell_epitope: bool = False
    plddt: Optional[float] = None
    rmsf: Optional[float] = None
    #: T-cell 값이 실제 예측이 아닌 결정론적 자리표시자이면 True (UI에서 경고 표시)
    tcell_is_placeholder: bool = False
