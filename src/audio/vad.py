"""silero-vad v5 래퍼 — 발화 시작/종료 이벤트 추출기.

Architect 브리프 §2) VAD 전략:
    스트리밍 청크 방식이 아니라, 발화 전체를 한 덩어리로 STT에 넘기는 방식.
    - VAD가 발화 시작 감지 → 샘플을 계속 누적
    - 침묵이 min_silence_ms 지속 → 발화 종료로 판정하고 전체 구간을 반환
    - 짧은 잡음(기침 등)은 min_speech_ms 미만으로 걸러냄

16kHz에서 silero-vad v5는 512샘플 청크를 요구한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import numpy as np
import torch
from loguru import logger


# silero-vad v5가 요구하는 고정 청크 크기 (16kHz)
SILERO_CHUNK_SAMPLES = 512


@dataclass
class VADConfig:
    """VAD 튜닝 파라미터."""

    threshold: float
    min_silence_ms: int
    min_speech_ms: int
    pre_speech_padding_ms: int
    post_speech_padding_ms: int
    sample_rate: int = 16000


class UtteranceVAD:
    """발화 단위 검출기.

    feed(block) 호출 시 None 또는 완성된 발화 np.ndarray 반환.
    발화가 끝난 시점에만 반환하므로, 소비자는 반환값이 None이 아닐 때만 STT 호출.

    내부 상태 머신:
        IDLE  ── speech_prob>threshold ──→  SPEAKING
        SPEAKING ── silence>=min_silence_ms ──→ IDLE + emit utterance
    """

    def __init__(self, cfg: VADConfig) -> None:
        self._cfg = cfg

        # silero-vad는 pip 패키지(`silero-vad>=5.0`) 우선 (브리프 Flag 참조).
        # 패키지는 load_silero_vad()를 노출한다.
        try:
            from silero_vad import load_silero_vad  # type: ignore

            self._model = load_silero_vad()
        except Exception as e:
            msg = (
                "[UtteranceVAD.__init__] silero-vad 로드 실패 - "
                f"원인={e}. pip install silero-vad>=5.0 확인 필요."
            )
            logger.error(msg)
            raise RuntimeError(msg) from e

        # torch 모델을 CPU에 고정 — VAD는 경량이므로 GPU 점유 불필요
        self._model.eval()

        # 상태 머신 변수
        self._speaking: bool = False
        self._silence_samples: int = 0
        self._speech_samples: int = 0
        self._utterance_buf: List[np.ndarray] = []

        # pre-speech padding 용 원형 버퍼 (발화 직전 샘플 보존 → 첫 음절 잘림 방지)
        pre_samples = int(cfg.pre_speech_padding_ms * cfg.sample_rate / 1000)
        self._pre_buffer: List[np.ndarray] = []
        self._pre_buffer_max_samples = pre_samples

        # block_size가 SILERO_CHUNK_SAMPLES와 다를 경우를 대비한 리샘플링 버퍼
        self._residual = np.empty(0, dtype=np.float32)

        logger.info(
            f"[UtteranceVAD] 초기화 완료 "
            f"(threshold={cfg.threshold}, min_silence={cfg.min_silence_ms}ms, "
            f"min_speech={cfg.min_speech_ms}ms)"
        )

    # --------------------------------------------------------------- internals

    def _speech_probability(self, chunk: np.ndarray) -> float:
        """silero-vad로 512샘플 청크의 음성 확률 계산."""
        tensor = torch.from_numpy(chunk)
        with torch.no_grad():
            prob = self._model(tensor, self._cfg.sample_rate).item()
        return float(prob)

    def _append_pre_buffer(self, chunk: np.ndarray) -> None:
        """발화 대기 중에만 호출 — 최근 N ms 샘플을 유지."""
        if self._pre_buffer_max_samples <= 0:
            return
        self._pre_buffer.append(chunk)
        total = sum(len(c) for c in self._pre_buffer)
        while total > self._pre_buffer_max_samples and len(self._pre_buffer) > 1:
            removed = self._pre_buffer.pop(0)
            total -= len(removed)

    def _drain_pre_buffer_into_utterance(self) -> None:
        """발화 시작 시점에 pre-padding 을 발화 버퍼 앞에 넣는다."""
        if self._pre_buffer:
            self._utterance_buf.extend(self._pre_buffer)
            self._speech_samples += sum(len(c) for c in self._pre_buffer)
            self._pre_buffer.clear()

    def _finalize_utterance(self) -> Optional[np.ndarray]:
        """발화 종료 처리 — 최소 길이 미달이면 None 반환.

        발화 버퍼 끝부분에는 min_silence_ms 만큼의 침묵이 항상 포함돼 있다
        (상태 머신이 그만큼의 침묵을 관측해야 종료로 판정하므로).
        post_speech_padding_ms 만큼만 남기고 나머지 꼬리 침묵은 잘라낸다 —
        Whisper에 불필요한 침묵을 넘기면 그만큼 인퍼런스 지연이 늘어나기 때문.
        """
        if not self._utterance_buf:
            self._reset_state()
            return None

        full = np.concatenate(self._utterance_buf)
        total_ms = int(len(full) * 1000 / self._cfg.sample_rate)

        # 꼬리 침묵 트리밍 — silence_samples 중 post_padding 만큼만 남기고 제거
        trailing_silence = self._silence_samples
        post_pad_samples = int(
            self._cfg.post_speech_padding_ms * self._cfg.sample_rate / 1000
        )
        trim = trailing_silence - post_pad_samples
        if trim > 0:
            # 최소 1 샘플은 남기도록 하한 적용 (실질적 안전장치)
            new_len = max(1, len(full) - trim)
            full = full[:new_len]

        self._reset_state()

        if total_ms < self._cfg.min_speech_ms:
            # 짧은 잡음/기침은 버린다 — STT 호출 비용 아끼기 위함
            logger.debug(
                f"[UtteranceVAD._finalize] 짧은 발화 폐기 ({total_ms}ms < "
                f"{self._cfg.min_speech_ms}ms)"
            )
            return None

        return full

    def _reset_state(self) -> None:
        self._speaking = False
        self._silence_samples = 0
        self._speech_samples = 0
        self._utterance_buf = []

    # --------------------------------------------------------------- public API

    def feed(self, audio: np.ndarray) -> Optional[np.ndarray]:
        """오디오 블록을 투입하고, 발화가 완성되면 그 파형을 반환.

        여러 블록에 걸쳐 한 발화가 완성될 수 있으므로 대개 None을 반환한다.

        Args:
            audio: float32 1D, 16kHz, mono. block_size는 임의.
        Returns:
            완성된 발화 np.ndarray (float32) 또는 None
        """
        # silero-vad는 정확히 512샘플 단위가 필요 → residual 버퍼로 재조각화
        buf = np.concatenate([self._residual, audio]) if self._residual.size else audio
        n = len(buf)
        consumed = 0
        emitted: Optional[np.ndarray] = None

        while consumed + SILERO_CHUNK_SAMPLES <= n:
            chunk = buf[consumed : consumed + SILERO_CHUNK_SAMPLES]
            consumed += SILERO_CHUNK_SAMPLES
            result = self._process_chunk(chunk)
            if result is not None:
                # block_size ≤ SILERO_CHUNK_SAMPLES 보장 하에(RealtimePipeline.run의 assert 참조)
                # 한 feed 호출당 실제로 처리되는 청크는 최대 1개이므로 이 분기는 1회만 진입.
                # 방어적으로 루프는 유지하되, 복수 발화 발생 시 마지막 값으로 덮어쓰게 된다.
                emitted = result
        # 남은 샘플은 다음 호출로 이월
        self._residual = buf[consumed:].copy() if consumed < n else np.empty(0, dtype=np.float32)
        return emitted

    def _process_chunk(self, chunk: np.ndarray) -> Optional[np.ndarray]:
        """512샘플 청크 1개 처리 — 상태 머신 업데이트."""
        prob = self._speech_probability(chunk)
        is_speech = prob >= self._cfg.threshold
        chunk_samples = len(chunk)

        if self._speaking:
            self._utterance_buf.append(chunk)
            if is_speech:
                self._speech_samples += chunk_samples
                self._silence_samples = 0
            else:
                self._silence_samples += chunk_samples
                silence_ms = int(self._silence_samples * 1000 / self._cfg.sample_rate)
                if silence_ms >= self._cfg.min_silence_ms:
                    # 발화 종료 — post-padding 은 이미 현재 청크들에 포함됨
                    return self._finalize_utterance()
            return None

        # IDLE 상태
        if is_speech:
            # 발화 시작 — pre-padding 을 주입하고 현재 청크도 포함
            self._speaking = True
            self._drain_pre_buffer_into_utterance()
            self._utterance_buf.append(chunk)
            self._speech_samples += chunk_samples
            self._silence_samples = 0
        else:
            # 여전히 침묵 — pre-buffer 갱신만
            self._append_pre_buffer(chunk)

        return None

    def flush(self) -> Optional[np.ndarray]:
        """종료 시 남은 발화 강제 확정 (Ctrl+C 등)."""
        if self._speaking:
            return self._finalize_utterance()
        return None
