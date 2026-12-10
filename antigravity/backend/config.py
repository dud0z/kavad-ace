import os
from pathlib import Path
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.engine import URL

BACKEND_DIR = Path(__file__).resolve().parent
BASE_DIR = BACKEND_DIR.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (KEY=VALUE per line). Real environment variables take precedence."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BACKEND_DIR / ".env")


def _database_url() -> str:
    explicit = os.getenv("DATABASE_URL")
    if explicit:
        return explicit
    return URL.create("postgresql+psycopg", username=os.getenv("PGUSER", "kavad_runtime"),
                      password=os.getenv("PGPASSWORD", ""), host=os.getenv("PGHOST", "127.0.0.1"),
                      port=int(os.getenv("PGPORT", "5432")), database=os.getenv("PGDATABASE", "kavad")).render_as_string(hide_password=False)

STORAGE_DIR = Path(os.getenv("KAVAD_STORAGE_DIR", str(BASE_DIR / "storage"))).resolve()

# 17 Standard Host Categories (CNF-03: Camelid 추가)
STANDARD_HOST_CATEGORIES = [
    "Human", "Avian-Wild", "Avian-Domestic", "Swine", "Bovine",
    "Equine", "Camelid", "Canine", "Feline", "Bat", "Rodent",
    "Mustelid", "Marine Mammal", "Primate-NonHuman",
    "Environment", "Lab/Recombinant", "Other/Unknown",
]
UNKNOWN_HOST_CATEGORY = "Other/Unknown"


