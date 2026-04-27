"""OverlayWindow — frameless + translucent + always-on-top 자막 윈도우.

- WindowTransparentForInput 으로 클릭 투과 (드래그 이동은 의도적으로 차단됨)
- show() 시 ZOrderKeeper 타이머 시작, closeEvent / hide 시 중지
- 파이프라인이 emit 한 자막은 pyqtSignal(subtitle_received) 를 통해 스레드-안전하게 수신
"""

from __future__ import annotations

from typing import Optional

from loguru import logger
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QShowEvent, QCloseEvent
from PyQt6.QtWidgets import QVBoxLayout, QWidget

from src.overlay.config import OverlayConfig
from src.overlay.subtitle_widget import SubtitleStyle, SubtitleView
from src.overlay.zorder_keeper import ZOrderKeeper


class OverlayWindow(QWidget):
    """반투명 frameless 오버레이 메인 윈도우.

    Signals:
        subtitle_received(float, str, float): (timestamp_epoch, text, confidence)
            파이프라인 콜백이 스레드 경계를 넘어 Qt 메인 스레드로 전달할 때 사용.
            파이프라인 __init__ 에는 `self.subtitle_received.emit` 를 그대로 주입.
    """

    subtitle_received = pyqtSignal(float, str, float)

    def __init__(self, cfg: OverlayConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._cfg = cfg

        # --- 윈도우 플래그 (브리프 지정 그대로) ---
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        if cfg.click_through:
            flags |= Qt.WindowType.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        # --- 레이아웃 + 자막 뷰 ---
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        style = SubtitleStyle(
            max_lines=cfg.max_lines,
            fade_duration_ms=cfg.fade_duration_ms,
            font_families=cfg.font_family_list(),
            font_size=cfg.font_size,
            text_color=cfg.text_color,
            background_color=cfg.background_color,
            opacity=cfg.opacity,
            show_timestamp=cfg.show_timestamp,
        )
        self._view = SubtitleView(style, parent=self)
        self._layout.addWidget(self._view)

        # pyqtSignal 슬롯 연결 — Qt 메인 스레드에서 add_line 실행 보장
        self.subtitle_received.connect(self._on_subtitle)

        # Z-order keeper (Windows 전용)
        self._zkeeper = ZOrderKeeper(
            hwnd_provider=lambda: int(self.winId()),
            interval_ms=cfg.zorder_reassert_interval_ms,
            parent=self,
        )

        self._apply_geometry()

    # --------------------------------------------------------------- geometry

    def _apply_geometry(self) -> None:
        """현재 주 스크린 기준으로 폭/높이/위치 계산 후 적용."""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            logger.warning("[OverlayWindow._apply_geometry] primaryScreen 없음 — 기본 크기 사용")
            self.resize(800, 120)
            return
        geom = screen.availableGeometry()
        width = int(geom.width() * max(0.1, min(1.0, self._cfg.width_ratio)))
        # 높이는 max_lines × (font_size*1.6) + 패딩
        line_h = int(self._cfg.font_size * 1.8)
        height = line_h * max(1, self._cfg.max_lines) + 32

        x = geom.x() + (geom.width() - width) // 2
        if self._cfg.position == "top":
            y = geom.y() + max(0, self._cfg.margin_top_px)
        else:
            y = geom.y() + geom.height() - height - max(0, self._cfg.margin_bottom_px)

        self.setGeometry(x, y, width, height)

    # --------------------------------------------------------------- slots

    def _on_subtitle(self, ts_epoch: float, text: str, confidence: float) -> None:
        """subtitle_received 시그널 슬롯 — Qt 메인 스레드에서 호출됨."""
        try:
            self._view.add_line(ts_epoch, text)
        except Exception as e:
            logger.warning(
                f"[OverlayWindow._on_subtitle] 자막 렌더 실패 (drop) - 원인={e}"
            )

    # --------------------------------------------------------------- show/close hooks

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 (Qt override)
        super().showEvent(event)
        # 윈도우가 실제로 realise 된 이후에 Z-order 타이머 시작
        self._zkeeper.start()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt override)
        self._zkeeper.stop()
        super().closeEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._zkeeper.stop()
        super().hideEvent(event)

    # --------------------------------------------------------------- toggle helper

    def toggle_visible(self) -> None:
        """트레이 메뉴/좌클릭에서 호출되는 가시성 토글."""
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self._zkeeper.start()
