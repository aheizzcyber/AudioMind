from secrets import token_urlsafe
from pathlib import Path

from pydantic import field_validator, AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    mysql_host: str = "127.0.0.1"
    mysql_port: int = 13306
    mysql_database: str = "audiomind"
    mysql_user: str = "audiomind"
    mysql_password: SecretStr = SecretStr("")
    redis_url: str = "redis://127.0.0.1:16379/0"
    milvus_collection: str = "audiomind_candidate"
    milvus_uri: str = "http://127.0.0.1:19531"
    milvus_deployment: str = "local"
    milvus_token: SecretStr = SecretStr("")
    milvus_health_url: str = "http://127.0.0.1:19091/healthz"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_embed_model: str = "bge-m3:latest"
    ollama_model_digest: str = "7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab"
    embedding_dim: int = 1024
    jwt_secret: SecretStr = Field(default_factory=lambda: SecretStr(token_urlsafe(48)))
    jwt_issuer: str = "audiomind"
    jwt_audience: str = "audiomind-web"
    access_ttl_minutes: int = 30
    refresh_ttl_days: int = 7
    login_rate_limit: int = 5
    frontend_origin: str = "http://127.0.0.1:5173"
    app_env: str = "development"
    cookie_secure: bool = False
    llm_base_url: str = Field(default="", validation_alias=AliasChoices("LLM_BASE_URL", "OPENAI_BASE_URL"))
    llm_api_key: SecretStr = Field(default=SecretStr(""), validation_alias=AliasChoices("LLM_API_KEY", "OPENAI_API_KEY"))
    llm_model: str = ""
    llm_timeout: int = 60
    max_context_tokens: int = 4000
    llm_allowed_sources: str = "synthetic_test"
    llm_policy_path: Path = ROOT / "configs" / "llm_source_policy.json"
    llm_provider: str = ""
    reranker_model_path: str = ""
    reranker_max_length: int = 512
    private_audio_root: Path = ROOT / "data" / "private" / "audio"
    max_upload_bytes: int = Field(default=30 * 1024**2, ge=1, le=30 * 1024**2)
    max_audio_seconds: int = Field(default=60, ge=1, le=60)
    audio_ffmpeg_path: str = ""
    audio_max_files_per_user: int = Field(default=20, ge=1, le=100)
    audio_max_analyses_per_user: int = Field(default=50, ge=1, le=100)

    @field_validator("jwt_secret")
    @classmethod
    def check_secret(cls, value: SecretStr) -> SecretStr:
        # 未提供固定值时使用进程级随机密钥，拒绝显式空值或过短密钥。
        if len(value.get_secret_value().strip()) < 32:
            raise ValueError("Set a random JWT_SECRET of at least 32 characters")
        return value