class Settings(BaseModel):
    PROJECT_NAME: str = "KAVAD-ACE"
    PROJECT_DESCRIPTION: str = "Antigen Candidate Evaluation Platform · 항원 후보 평가 플랫폼"
    API_V1_STR: str = "/api"
    DATABASE_URL: str = _database_url()
    CELERY_BROKER_URL: str = os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
    JOB_HEARTBEAT_SECONDS: float = float(os.getenv("JOB_HEARTBEAT_SECONDS", "5"))
    JOB_STALE_SECONDS: int = int(os.getenv("JOB_STALE_SECONDS", "120"))
    JOB_RECOVERY_INTERVAL_SECONDS: float = Field(default=float(os.getenv("JOB_RECOVERY_INTERVAL_SECONDS", "30")), gt=0)
    # 인증은 항상 사용한다. HTTPS 운영에서는 Secure 쿠키를 켜야 한다.
    AUTH_COOKIE_SECURE: bool = os.getenv("AUTH_COOKIE_SECURE", "false").lower() == "true"
    AUTH_SESSION_HOURS: int = Field(default=int(os.getenv("AUTH_SESSION_HOURS", "12")), ge=1, le=168, validate_default=True)
    ACCESS_RETENTION_DAYS: int = Field(default=int(os.getenv("ACCESS_RETENTION_DAYS", "30")), ge=1, le=365, validate_default=True)
    SECURITY_TRUSTED_PROXY_CIDRS: list[str] = [value.strip() for value in os.getenv("SECURITY_TRUSTED_PROXY_CIDRS", "").split(",") if value.strip()]

    @field_validator("SECURITY_TRUSTED_PROXY_CIDRS")
    @classmethod
    def validate_proxy_networks(cls, values: list[str]) -> list[str]:
        from ipaddress import ip_network
        for value in values:
            network = ip_network(value, strict=False)
            if network.prefixlen == 0:
                raise ValueError("전체 인터넷을 신뢰 프록시로 지정할 수 없습니다.")
        return values

    # "real": 외부 API/도구 실제 호출, 실패 시 Job FAILED / "mock": fixtures 기반 오프라인 재현
    ADAPTER_MODE: str = os.getenv("ADAPTER_MODE", "real")

    # NCBI E-utilities (https://www.ncbi.nlm.nih.gov/books/NBK25497/)
    NCBI_TOOL: str = os.getenv("NCBI_TOOL", "kavad-antigen-platform")
    NCBI_EMAIL: str = os.getenv("NCBI_EMAIL", "")
    NCBI_API_KEY: str = os.getenv("NCBI_API_KEY", "")
    NCBI_MAX_RESULTS: int = int(os.getenv("NCBI_MAX_RESULTS", "500"))

    # Alignment: "auto" (MAFFT 있으면 MAFFT, 없으면 내장 엔진) / "mafft" (필수) / "builtin"
    ALIGNMENT_ENGINE: str = os.getenv("ALIGNMENT_ENGINE", "auto")
    MAFFT_PATH: str = os.getenv("MAFFT_PATH", "")
    MAFFT_TIMEOUT_SEC: int = int(os.getenv("MAFFT_TIMEOUT_SEC", "600"))

    # Upload (SEC-04)
    MAX_UPLOAD_MB: int = int(os.getenv("MAX_UPLOAD_MB", "50"))
    # 설치별 임시 저장 예산과 전송 단위다. 전체 파일 크기 정책과 분리한다.
    UPLOAD_STAGING_BUDGET_MB: int = Field(default=int(os.getenv("UPLOAD_STAGING_BUDGET_MB", "20480")), ge=1)
    UPLOAD_MIN_FREE_MB: int = Field(default=int(os.getenv("UPLOAD_MIN_FREE_MB", "1024")), ge=0)
    UPLOAD_INDEX_BUDGET_MB: int = Field(default=int(os.getenv("UPLOAD_INDEX_BUDGET_MB", "128")), ge=1)
    UPLOAD_CHUNK_BYTES: int = Field(default=int(os.getenv("UPLOAD_CHUNK_BYTES", "1048576")), ge=1, le=16777216)
    UPLOAD_CHUNK_TIMEOUT_SECONDS: float = Field(default=float(os.getenv("UPLOAD_CHUNK_TIMEOUT_SECONDS", "30")), gt=0, le=300)
    UPLOAD_SESSION_TTL_SECONDS: int = Field(default=int(os.getenv("UPLOAD_SESSION_TTL_SECONDS", "86400")), ge=60)
    HOST_REPORT_MAX_GROUPS: int = Field(default=int(os.getenv("HOST_REPORT_MAX_GROUPS", "500")), ge=1, le=5000)
    # 프로세스 감독의 관측 예산이다. RSS 감시는 작업별 하드 메모리 격리가 아니다.
    JOB_RAM_LIMIT_MB: int = Field(default=int(os.getenv("JOB_RAM_LIMIT_MB", "2048")), ge=16)
    JOB_WALL_TIMEOUT_SECONDS: float = Field(default=float(os.getenv("JOB_WALL_TIMEOUT_SECONDS", "3600")), gt=0)
    JOB_POLL_INTERVAL_SECONDS: float = Field(default=float(os.getenv("JOB_POLL_INTERVAL_SECONDS", "0.25")), ge=0.05)
    JOB_STOP_GRACE_SECONDS: float = Field(default=float(os.getenv("JOB_STOP_GRACE_SECONDS", "3")), ge=0)
    JOB_START_TIMEOUT_SECONDS: float = Field(default=float(os.getenv("JOB_START_TIMEOUT_SECONDS", "10")), gt=0)
    JOB_DELIVERY_RETRY_SECONDS: float = Field(default=float(os.getenv("JOB_DELIVERY_RETRY_SECONDS", "5")), ge=1)
    # 설치 예약 장부와 실제 워커 강제 상한·운영 여유는 별도로 검증한다.
    RESOURCE_POOL_RAM_MB: int = Field(default=int(os.getenv("RESOURCE_POOL_RAM_MB", "16384")), ge=16)
    RESOURCE_POOL_SLOTS: int = Field(default=int(os.getenv("RESOURCE_POOL_SLOTS", "1")), ge=1, le=64)
    RESOURCE_RAM_GRADES_JSON: str = os.getenv("RESOURCE_RAM_GRADES_JSON") or '{"small":4096,"standard":8192,"large":16384}'
    RESOURCE_DEFAULT_RAM_GRADE: str = os.getenv("RESOURCE_DEFAULT_RAM_GRADE", "standard")
    RESOURCE_WORKER_HEADROOM_MB: int = Field(default=int(os.getenv("RESOURCE_WORKER_HEADROOM_MB", "512")), ge=0)
    RESOURCE_WORKER_STALE_SECONDS: int = Field(default=int(os.getenv("RESOURCE_WORKER_STALE_SECONDS", "30")), ge=10)
    RESOURCE_MD_AUTO_PLATFORM: str = os.getenv("RESOURCE_MD_AUTO_PLATFORM", "CPU")
    RESOURCE_REQUEST_LOCK_TIMEOUT_MS: int = Field(default=int(os.getenv("RESOURCE_REQUEST_LOCK_TIMEOUT_MS", "2000")), ge=100, le=10000)
    # 파일 전체 크기와 별개인 설치별 처리 예산. 큰 객체를 구성하기 전에 검사한다.
    GISAID_MAX_RECORD_CHARS: int = Field(default=int(os.getenv("GISAID_MAX_RECORD_CHARS", "2000000")), ge=1)
    GISAID_MAX_HEADER_CHARS: int = Field(default=int(os.getenv("GISAID_MAX_HEADER_CHARS", "16384")), ge=1)
    COMPUTE_MAX_INPUT_CHARS: int = Field(default=int(os.getenv("COMPUTE_MAX_INPUT_CHARS", "2000000")), ge=1)
    MHC_MAX_ALLELES: int = Field(default=int(os.getenv("MHC_MAX_ALLELES", "64")), ge=1)
    MHC_MAX_BINDINGS: int = Field(default=int(os.getenv("MHC_MAX_BINDINGS", "200000")), ge=1)
    ALIGNMENT_MAX_PAIR_CELLS: int = Field(default=int(os.getenv("ALIGNMENT_MAX_PAIR_CELLS", "8000000")), ge=1)
    ALIGNMENT_MAX_TOTAL_CELLS: int = Field(default=int(os.getenv("ALIGNMENT_MAX_TOTAL_CELLS", "32000000")), ge=1)
    ALIGNMENT_MAX_OUTPUT_CHARS: int = Field(default=int(os.getenv("ALIGNMENT_MAX_OUTPUT_CHARS", "8000000")), ge=1)
    ALLOWED_UPLOAD_EXTENSIONS: list[str] = [".fasta", ".fa", ".faa", ".fas", ".tsv", ".csv", ".txt", ".xls"]

    CORS_ORIGINS: list[str] = [
        o.strip() for o in os.getenv(
            "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",") if o.strip()
    ]

    STORAGE_DIR: Path = STORAGE_DIR
    UPLOAD_STAGING_DIR: Path = STORAGE_DIR / "uploads" / "staging"
    UPLOAD_COMMITTED_DIR: Path = STORAGE_DIR / "uploads" / "committed"
    ARTIFACT_DIR: Path = STORAGE_DIR / "artifacts"
    STRUCTURE_CACHE_DIR: Path = STORAGE_DIR / "cache" / "structures"
    FIXTURE_DIR: Path = BACKEND_DIR / "fixtures"

    STANDARD_HOST_CATEGORIES: list[str] = STANDARD_HOST_CATEGORIES

    @field_validator("ADAPTER_MODE")
    @classmethod
    def _check_mode(cls, v: str) -> str:
        v = v.lower()
        if v not in ("real", "mock"):
            raise ValueError("ADAPTER_MODE must be 'real' or 'mock'")
        return v

    @field_validator("ALIGNMENT_ENGINE")
    @classmethod
    def _check_engine(cls, v: str) -> str:
        v = v.lower()
        if v not in ("auto", "mafft", "builtin"):
            raise ValueError("ALIGNMENT_ENGINE must be 'auto', 'mafft' or 'builtin'")
        return v


settings = Settings()

for _d in (settings.UPLOAD_STAGING_DIR, settings.UPLOAD_COMMITTED_DIR,
           settings.ARTIFACT_DIR, settings.STRUCTURE_CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)
