"""마이크 캡처 모듈.

sounddevice(WASAPI)로 마이크에서 16kHz mono PCM을 읽어,
라이브러리 콜백(별도 스레드) → 스레드-세이프 큐 → 메인 asyncio 루프로 전달한다.

설계 메모:
- sounddevice의 콜백은 PortAudio 내부 스레드에서 호출되므로, asyncio 객체를 직접 건드리면 안 된다.
  따라서 stdlib `queue.Queue`로 블록 전달하고, 소비자 쪽에서 `asyncio.to_thread`로 수신한다.
- block_size는 silero-vad v5 권장값(512 @16kHz)과 맞춰 실시간성 확보.
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass
from typing import Optional

import numpy as np
import sounddevice as sd
from loguru import logger


@dataclass
class AudioConfig:
    """오디오 캡처 설정값 묶음 (매개변수 3개 초과 시 dataclass로 묶는다 — CLAUDE.md)."""

    device: Optional[object]      # None=기본, int=index, str=이름
    sample_rate: int
    channels: int
    block_size: int


class MicrophoneCapture:
    """sounddevice InputStream을 감싸는 마이크 캡처기.

    사용법:
        cap = MicrophoneCapture(cfg)
        cap.start()
        block = cap.get_block(timeout=1.0)   # np.ndarray (block_size,) float32 mono
        cap.stop()

    thread-safety:
        - start()/stop()은 메인 스레드에서만 호출
        - get_block()은 아무 스레드에서 호출 가능 (queue.Queue 기반)
    """

    def __init__(self, cfg: AudioConfig, max_queue_blocks: int = 256) -> None:
        self._cfg = cfg
        # 256 * 32ms ≈ 8초 버퍼 — STT 지연이 생겨도 드랍 전에 여유가 있음
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=max_queue_blocks)
        self._stream: Optional[sd.InputStream] = None
        self._dropped_blocks = 0
        self._lock = threading.Lock()
        # 스테레오+ 네이티브 디바이스를 mono 로 다운믹스해야 할 때만 True (start() 에서 결정)
        self._downmix_to_mono = False

    # ------------------------------------------------------------------ callback

    def _on_audio(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        """PortAudio 콜백 — 절대 블로킹 금지, 절대 예외를 위로 던지지 말 것."""
        if status:
            # overflow/underflow 등은 로그만 남기고 진행 (PortAudio 권장)
            logger.warning(f"[MicrophoneCapture._on_audio] sounddevice status: {status}")

        # indata shape: (frames, channels). mono로 평탄화해서 float32 1D로 저장.
        # copy()는 필수 — sounddevice가 같은 버퍼를 재사용하므로.
        # WASAPI는 일부 디바이스(AMD Microphone Array 등)가 네이티브 스테레오만
        # 허용하므로 stream을 2채널로 열고 여기서 평균 내어 mono로 만든다.
        try:
            if self._downmix_to_mono and indata.shape[1] > 1:
                mono = indata.mean(axis=1).astype(np.float32, copy=True)
            else:
                mono = indata[:, 0].astype(np.float32, copy=True)
            self._queue.put_nowait(mono)
        except queue.Full:
            # 큐가 가득 찼다는 것은 소비자(STT)가 못 따라오는 상태.
            # 드랍해서 실시간성을 지키고, 카운트만 올린다.
            with self._lock:
                self._dropped_blocks += 1

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        """캡처 시작. 실패 시 안내 메시지와 함께 예외 재발생."""
        try:
            # WASAPI는 기본적으로 native sample rate만 허용 — 디바이스가
            # 48kHz인데 16kHz를 요청하면 -9997(Invalid sample rate)로 실패한다.
            # WasapiSettings(auto_convert=True)로 PortAudio에게 공유 모드
            # 리샘플링을 허용시켜야 한다. 다른 host API는 내부적으로 SRC를 수행.
            extra_settings = None
            effective_channels = self._cfg.channels
            self._downmix_to_mono = False
            try:
                resolved = sd.query_devices(self._cfg.device, "input")
                host_api = sd.query_hostapis(resolved["hostapi"])["name"]
                native_max_in = int(resolved.get("max_input_channels", 0) or 0)
                if "WASAPI" in host_api:
                    extra_settings = sd.WasapiSettings(auto_convert=True)
                # PortAudio의 WASAPI 파라미터 검증은 채널 수 불일치를 auto_convert
                # 플래그가 붙기 전에 거부한다(-9998). 디바이스가 2ch+ 만 허용하면
                # 네이티브 채널 수로 열고 콜백에서 mono 다운믹스한다.
                if (
                    self._cfg.channels == 1
                    and native_max_in >= 2
                    and "WASAPI" in host_api
                ):
                    effective_channels = native_max_in
                    self._downmix_to_mono = True
                    logger.info(
                        f"[MicrophoneCapture.start] 네이티브 {native_max_in}ch 디바이스를 "
                        f"stream level에서 그대로 열고 콜백에서 mono 다운믹스"
                    )
            except Exception as probe_err:  # noqa: BLE001 — 단순 힌트용, 실패해도 본 스트림 오픈 시도
                logger.debug(
                    f"[MicrophoneCapture.start] host API 조회 생략: {probe_err}"
                )

            self._stream = sd.InputStream(
                device=self._cfg.device,
                samplerate=self._cfg.sample_rate,
                channels=effective_channels,
                blocksize=self._cfg.block_size,
                dtype="float32",
                callback=self._on_audio,
                extra_settings=extra_settings,
            )
            self._stream.start()
            logger.info(
                f"[MicrophoneCapture.start] 마이크 캡처 시작 "
                f"(device={self._cfg.device}, sr={self._cfg.sample_rate}Hz, "
                f"block={self._cfg.block_size})"
            )
        except sd.PortAudioError as e:
            msg = (
                "[MicrophoneCapture.start] 마이크 오픈 실패 - "
                f"device={self._cfg.device!r} 원인={e}. "
                "사용 가능한 마이크가 없다면 PowerShell에서 "
                "`python -m sounddevice` 로 디바이스 목록 확인."
            )
            logger.error(msg)
            raise RuntimeError(msg) from e

    def stop(self) -> None:
        """캡처 중지 및 리소스 정리."""
        if self._stream is None:
            return
        try:
            self._stream.stop()
            self._stream.close()
        finally:
            self._stream = None
            with self._lock:
                dropped = self._dropped_blocks
            if dropped:
                logger.warning(
                    f"[MicrophoneCapture.stop] 세션 중 드랍된 블록: {dropped} "
                    f"(소비자가 느리면 발생)"
                )
            logger.info("[MicrophoneCapture.stop] 마이크 캡처 종료")

    # ------------------------------------------------------------------ consumer API

    def get_block(self, timeout: float = 1.0) -> Optional[np.ndarray]:
        """블록 1개 수신. 타임아웃 시 None 반환.

        Args:
            timeout: queue.get 타임아웃 (초)
        Returns:
            float32 1D ndarray (shape=(block_size,)) 또는 None
        """
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    @property
    def dropped_blocks(self) -> int:
        """지금까지 드랍된 블록 수 (모니터링용)."""
        with self._lock:
            return self._dropped_blocks


def list_devices() -> str:
    """사용 가능한 오디오 디바이스 목록 문자열 반환 (에러 안내용)."""
    return str(sd.query_devices())
