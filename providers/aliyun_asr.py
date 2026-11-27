"""Aliyun Bailian real-time ASR using the DashScope 2.x streaming SDK."""

from __future__ import annotations

import logging
import os
import threading

from .base import ASRConfigurationError, ASRError, ASRTimeoutError, StreamingASRProvider

logger = logging.getLogger(__name__)


class RecognitionAccumulator:
    """Keep finalized sentences separate from the current partial sentence."""

    def __init__(self) -> None:
        self.sentences: list[str] = []
        self.partial = ""
        self.task_finished = False

    def consume(self, event: dict) -> None:
        header = event.get("header") or {}
        event_name = header.get("event", "")
        if event_name == "task-failed":
            code = header.get("error_code", "unknown")
            message = header.get("error_message", "云端识别任务失败")
            raise ASRError(f"阿里云识别失败 [{code}]: {message}")

        payload = event.get("payload") or {}
        output = payload.get("output") or {}
        sentence = output.get("sentence") or {}
        text = str(sentence.get("text") or "").strip()
        heartbeat = bool(sentence.get("heartbeat"))

        if text and not heartbeat:
            self.partial = text
            if sentence.get("sentence_end"):
                if not self.sentences or self.sentences[-1] != text:
                    self.sentences.append(text)
                self.partial = ""

        if event_name == "task-finished":
            self.task_finished = True

    def final_text(self) -> str:
        parts = list(self.sentences)
        if self.partial and (not parts or parts[-1] != self.partial):
            parts.append(self.partial)
        return "".join(parts).strip()


class AliyunASRProvider(StreamingASRProvider):
    """One concurrent send/receive session; instances are intentionally single-use."""

    def __init__(self, asr_config: dict, audio_config: dict) -> None:
        self._config = asr_config
        self._sample_rate = int(audio_config.get("sample_rate", 16000))
        self._final_timeout = float(asr_config.get("final_result_timeout_seconds", 5.0))
        self._recognition = None
        self._receiver: threading.Thread | None = None
        self._receiver_done = threading.Event()
        self._receiver_error: BaseException | None = None
        self._accumulator = RecognitionAccumulator()
        self._started = False
        self._cancelled = threading.Event()
        self._closed = threading.Event()
        self._close_lock = threading.Lock()

    def start(self) -> None:
        if self._started or self._recognition is not None:
            raise ASRError("同一 ASR session 不能重复启动")

        try:
            import dashscope
        except ImportError as exc:
            raise ASRConfigurationError("缺少 DashScope 2.x，请安装 requirements.txt") from exc

        api_key_env = str(self._config.get("api_key_env", "DASHSCOPE_API_KEY"))
        api_key = os.getenv(api_key_env, "").strip() or str(self._config.get("api_key", "")).strip()
        if not api_key:
            raise ASRConfigurationError(
                f"未配置百炼 API Key：请设置环境变量 {api_key_env}，或填写 asr.api_key"
            )

        client_kwargs = {
            "api_key": api_key,
            "region": str(self._config.get("region", "cn-beijing")),
        }
        workspace = str(self._config.get("workspace", "") or "").strip()
        if workspace:
            client_kwargs["workspace"] = workspace

        parameters = dict(self._config.get("parameters") or {})
        language_hints = self._config.get("language_hints") or []
        if language_hints and "language_hints" not in parameters:
            parameters["language_hints"] = list(language_hints)

        recognition_kwargs = {
            "model": str(self._config["model"]),
            "format": "pcm",
            "sample_rate": self._sample_rate,
        }
        vocabulary_id = str(self._config.get("vocabulary_id", "") or "").strip()
        if vocabulary_id:
            recognition_kwargs["vocabulary_id"] = vocabulary_id
        if parameters:
            recognition_kwargs["parameters"] = parameters

        try:
            client = dashscope.Client(**client_kwargs)
            self._recognition = client.audio.asr.recognize(**recognition_kwargs)
            self._recognition.start()
            self._receiver = threading.Thread(
                target=self._receive_events,
                name="aliyun-asr-receiver",
                daemon=True,
            )
            self._receiver.start()
            self._started = True
            logger.info("阿里云实时识别连接已建立，模型=%s", self._config["model"])
        except Exception as exc:
            self.cancel()
            if isinstance(exc, ASRError):
                raise
            raise ASRError(f"建立阿里云实时识别连接失败: {exc}") from exc

    def _receive_events(self) -> None:
        try:
            for event in self._recognition.events():
                self._accumulator.consume(event)
            if not self._accumulator.task_finished and not self._cancelled.is_set():
                raise ASRError("识别事件流在 task-finished 前意外结束")
        except Exception as exc:
            if not self._cancelled.is_set():
                self._receiver_error = exc
        finally:
            self._receiver_done.set()

    def send_audio_frame(self, pcm_data: bytes) -> None:
        if not self._started or self._closed.is_set():
            raise ASRError("ASR session 尚未启动或已经关闭")
        if self._receiver_done.is_set():
            if self._receiver_error is not None:
                raise ASRError(f"云端识别已中断: {self._receiver_error}") from self._receiver_error
            raise ASRError("云端识别事件流已提前结束")
        if not pcm_data:
            return
        try:
            self._recognition.send_audio_frame(pcm_data)
        except Exception as exc:
            raise ASRError(f"发送实时音频失败: {exc}") from exc

    def stop(self) -> str:
        if not self._started:
            return ""
        if self._closed.is_set():
            return ""

        try:
            # stop() only ends input; the receiver must keep consuming events.
            self._recognition.stop()
            if not self._receiver_done.wait(timeout=self._final_timeout):
                self.cancel()
                raise ASRTimeoutError(f"等待最终识别结果超过 {self._final_timeout:.1f} 秒")

            if self._receiver_error is not None:
                error = self._receiver_error
                if isinstance(error, ASRError):
                    raise error
                raise ASRError(f"接收识别结果失败: {error}") from error
            if not self._accumulator.task_finished:
                raise ASRError("未收到完整的 task-finished 事件")

            text = self._accumulator.final_text()
            self._close()
            return text
        except Exception:
            self.cancel()
            raise

    def _close(self) -> None:
        with self._close_lock:
            if self._closed.is_set():
                return
            self._closed.set()
            if self._recognition is not None:
                try:
                    self._recognition.close()
                except Exception:
                    if not self._cancelled.is_set():
                        logger.debug("关闭 ASR 连接时出现异常", exc_info=True)
            receiver = self._receiver
            if receiver is not None and receiver is not threading.current_thread():
                receiver.join(timeout=1.0)

    def cancel(self) -> None:
        self._cancelled.set()
        self._close()

    @property
    def metrics(self) -> dict:
        """Optional SDK latency metrics for diagnostics, never required for sending."""
        if self._recognition is None:
            return {}
        result = {}
        for name in ("request_id", "first_package_delay", "last_package_delay"):
            try:
                value = getattr(self._recognition, name, None)
                if value is not None:
                    result[name] = value
            except Exception:
                pass
        return result
