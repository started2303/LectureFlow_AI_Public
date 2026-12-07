from pathlib import Path
import os
from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / '.env', extra='ignore')
    data_dir: Path = ROOT / 'data'
    model_dir: Path = ROOT / 'models'
    asr_model: str = 'large-v3'
    asr_kazakh_model: str = ''
    asr_device: Literal['auto', 'cpu', 'cuda'] = 'auto'
    asr_beam_size: int = Field(5, ge=1, le=10)
    asr_batch_size: int = Field(1,ge=1,le=8)
    asr_vad_threshold: float = Field(0.45, ge=0.1, le=0.9)
    asr_speech_pad_ms: int = Field(400, ge=100, le=1500)
    asr_domain_hint: str = ''
    asr_overlap_windows: bool = True
    asr_window_seconds: float = Field(28,ge=8,le=30)
    asr_window_overlap_seconds: float = Field(4,ge=.5,le=6)
    verification_model: str = 'qwen3:4b-instruct-2507-q4_K_M'
    ollama_url: str = 'http://127.0.0.1:11434'
    ollama_model: str = 'qwen3:4b-instruct-2507-q4_K_M'
    ollama_think: bool = False
    ollama_use_mmap: bool | None = True if os.name=='nt' else None
    max_upload_mb: int = Field(500, ge=1, le=4096)
    min_duration_seconds: int = Field(300, ge=1)
    extension_min_duration_seconds: int = Field(60, ge=1)
    max_duration_seconds: int = Field(3600, ge=300, le=3600)
    job_ttl_hours: int = Field(48, ge=1)
    max_pending_jobs: int = Field(4, ge=1, le=32)
    asr_timeout_seconds: int = Field(7200, ge=1)
    automatic_cleanup: bool = False
    asr_reanalysis: bool = True
    asr_reanalysis_model: str = 'large-v3'
    asr_reanalysis_rounds: int = Field(2, ge=1, le=2)
    asr_reanalysis_timeout_seconds: int = Field(180, ge=30, le=1800)
    asr_vad_enabled: bool = True
    ollama_read_timeout_seconds: int = Field(1800,ge=30,le=14400)
    ollama_num_batch: int = Field(64,ge=16,le=512)
    transcript_preparation: Literal['evidence_first','full_edit'] = 'evidence_first'
    analysis_window_chars: int = Field(2200,ge=1100,le=3200)
    visual_analysis: bool = True
    visual_max_frames: int = Field(8,ge=1,le=16)
    scientific_critic_model: str = ''
    academic_review_model: str = ''
    academic_writer_model: str = ''
    # The specialised writer is used only for these lecture languages; other
    # languages use OLLAMA_MODEL, avoiding model switches within the notes stage.
    academic_writer_languages: str = 'kk'

    def notes_writer_model(self, language):
        languages = {x.strip() for x in self.academic_writer_languages.split(',') if x.strip()}
        if self.academic_writer_model and ('*' in languages or language in languages):
            return self.academic_writer_model
        return self.ollama_model
    academic_example_review_model: str = ''
    language_verification_model: str = ''
    deep_academic_notes: bool = True
    pipeline_target_seconds: int = Field(600,ge=60,le=14400)
    ollama_autostart: bool = True
    max_llm_requests: int = Field(120,ge=4,le=500)
    educational_enrichment: bool = True
    render_previews: bool = True
    allow_video_frames: bool = False
    port: int = Field(8000, ge=1024, le=65535)
    ffmpeg: str = 'ffmpeg'
    ffprobe: str = 'ffprobe'

    @field_validator('data_dir', 'model_dir')
    @classmethod
    def project_paths(cls, value):
        return value.resolve() if value.is_absolute() else (ROOT / value).resolve()

    @field_validator('ollama_url')
    @classmethod
    def local_only(cls, value):
        if value.rstrip('/') != 'http://127.0.0.1:11434':
            raise ValueError('Only local Ollama at 127.0.0.1:11434 is allowed')
        return value.rstrip('/')

    @property
    def asr_path(self):
        return self.model_dir / self.asr_model


settings = Settings()
