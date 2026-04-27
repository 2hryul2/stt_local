"""Qt 애플리케이션 부트스트랩 패키지.

Step 2: qasync 로 asyncio + Qt 이벤트 루프를 단일 스레드에 통합하고,
OverlayWindow + 트레이 아이콘 + RealtimePipeline 태스크를 함께 구동.
"""

from src.app.qt_app import run_with_overlay

__all__ = ["run_with_overlay"]
