"""MeetingOverlay — Step 2 엔트리포인트.

실행:
    > python main.py

동작 모드 (config.yaml 의 overlay.enabled):
    - true  → qasync + PyQt6 오버레이 UI + 트레이 아이콘 (Step 2)
    - false → 기존 Step 1 콘솔 모드 (asyncio.run 경로 — 완전 동일)

종료:
    Ctrl+C 또는 트레이 "종료" 메뉴
"""

from __future__ import annotations

import asyncio
import signal
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

import yaml
from loguru import logger

from src import __version__
from src.audio.capture import AudioConfig
from src.audio.vad import VADConfig
from src.overlay.config import OverlayConfig
from src.pipeline.realtime_pipeline import PipelineConfig, RealtimePipeline
from src.stt.realtime_stt import STTConfig


PROJECT_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_ROOT / "config.yaml"


def _load_config() -> Dict[str, Any]:
    """config.yaml 로드. 실패 시 명확한 안내 후 예외."""
    if not CONFIG_PATH.exists():
        msg = (
            f"[main._load_config] 설정 파일 없음 - path={CONFIG_PATH}. "
            "프로젝트 루트에 config.yaml 이 있는지 확인."
        )
        logger.error(msg)
        raise FileNotFoundError(msg)
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        msg = (
            f"[main._load_config] 설정 파일 파싱 실패 - "
            f"path={CONFIG_PATH} 원인={e}"
        )
        logger.error(msg)
        raise RuntimeError(msg) from e


def _resolve_dir(cfg_path: str) -> Path:
    """config의 상대 경로를 프로젝트 루트 기준 절대 경로로 변환."""
    p = Path(cfg_path)
    if not p.is_absolute():
        p = (PROJECT_ROOT / p).resolve()
    return p


def _setup_logging(logs_dir: Path) -> None:
    """loguru — 콘솔 + 일자별 파일. 콘솔은 WARNING 이상만(STT 출력과 섞이지 않도록)."""
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        # 로그 디렉토리 없으면 콘솔 로깅만으로 계속 진행
        print(
            f"[WARN] [main._setup_logging] 로그 디렉토리 생성 실패 - "
            f"path={logs_dir} 원인={e}",
            file=sys.stderr,
            flush=True,
        )
        logs_dir = None  # type: ignore[assignment]

    logger.remove()
    # 콘솔 로그는 INFO로 — 시작 안내/경고를 보여주되, STT 결과는 print()로 별도 출력
    logger.add(
        sys.stderr,
        level="INFO",
        format="<green>{time:HH:mm:ss}</green> | <level>{level: <7}</level> | {message}",
    )

    if logs_dir is not None:
        log_file = logs_dir / f"{datetime.now().strftime('%Y-%m-%d')}.log"
        logger.add(
            str(log_file),
            level="DEBUG",
            rotation="00:00",        # 자정마다 로테이션
            retention="30 days",      # CLAUDE.md 보안 규칙 — 30일 보관
            encoding="utf-8",
            format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <7} | {name}:{function}:{line} | {message}",
        )


def _build_pipeline_config(raw: Dict[str, Any]) -> PipelineConfig:
    """dict(YAML) → dataclass 변환. 필수 키 누락 시 명확한 KeyError."""
    try:
        audio_raw = raw["audio"]
        vad_raw = raw["vad"]
        stt_raw = raw["stt"]
        storage_raw = raw["storage"]
    except KeyError as e:
        raise KeyError(
            f"[main._build_pipeline_config] config.yaml 필수 섹션 누락: {e}"
        ) from e

    audio_cfg = AudioConfig(
        device=audio_raw.get("device"),
        sample_rate=int(audio_raw["sample_rate"]),
        channels=int(audio_raw["channels"]),
        block_size=int(audio_raw["block_size"]),
    )
    vad_cfg = VADConfig(
        threshold=float(vad_raw["threshold"]),
        min_silence_ms=int(vad_raw["min_silence_ms"]),
        min_speech_ms=int(vad_raw["min_speech_ms"]),
        pre_speech_padding_ms=int(vad_raw.get("pre_speech_padding_ms", 200)),
        post_speech_padding_ms=int(vad_raw.get("post_speech_padding_ms", 200)),
        sample_rate=int(audio_raw["sample_rate"]),
    )
    stt_cfg = STTConfig(
        model=str(stt_raw["model"]),
        device=str(stt_raw["device"]),
        compute_type=str(stt_raw["compute_type"]),
        language=str(stt_raw["language"]),
        beam_size=int(stt_raw["beam_size"]),
        condition_on_previous_text=bool(stt_raw["condition_on_previous_text"]),
        initial_prompt=str(stt_raw.get("initial_prompt", "") or ""),
    )
    recordings_dir = _resolve_dir(str(storage_raw["recordings_dir"]))
    return PipelineConfig(
        audio=audio_cfg,
        vad=vad_cfg,
        stt=stt_cfg,
        recordings_dir=recordings_dir,
    )


