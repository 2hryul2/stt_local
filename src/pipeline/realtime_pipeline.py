"""단일 프로세스 asyncio 파이프라인.

흐름:
    MicrophoneCapture (콜백 스레드 → queue)
        ↓ [asyncio.to_thread: queue.get]
    UtteranceVAD.feed() (CPU)
        ↓ 발화 완성되면
    SessionRecorder.write() (항상, VAD 관계없이)
    RealtimeSTT.transcribe() (asyncio.to_thread: GPU)
        ↓
    콘솔 출력 [HH:MM:SS.mmm] 텍스트

Architect 브리프 §1) 아키텍처:
- 단일 프로세스 asyncio
- sounddevice 콜백 → queue.Queue → asyncio 태스크
- STT는 asyncio.to_thread로 블로킹 오프로드
"""

from __future__ import annotations

import asyncio
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from loguru import logger

from src.audio.capture import AudioConfig, MicrophoneCapture
from src.audio.recorder import SessionRecorder
from src.audio.vad import UtteranceVAD, VADConfig
from src.stt.realtime_stt import RealtimeSTT, STTConfig


@dataclass
class PipelineConfig:
    """파이프라인 전체 설정 묶음 (config.yaml 파싱 결과)."""

    audio: AudioConfig
    vad: VADConfig
    stt: STTConfig
    recordings_dir: Path


