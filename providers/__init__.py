"""Speech recognition provider factory."""

from .aliyun_asr import AliyunASRProvider
from .base import ASRConfigurationError, StreamingASRProvider


def create_provider(config: dict) -> StreamingASRProvider:
    """Create one session. A provider instance must not be reused."""
    asr_config = config.get("asr", {})
    provider_name = str(asr_config.get("provider", "aliyun")).lower()
    if provider_name == "aliyun":
        return AliyunASRProvider(asr_config, config.get("audio", {}))
    raise ASRConfigurationError(f"不支持的 ASR provider: {provider_name}")


__all__ = ["create_provider", "StreamingASRProvider"]