def _build_overlay_config(raw: Dict[str, Any]) -> OverlayConfig:
    """overlay: 섹션 파싱. 섹션이 없으면 enabled=False 로 Step 1 콘솔 모드 유지."""
    ov = raw.get("overlay")
    if not isinstance(ov, dict):
        return OverlayConfig(enabled=False)
    return OverlayConfig(
        enabled=bool(ov.get("enabled", True)),
        position=str(ov.get("position", "bottom")),
        opacity=float(ov.get("opacity", 0.75)),
        max_lines=int(ov.get("max_lines", 5)),
        fade_duration_ms=int(ov.get("fade_duration_ms", 300)),
        font_family=str(ov.get("font_family", "Pretendard, 나눔고딕, 맑은 고딕, Arial")),
        font_size=int(ov.get("font_size", 20)),
        text_color=str(ov.get("text_color", "#FFFFFF")),
        background_color=str(ov.get("background_color", "#000000")),
        show_timestamp=bool(ov.get("show_timestamp", True)),
        click_through=bool(ov.get("click_through", True)),
        zorder_reassert_interval_ms=int(ov.get("zorder_reassert_interval_ms", 500)),
        width_ratio=float(ov.get("width_ratio", 0.8)),
        margin_bottom_px=int(ov.get("margin_bottom_px", 80)),
        margin_top_px=int(ov.get("margin_top_px", 40)),
    )


# ──────────────────────────────────────────────────────────────────────
# Step 1 콘솔 모드 — 기존 동작 완전 보존 (overlay.enabled: false 경로)
# ──────────────────────────────────────────────────────────────────────

async def _run_console(pipeline_cfg: PipelineConfig) -> int:
    """Step 1 과 bit-identical 한 콘솔 모드. 콜백 주입 없이 파이프라인 구동."""
    pipeline = RealtimePipeline(pipeline_cfg)

    # Ctrl+C (SIGINT) → pipeline.request_stop()
    loop = asyncio.get_running_loop()

    def _request_stop() -> None:
        logger.info("[main] 종료 신호 수신 — 리소스 정리 중")
        pipeline.request_stop()

    # Windows는 add_signal_handler 지원이 제한적이므로 signal.signal 사용
    try:
        if sys.platform == "win32":
            signal.signal(signal.SIGINT, lambda *_: _request_stop())
        else:
            loop.add_signal_handler(signal.SIGINT, _request_stop)
            loop.add_signal_handler(signal.SIGTERM, _request_stop)
    except (NotImplementedError, ValueError):
        logger.debug("[main] 시그널 핸들러 등록 실패, KeyboardInterrupt로 처리")

    try:
        await pipeline.run()
        return 0
    except KeyboardInterrupt:
        pipeline.request_stop()
        return 0
    except Exception as e:
        logger.exception(f"[main] 예기치 못한 오류로 종료: {e}")
        return 1


def main() -> int:
    raw = _load_config()
    logs_dir = _resolve_dir(str(raw.get("storage", {}).get("logs_dir", "./logs")))
    _setup_logging(logs_dir)

    logger.info(f"MeetingOverlay v{__version__} — 시작")

    pipeline_cfg = _build_pipeline_config(raw)
    overlay_cfg = _build_overlay_config(raw)

    # 두 경로 — overlay 활성화 여부로 분기
    if overlay_cfg.enabled:
        logger.info("[main] 오버레이 모드 (PyQt6 + qasync)")
        # 지연 import — PyQt6 미설치 환경에서 콘솔 모드만 돌려도 실행 가능하도록
        from src.app.qt_app import run_with_overlay
        try:
            return run_with_overlay(pipeline_cfg, overlay_cfg)
        except KeyboardInterrupt:
            return 0
    else:
        logger.info("[main] 콘솔 모드 (Step 1 경로)")
        try:
            return asyncio.run(_run_console(pipeline_cfg))
        except KeyboardInterrupt:
            # asyncio.run 밖으로 탈출 — 리소스는 pipeline 내부에서 이미 정리됨
            return 0


if __name__ == "__main__":
    sys.exit(main())
