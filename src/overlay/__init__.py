"""오버레이 UI 패키지 — PyQt6 기반 반투명 자막 윈도우.

Step 2: 화면 상단/하단에 고정된 frameless + translucent 오버레이로
파이프라인의 STT 결과를 실시간 표시.

OverlayConfig 는 PyQt6 에 의존하지 않는 순수 dataclass 로 분리되어 있어
콘솔 모드(PyQt6 미설치) 환경에서도 import 가능하다. OverlayWindow 등
Qt 위젯 클래스는 필요 시점에 lazy import 로 가져올 것.
"""

from src.overlay.config import OverlayConfig

__all__ = ["OverlayConfig"]
