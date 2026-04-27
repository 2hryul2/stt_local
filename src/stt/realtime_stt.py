"""faster-whisper 기반 실시간 STT 래퍼.

설계:
- 모델은 시작 시 1회 로드 + warmup (첫 호출의 cold-start 지연 제거)
- transcribe()는 블로킹 GPU 호출이므로 호출자는 asyncio.to_thread로 감싼다
- condition_on_previous_text=True를 유지하면서도 긴 세션에서
  이전 컨텍스트 누적 오류가 쌓이지 않도록, 모델 자체 재설정은 하지 않는다
  (faster-whisper는 호출마다 새 디코더 상태이므로 세션 내 드리프트 위험은 낮음)
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Iterator, Optional

import numpy as np
from loguru import logger


@dataclass
class STTConfig:
    """STT 설정."""

    model: str
    device: str
    compute_type: str
    language: str
    beam_size: int
    condition_on_previous_text: bool
    initial_prompt: str


@dataclass
class STTResult:
    """STT 결과 1건."""

    text: str
    language: str
    duration_sec: float        # 입력 오디오 길이
    inference_sec: float       # GPU 인퍼런스 소요


class RealtimeSTT:
    """faster-whisper medium 모델 래퍼."""

    def __init__(self, cfg: STTConfig) -> None:
        self._cfg = cfg
        self._model = None  # type: Optional[object]

    def load(self) -> float:
        """모델 로드 + warmup. 소요 시간(초) 반환.

        최초 실행 시 HuggingFace에서 약 1.5GB 모델 다운로드가 일어날 수 있음
        (브리프 Flag — 기본 캐시 경로 %USERPROFILE%\\.cache\\huggingface 사용).
        """
        from faster_whisper import WhisperModel  # 지연 import: 초기 실패 시 로그가 더 명확

        t0 = time.perf_counter()
        try:
            self._model = WhisperModel(
                self._cfg.model,
                device=self._cfg.device,
                compute_type=self._cfg.compute_type,
            )
        except Exception as e:
            # CUDA 없음, 모델 다운로드 실패, compute_type 미지원 등
            msg = (
                f"[RealtimeSTT.load] 모델 로드 실패 - "
                f"model={self._cfg.model} device={self._cfg.device} "
                f"compute_type={self._cfg.compute_type} 원인={e}. "
                "CUDA를 찾을 수 없다면 PyTorch CUDA 설치 확인. "
                "모델 다운로드 실패라면 네트워크(HuggingFace) 연결 확인."
            )
            logger.error(msg)
            raise RuntimeError(msg) from e

        # Warmup — 1초 무음으로 cold start 제거
        silence = np.zeros(16000, dtype=np.float32)
        try:
            self._run_inference(silence)
        except Exception as e:
            logger.warning(f"[RealtimeSTT.load] warmup 실패 (무시 가능): {e}")

        elapsed = time.perf_counter() - t0
        logger.info(f"[RealtimeSTT.load] 모델 로드+warmup 완료 ({elapsed:.2f}초)")
        return elapsed

    # 한국어 Whisper 의 전형적인 환각 패턴 (YouTube 엔딩/TV 자막/광고 상투구).
    # 세그먼트 텍스트가 아래 패턴 중 하나를 "포함"하면 드랍. 대소문자/공백 무시.
    _HALLUCINATION_PATTERNS = (
        "다음 영상에서 만나",
        "구독과 좋아요",
        "좋아요와 구독",
        "자막 제공",
        "kakaotalk 플러스친구",
        "시청해주셔서 감사",
        "시청해 주셔서 감사",
        "본 방송은",
        "수고하셨습니다",
        "워터웨어",
    )

    def _run_inference(self, audio: np.ndarray):
        """내부 호출 — transcribe 실행하고 (segments_iter, info) 반환.

        faster-whisper의 transcribe()는 실제로 generator(1회 소비)를 반환하므로
        호출자는 즉시 소비해야 한다. 환각 억제를 위해 아래 3종 임계값을 명시:
          - no_speech_threshold=0.6: 무음 확률이 높으면 세그먼트 생략
          - log_prob_threshold=-1.0: 평균 logprob 낮으면 (= 모델이 확신 없음) 드랍
          - compression_ratio_threshold=2.4: 반복 문자열(환각 특징) 감지
        temperature=0 으로 fallback 샘플링도 비활성 (결정적 출력).
        """
        if self._model is None:
            raise RuntimeError("[RealtimeSTT._run_inference] 모델 미로드")

        segments, info = self._model.transcribe(
            audio,
            language=self._cfg.language,
            beam_size=self._cfg.beam_size,
            condition_on_previous_text=self._cfg.condition_on_previous_text,
            initial_prompt=self._cfg.initial_prompt or None,
            vad_filter=False,  # VAD는 이미 우리 파이프라인에서 처리함
            no_speech_threshold=0.6,
            log_prob_threshold=-1.0,
            compression_ratio_threshold=2.4,
            temperature=0.0,
        )
        return segments, info

    @classmethod
    def _is_hallucination(cls, text: str) -> bool:
        """전형적 환각 패턴 검사. 매치 시 True."""
        low = text.lower().strip()
        for pat in cls._HALLUCINATION_PATTERNS:
            if pat.lower() in low:
                return True
        return False

    def transcribe(self, audio: np.ndarray) -> STTResult:
        """단일 발화를 STT.

        Args:
            audio: float32 1D, 16kHz, mono
        Returns:
            STTResult — 빈 발화일 경우 text=''
        """
        if self._model is None:
            raise RuntimeError(
                "[RealtimeSTT.transcribe] 모델이 로드되지 않았습니다. load() 먼저 호출."
            )

        duration_sec = len(audio) / 16000.0
        t0 = time.perf_counter()
        try:
            segments, _info = self._run_inference(audio)
            # segments는 generator — 여기서 즉시 소비. 세그먼트 단위로 환각 필터 적용.
            kept: list[str] = []
            for seg in segments:
                seg_text = seg.text.strip()
                if not seg_text:
                    continue
                # 세그먼트 레벨 confidence 필터 — faster-whisper가 채점한 값 활용
                no_speech_prob = getattr(seg, "no_speech_prob", 0.0) or 0.0
                avg_logprob = getattr(seg, "avg_logprob", 0.0) or 0.0
                if no_speech_prob > 0.6:
                    logger.debug(
                        f"[RealtimeSTT.transcribe] drop no_speech "
                        f"(p={no_speech_prob:.2f}) text={seg_text!r}"
                    )
                    continue
                if avg_logprob < -1.0:
                    logger.debug(
                        f"[RealtimeSTT.transcribe] drop low_logprob "
                        f"(lp={avg_logprob:.2f}) text={seg_text!r}"
                    )
                    continue
                if self._is_hallucination(seg_text):
                    logger.info(
                        f"[RealtimeSTT.transcribe] 환각 패턴 감지, 드랍: {seg_text!r}"
                    )
                    continue
                kept.append(seg_text)
            text = " ".join(kept).strip()
        except Exception as e:
            logger.error(
                f"[RealtimeSTT.transcribe] 인퍼런스 실패 - "
                f"audio_len={duration_sec:.2f}s 원인={e}"
            )
            raise
        inference_sec = time.perf_counter() - t0

        return STTResult(
            text=text,
            language=self._cfg.language,
            duration_sec=duration_sec,
            inference_sec=inference_sec,
        )
