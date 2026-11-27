"""Provider-neutral streaming speech recognition interfaces."""

from abc import ABC, abstractmethod


class ASRError(RuntimeError):
    """Base error raised by an ASR provider."""


class ASRConfigurationError(ASRError):
    """The provider is missing required configuration."""


class ASRTimeoutError(ASRError):
    """The final recognition result did not arrive in time."""


class StreamingASRProvider(ABC):
    """A single push-to-talk recognition session."""

    @abstractmethod
    def start(self) -> None:
        """Connect and start both sending and receiving."""

    @abstractmethod
    def send_audio_frame(self, pcm_data: bytes) -> None:
        """Send one little-endian signed 16-bit mono PCM chunk."""

    @abstractmethod
    def stop(self) -> str:
        """Signal end of audio, wait for the final result, and return text."""

    @abstractmethod
    def cancel(self) -> None:
        """Close the session without returning a result. Must be idempotent."""
