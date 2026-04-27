"""Windows 전용 Z-order 유지 헬퍼.

PyQt6의 `WindowStaysOnTopHint` 만으로는 PowerPoint 전체화면 슬라이드쇼(F5) 위에
오버레이가 항상 떠 있지 않는다(리스크 R-02). Win32 `SetWindowPos(HWND_TOPMOST)`를
주기적으로(기본 500ms) 재호출해 Z-order를 강제로 재설정한다.

Non-Windows 환경에서는 경고 후 no-op.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Optional

from loguru import logger
from PyQt6.QtCore import QObject, QTimer


# Win32 SetWindowPos 상수
_HWND_TOPMOST = -1
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOACTIVATE = 0x0010


def _set_topmost(hwnd: int) -> bool:
    """Win32 SetWindowPos 로 HWND_TOPMOST 재설정. 실패 시 False 반환.

    Args:
        hwnd: Win32 윈도우 핸들 (int. QWidget.winId() 캐스팅 결과)
    Returns:
        성공 여부
    """
    try:
        user32 = ctypes.windll.user32
    except AttributeError:
        # non-Windows — ctypes.windll 자체가 없음
        return False

    try:
        # SetWindowPos(hWnd, hWndInsertAfter, X, Y, cx, cy, uFlags)
        ok = user32.SetWindowPos(
            wintypes.HWND(hwnd),
            wintypes.HWND(_HWND_TOPMOST),
            0, 0, 0, 0,
            _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
        )
        return bool(ok)
    except Exception as e:
        logger.warning(
            f"[zorder_keeper._set_topmost] SetWindowPos 호출 실패 - "
            f"hwnd={hwnd} 원인={e}"
        )
        return False


class ZOrderKeeper(QObject):
    """주기 타이머로 오버레이 윈도우를 HWND_TOPMOST 로 유지.

    - Qt의 WindowStaysOnTopHint 만으로는 PPT 슬라이드쇼가 재차 TOPMOST 를 빼앗아가는
      케이스가 있어 Windows API 로 주기적 재설정이 필요함.
    - 윈도우 show/close 에 연동해 start()/stop() 를 호출.
    - Non-Windows 환경에서는 start() 호출 시 경고만 출력하고 타이머는 시작하지 않는다.
    """

    def __init__(self, hwnd_provider, interval_ms: int = 500, parent: Optional[QObject] = None) -> None:
        """
        Args:
            hwnd_provider: Callable[[], int] — 매 호출 시점의 HWND 반환 함수.
                           QWidget.winId()는 플랫폼에 따라 변할 수 있으므로 lazy 조회.
            interval_ms: 재설정 주기(ms). 기본 500ms.
        """
        super().__init__(parent)
        self._hwnd_provider = hwnd_provider
        self._interval_ms = max(50, int(interval_ms))
        self._timer = QTimer(self)
        self._timer.setInterval(self._interval_ms)
        self._timer.timeout.connect(self._on_tick)

    def start(self) -> None:
        """타이머 시작. Windows 가 아니면 no-op + 경고."""
        if sys.platform != "win32":
            logger.warning(
                "[ZOrderKeeper.start] Windows 가 아님 — TOPMOST 재설정 비활성화. "
                "PPT 위 오버레이는 Windows 전용 기능입니다."
            )
            return
        if self._timer.isActive():
            return
        # 시작 시점에 1회 즉시 호출 후 이후 주기 실행
        self._on_tick()
        self._timer.start()

    def stop(self) -> None:
        """타이머 중지."""
        if self._timer.isActive():
            self._timer.stop()

    def _on_tick(self) -> None:
        """타이머 콜백 — 현재 HWND를 가져와 TOPMOST 재설정."""
        try:
            hwnd = int(self._hwnd_provider())
        except Exception as e:
            logger.warning(
                f"[ZOrderKeeper._on_tick] HWND 조회 실패 - 원인={e}"
            )
            return
        if hwnd == 0:
            # 아직 윈도우가 실제로 realise 되지 않음 — 다음 tick 대기
            return
        _set_topmost(hwnd)
