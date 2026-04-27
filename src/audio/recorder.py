"""WAV 세션 녹음기.

세션 시작 시 파일을 열어두고, 들어오는 오디오 블록을 그대로 append.
16kHz, 16-bit PCM, mono 고정 (Architect 브리프 §4).

Python 표준 `wave` 모듈만 사용 — scipy 의존 불필요, 파일 크기 제한 2^32 bytes는
16kHz mono 16-bit 기준 약 37시간이므로 1회 회의 녹음에 충분.
"""

from __future__ import annotations

import threading
import wave
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
from loguru import logger


class SessionRecorder:
    """세션 단위 WAV 녹음기.

    주의: float32 입력을 받지만 int16 PCM으로 변환해서 저장한다.
    (Whisper는 float32 계속 쓰지만 파일 저장은 16-bit PCM이 표준 호환성)
    """

    def __init__(
        self,
        recordings_dir: Path,
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> None:
        self._dir = Path(recordings_dir)
        self._sample_rate = sample_rate
        self._channels = channels
        self._wav: Optional[wave.Wave_write] = None
        self._path: Optional[Path] = None
        self._lock = threading.Lock()
        self._frames_written = 0

    @property
    def path(self) -> Optional[Path]:
        return self._path

    @property
    def duration_seconds(self) -> float:
        """지금까지 녹음된 길이(초)."""
        return self._frames_written / self._sample_rate if self._sample_rate else 0.0

    def start(self) -> Path:
        """파일을 열고 경로를 반환. 디렉토리 자동 생성."""
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            msg = (
                f"[SessionRecorder.start] 녹음 디렉토리 생성 실패 - "
                f"path={self._dir} 원인={e}"
            )
            logger.error(msg)
            raise RuntimeError(msg) from e

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._path = self._dir / f"{timestamp}_session.wav"

        try:
            self._wav = wave.open(str(self._path), "wb")
            self._wav.setnchannels(self._channels)
            self._wav.setsampwidth(2)  # 16-bit PCM
            self._wav.setframerate(self._sample_rate)
        except OSError as e:
            msg = (
                f"[SessionRecorder.start] WAV 파일 오픈 실패 - "
                f"path={self._path} 원인={e}"
            )
            logger.error(msg)
            raise RuntimeError(msg) from e

        logger.info(f"[SessionRecorder.start] 녹음 시작: {self._path}")
        return self._path

    def write(self, audio: np.ndarray) -> None:
        """블록 1개를 파일에 append. float32 [-1,1] → int16 PCM 변환."""
        if self._wav is None:
            # 조용히 무시 — 녹음이 아직 시작 안됐거나 이미 종료된 경우
            return

        # float32 → int16: 클리핑 후 스케일링
        clipped = np.clip(audio, -1.0, 1.0)
        pcm16 = (clipped * 32767.0).astype(np.int16)

        try:
            with self._lock:
                if self._wav is None:
                    return
                self._wav.writeframes(pcm16.tobytes())
                self._frames_written += len(pcm16)
        except (OSError, ValueError) as e:
            logger.error(
                f"[SessionRecorder.write] WAV 쓰기 실패 - "
                f"path={self._path} 원인={e}"
            )
            # 세션 전체 중단 대신 로그만 — 녹음 실패가 STT를 죽이면 안 됨

    def stop(self) -> Optional[Path]:
        """파일 닫고 경로 반환."""
        with self._lock:
            if self._wav is None:
                return self._path
            try:
                self._wav.close()
            finally:
                self._wav = None
        logger.info(
            f"[SessionRecorder.stop] 녹음 종료: {self._path} "
            f"(길이 {self.duration_seconds:.1f}초)"
        )
        return self._path