class RealtimePipeline:
    """오디오 캡처 → VAD → STT → 콘솔/녹음 오케스트레이터."""

    def __init__(
        self,
        cfg: PipelineConfig,
        on_subtitle: Optional[Callable[[float, str, float], None]] = None,
    ) -> None:
        self._cfg = cfg
        self._capture = MicrophoneCapture(cfg.audio)
        self._vad = UtteranceVAD(cfg.vad)
        self._stt = RealtimeSTT(cfg.stt)
        self._recorder = SessionRecorder(
            cfg.recordings_dir,
            sample_rate=cfg.audio.sample_rate,
            channels=cfg.audio.channels,
        )
        self._stop_event = asyncio.Event()
        # 자막 이벤트 콜백 — None이면 콘솔 출력만(Step 1 동작 동일). Step 2 이후
        # 오버레이 UI 측의 pyqtSignal.emit 이 주입될 수 있으며 스레드 안전.
        self._on_subtitle: Optional[Callable[[float, str, float], None]] = on_subtitle
        # STT 직렬화용 — 단일 컨슈머가 큐에서 발화를 꺼내 순서대로 처리
        # (CT2는 GPU 내부에서 직렬화되므로 병렬 STT는 throughput 이득 없이 출력 순서만 깨뜨림)
        self._stt_queue: asyncio.Queue = asyncio.Queue()
        self._stt_consumer_task: Optional[asyncio.Task] = None
        # SIGINT 핸들러(다른 스레드에서 호출)가 stop_event를 안전하게 set 하기 위한 루프 참조
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    # --------------------------------------------------------------- utilities

    @staticmethod
    def _format_timestamp(dt: Optional[datetime] = None) -> str:
        """[HH:MM:SS.mmm] 형식."""
        dt = dt or datetime.now()
        return dt.strftime("%H:%M:%S.") + f"{dt.microsecond // 1000:03d}"

    def _emit_line(self, text: str, confidence: float = 1.0) -> None:
        """STT 결과를 콘솔에 출력하고 (콜백이 있으면) 자막 이벤트로 전파.

        콘솔 print는 Step 1 동작 그대로 유지하고, 콜백 호출은 그 다음에 수행한다.
        콜백 None 이면 Step 1과 완전히 동일하게 동작한다.
        """
        text = text.strip()
        if not text:
            return
        # loguru 포맷에 섞이지 않도록 stdout에 직접 쓴다 — 사용자 가독성 우선
        line = f"[{self._format_timestamp()}] {text}"
        print(line, flush=True)

        # 자막 콜백 — 오버레이 UI 등 외부 소비자에 전파. Qt 사용 시 pyqtSignal.emit
        # 이 주입되므로 스레드 경계는 Qt가 알아서 처리한다.
        if self._on_subtitle is not None:
            try:
                ts_epoch = time.time()
                self._on_subtitle(ts_epoch, text, float(confidence))
            except Exception as e:
                logger.warning(
                    f"[RealtimePipeline._emit_line] on_subtitle 콜백 실패 "
                    f"(무시하고 계속) - 원인={e}"
                )

    # --------------------------------------------------------------- core loop

    async def _transcribe_and_emit(self, utterance) -> None:
        """발화 1개를 STT로 돌리고 결과 출력. GPU 블로킹을 스레드로 오프로드."""
        try:
            result = await asyncio.to_thread(self._stt.transcribe, utterance)
        except Exception as e:
            logger.error(
                f"[RealtimePipeline._transcribe_and_emit] STT 실패 (발화 폐기) - "
                f"원인={e}"
            )
            return

        logger.debug(
            f"[STT] duration={result.duration_sec:.2f}s "
            f"inference={result.inference_sec:.2f}s"
        )
        self._emit_line(result.text)

    async def _stt_consumer_loop(self) -> None:
        """STT 전용 단일 컨슈머 루프.

        큐에서 발화를 순서대로 꺼내 asyncio.to_thread로 한 번에 하나만 처리.
        CT2가 GPU에서 직렬화되므로 병렬 실행은 이득 없이 콘솔 출력 순서만 역전시킨다 —
        따라서 단일 컨슈머가 입력 순서대로 처리한다.
        None 이 들어오면 정상 종료 신호.
        """
        while True:
            utterance = await self._stt_queue.get()
            try:
                if utterance is None:
                    # 종료 센티넬
                    return
                await self._transcribe_and_emit(utterance)
            finally:
                self._stt_queue.task_done()

    async def _capture_loop(self) -> None:
        """마이크 큐에서 블록을 빼내어 VAD+녹음에 흘려보낸다."""
        logger.info("[RealtimePipeline] 마이크 대기 중... (Ctrl+C로 종료)")
        while not self._stop_event.is_set():
            # 블로킹 큐 get을 asyncio 친화적으로 받아온다 (타임아웃 1초로 stop 반응성 확보)
            block = await asyncio.to_thread(self._capture.get_block, 1.0)
            if block is None:
                continue

            # 녹음은 VAD 결과와 무관하게 전체 세션을 기록
            self._recorder.write(block)

            # VAD에 투입 — 발화가 완성된 경우에만 ndarray 반환
            utterance = self._vad.feed(block)
            if utterance is not None:
                # 단일 컨슈머 큐에 enqueue — 입력 순서대로 STT + 콘솔 출력 보장
                self._stt_queue.put_nowait(utterance)

    # --------------------------------------------------------------- lifecycle

    async def run(self) -> None:
        """메인 실행 — 모델 로드, 캡처 시작, Ctrl+C까지 대기."""
        # 시그널 핸들러가 다른 스레드에서 stop_event를 안전하게 set 할 수 있도록
        # 현재 루프를 저장 (Windows SIGINT는 메인 스레드에서 실행되지만 async-signal-safe
        # 하지 않으므로 call_soon_threadsafe 경유가 공식 권장 방식).
        self._loop = asyncio.get_running_loop()

        # VAD의 한 feed당 최대 한 발화만 반환 가능 — block_size 가 SILERO_CHUNK_SAMPLES를
        # 초과하면 드물게 발화가 묻힐 수 있어 초기 단계에서 방어.
        from src.audio.vad import SILERO_CHUNK_SAMPLES
        assert self._cfg.audio.block_size <= SILERO_CHUNK_SAMPLES, (
            f"[RealtimePipeline.run] audio.block_size={self._cfg.audio.block_size} > "
            f"SILERO_CHUNK_SAMPLES={SILERO_CHUNK_SAMPLES}. "
            "block_size를 늘리려면 VAD.feed()를 다중 발화 반환으로 먼저 확장해야 함."
        )

        # 1) 모델 먼저 로드 (마이크보다 선행 — 초기 지연이 로그에 명확히 보이도록)
        print(f"[시작] MeetingOverlay — PoC Mode", flush=True)
        print(f"[INFO] 모델 로드 중... (faster-whisper {self._cfg.stt.model})", flush=True)
        load_sec = self._stt.load()
        print(f"[INFO] 모델 로드 완료 ({load_sec:.1f}초)", flush=True)
        print(f"[INFO] VAD 초기화 완료", flush=True)

        # recorder/capture 시작부터 _shutdown()이 반드시 실행되도록 try/finally 로 감싼다.
        # 특히 capture.start() 가 실패(WASAPI busy 등)해도 이미 열린 WAV 핸들을 닫기 위함.
        try:
            # 2) 녹음 파일 열기
            wav_path = self._recorder.start()
            print(f"[INFO] 녹음 시작: {wav_path}", flush=True)

            # 3) 마이크 시작 — 이 이후에 실제 오디오가 큐로 들어옴
            self._capture.start()

            # 4) STT 직렬화 컨슈머 시작
            self._stt_consumer_task = asyncio.create_task(self._stt_consumer_loop())

            # 5) 캡처 루프 실행. stop_event가 세팅되면 종료.
            await self._capture_loop()
        finally:
            await self._shutdown()

    async def _shutdown(self) -> None:
        """리소스 정리 — Ctrl+C 시 호출.

        순서가 중요하다:
            (1) 마이크 캡처 중단 → 더 이상 새로운 블록 유입 없음
            (2) 캡처 큐에 남은 블록을 recorder + VAD에 드레인 → WAV 길이 보존
            (3) VAD flush → 마지막 발화 확정
            (4) tail 발화가 있으면 STT 큐에 enqueue
            (5) STT 컨슈머가 큐를 비울 때까지 대기 (입력 순서 보장)
            (6) WAV 파일 close — 가장 마지막
        """
        logger.info("[RealtimePipeline] 종료 중...")

        # (1) 마이크 먼저 중단 → 더 이상 데이터 유입 없음
        try:
            self._capture.stop()
        except Exception as e:
            logger.warning(f"[RealtimePipeline._shutdown] 마이크 중지 중 오류: {e}")

        # (2) 캡처 큐에 이미 적재된 블록을 마저 드레인 → WAV 손실 방지
        #     마이크를 stop한 직후라 생산자는 없으므로 timeout=0으로 비워내면 끝.
        try:
            while True:
                block = self._capture.get_block(0.0)
                if block is None:
                    break
                try:
                    self._recorder.write(block)
                except Exception as e:
                    logger.warning(
                        f"[RealtimePipeline._shutdown] 잔여 블록 녹음 실패 - 원인={e}"
                    )
                utterance = self._vad.feed(block)
                if utterance is not None:
                    self._stt_queue.put_nowait(utterance)
        except Exception as e:
            logger.warning(
                f"[RealtimePipeline._shutdown] 캡처 큐 드레인 중 오류 - 원인={e}"
            )

        # (3)(4) VAD 잔여 발화 확정 → STT 큐에 enqueue
        try:
            tail = self._vad.flush()
            if tail is not None:
                self._stt_queue.put_nowait(tail)
        except Exception as e:
            logger.warning(f"[RealtimePipeline._shutdown] VAD flush 중 오류 - 원인={e}")

        # (5) STT 컨슈머에 종료 센티넬 투입 후 완료 대기 (최대 30초)
        if self._stt_consumer_task is not None:
            self._stt_queue.put_nowait(None)
            try:
                await asyncio.wait_for(self._stt_consumer_task, timeout=30.0)
            except asyncio.TimeoutError:
                logger.warning(
                    "[RealtimePipeline._shutdown] STT 컨슈머 타임아웃 — 강제 종료"
                )
                self._stt_consumer_task.cancel()
            except Exception as e:
                logger.warning(
                    f"[RealtimePipeline._shutdown] STT 컨슈머 대기 중 오류 - 원인={e}"
                )

        # (6) WAV 파일 마무리 — 모든 쓰기가 끝난 뒤 마지막에 close
        try:
            self._recorder.stop()
        except Exception as e:
            logger.warning(f"[RealtimePipeline._shutdown] 녹음 종료 중 오류: {e}")

        logger.info("[RealtimePipeline] 정상 종료 완료")

    def request_stop(self) -> None:
        """외부(시그널 핸들러)에서 종료 요청.

        Windows의 signal.signal 핸들러는 메인 파이썬 스레드에서 실행되지만
        async-signal-safe 하지 않다. asyncio.Event.set() 이 대기 콜백을 루프에
        직접 스케줄링하므로, 루프가 _run_once() 중간일 때 호출되면 드물게
        누락/데드락 가능. call_soon_threadsafe 로 루프에 위임하는 것이 안전.
        """
        loop = self._loop
        if loop is not None:
            try:
                loop.call_soon_threadsafe(self._stop_event.set)
                return
            except RuntimeError:
                # 루프가 이미 종료된 경우 — fallback
                pass
        # 루프가 없거나 이미 닫혔으면 직접 set (이 시점엔 어차피 대기자 없음)
        self._stop_event.set()
