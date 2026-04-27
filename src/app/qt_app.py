"""QApplication + qasync 부트스트랩.

브리프 §1) asyncio ↔ Qt 통합 — qasync 로 단일 이벤트 루프.
`asyncio.run()` + `QApplication.exec()` 직접 조합은 루프 충돌로 금지됨.

흐름:
    1) QApplication 생성
    2) qasync.QEventLoop(app) 를 asyncio 기본 루프로 지정
    3) OverlayWindow + TrayIcon 생성 + show
    4) RealtimePipeline 태스크를 루프에 create_task
    5) SIGINT / 트레이 종료 → pipeline.request_stop → 완료 대기 → app.quit
"""

from __future__ import annotations

import asyncio
import signal
import sys
from typing import Optional

import qasync
from loguru import logger
from PyQt6.QtWidgets import QApplication

from src.overlay.tray_icon import OverlayTrayIcon
from src.overlay.window import OverlayConfig, OverlayWindow
from src.pipeline.realtime_pipeline import PipelineConfig, RealtimePipeline


def run_with_overlay(
    pipeline_cfg: PipelineConfig,
    overlay_cfg: OverlayConfig,
) -> int:
    """qasync 기반 실행 진입점. Step 1 의 asyncio.run 경로 대체(overlay 모드 전용).

    Returns:
        0 정상 종료, 1 예외.
    """
    app = QApplication.instance() or QApplication(sys.argv)

    # qasync — asyncio 이벤트 루프를 Qt 이벤트 루프 위에서 구동
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    overlay = OverlayWindow(overlay_cfg)

    # 파이프라인 생성 — 자막 콜백으로 overlay 의 pyqtSignal.emit 을 주입.
    # pyqtSignal.emit 은 Qt 가 스레드 경계에서 큐잉해 메인 스레드 슬롯으로 전달하므로
    # asyncio.to_thread 내부에서 호출되더라도 안전하다.
    pipeline = RealtimePipeline(pipeline_cfg, on_subtitle=overlay.subtitle_received.emit)

    # --- 종료 경로 ---
    # 트레이 종료/Ctrl+C → pipeline.request_stop() → pipeline.run() 정상 반환
    # → shutdown_task 에서 tray.hide() + app.quit()
    pipeline_task: Optional[asyncio.Task] = None
    shutting_down = {"flag": False}

    def _request_shutdown() -> None:
        """중복 호출 안전한 종료 트리거."""
        if shutting_down["flag"]:
            return
        shutting_down["flag"] = True
        logger.info("[qt_app] 종료 요청 수신 — 파이프라인 정리 중")
        try:
            pipeline.request_stop()
        except Exception as e:
            logger.warning(f"[qt_app._request_shutdown] request_stop 실패 - 원인={e}")

    # 트레이 아이콘 — 없을 수도 있음
    tray: Optional[OverlayTrayIcon] = OverlayTrayIcon.create(
        app,
        on_start=lambda: logger.info(
            "[qt_app] 시작 메뉴 — 재시작은 Step 2 범위 밖 (현재 프로세스 재실행 필요). "
            "Step 3 이후 idle ↔ recording 상태 전환으로 구현 예정."
        ),
        on_stop=_request_shutdown,
        on_toggle=overlay.toggle_visible,
        on_quit=_request_shutdown,
        is_overlay_visible=overlay.isVisible,
    )

    # Windows 의 Ctrl+C — qasync 루프 안에서도 확실히 잡히도록 signal.signal 사용.
    # 핸들러는 비-루프 스레드에서 실행될 수 있으므로 call_soon_threadsafe 경유.
    def _on_sigint(*_: object) -> None:
        try:
            loop.call_soon_threadsafe(_request_shutdown)
        except RuntimeError:
            _request_shutdown()

    try:
        signal.signal(signal.SIGINT, _on_sigint)
    except (ValueError, OSError) as e:
        # 메인 스레드가 아닌 경우 등 — fallback 은 KeyboardInterrupt 에 맡김
        logger.debug(f"[qt_app] SIGINT 핸들러 등록 실패 (무시) - 원인={e}")

    # --- 실행 ---
    overlay.show()
    if tray is not None:
        tray.show()
        tray.set_state("recording")

    exit_code = {"value": 0}

    async def _runner() -> None:
        """파이프라인 태스크를 감싸 예외/정상 종료 후 app.quit 를 호출한다."""
        try:
            await pipeline.run()
        except asyncio.CancelledError:
            # 종료 경로에서 캔슬 — 정상
            pass
        except Exception as e:
            logger.exception(f"[qt_app._runner] 파이프라인 예외 종료 - 원인={e}")
            exit_code["value"] = 1
        finally:
            try:
                if tray is not None:
                    tray.hide()
            except Exception:
                pass
            # Qt 이벤트 루프 종료 → loop.run_forever 탈출
            try:
                app.quit()
            except Exception:
                pass

    with loop:
        pipeline_task = loop.create_task(_runner())
        try:
            loop.run_forever()
        except KeyboardInterrupt:
            _request_shutdown()
            # 루프가 아직 살아있다면 한 번 더 돌려 정리를 완료시킴
            try:
                loop.run_until_complete(pipeline_task)
            except Exception:
                pass

    return exit_code["value"]
