"""오버레이 자막 표시 위젯.

N줄의 QLabel을 수직 스택으로 유지하며, 새 발화가 들어오면 가장 오래된 줄을
페이드아웃으로 제거한다. 단일 QTextEdit 보다 줄 단위 애니메이션 제어가 쉬워
QLabel 스택 방식을 선택.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)


_PLACEHOLDER_TEXT = "마이크 대기 중..."


@dataclass
class SubtitleStyle:
    """SubtitleView 스타일 파라미터 (OverlayConfig 에서 주입)."""

    max_lines: int
    fade_duration_ms: int
    font_families: List[str]        # fallback 체인
    font_size: int
    text_color: str                  # "#RRGGBB"
    background_color: str            # "#RRGGBB"
    opacity: float                   # 0.0 ~ 1.0 (배경 투명도)
    show_timestamp: bool


def _resolve_font(families: List[str], size: int) -> QFont:
    """fallback 체인에서 실제 시스템에 존재하는 첫 폰트를 선택."""
    available = set(QFontDatabase.families())
    for name in families:
        if name in available:
            return QFont(name, size)
    # 모두 없으면 Qt 기본 폰트 + size 만 지정
    f = QFont()
    f.setPointSize(size)
    return f


class _SubtitleLine(QWidget):
    """한 줄 자막 위젯 — 타임스탬프 + 본문.

    QGraphicsOpacityEffect 를 붙여 페이드 애니메이션을 지원.
    """

    def __init__(
        self,
        timestamp_text: str,
        body_text: str,
        style: SubtitleStyle,
        show_timestamp: bool,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        body_font = _resolve_font(style.font_families, style.font_size)

        if show_timestamp:
            ts_label = QLabel(timestamp_text, self)
            ts_font = _resolve_font(style.font_families, max(10, style.font_size - 6))
            ts_label.setFont(ts_font)
            ts_label.setStyleSheet("color: #AAAAAA;")
            ts_label.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            layout.addWidget(ts_label, 0)

        body_label = QLabel(body_text, self)
        body_label.setFont(body_font)
        body_label.setStyleSheet(f"color: {style.text_color};")
        body_label.setWordWrap(True)
        body_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        layout.addWidget(body_label, 1)

        # 페이드용 opacity effect
        self._opacity = QGraphicsOpacityEffect(self)
        self._opacity.setOpacity(1.0)
        self.setGraphicsEffect(self._opacity)

        # fade-out 애니메이션 참조 보관(가비지 컬렉션 방지)
        self._fade_anim: Optional[QPropertyAnimation] = None

    def fade_out(self, duration_ms: int, on_finished) -> None:
        """페이드아웃 시작. 완료 시 on_finished 콜백 호출(위젯 삭제용)."""
        anim = QPropertyAnimation(self._opacity, b"opacity", self)
        anim.setDuration(max(50, duration_ms))
        anim.setStartValue(self._opacity.opacity())
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(on_finished)
        self._fade_anim = anim
        anim.start()


class SubtitleView(QFrame):
    """자막 스택 뷰 — 최근 N줄을 아래로 쌓고, 새 줄이 추가되면 오래된 줄 페이드아웃.

    - 배경색 + alpha 는 QFrame 자체 stylesheet 로 처리
    - 자막이 0건일 때는 placeholder 레이블 표시
    """

    def __init__(self, style: SubtitleStyle, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._style = style
        self._lines: List[_SubtitleLine] = []

        # 배경 — RGBA. opacity 는 0~1 → 0~255 hex 로 변환
        alpha = max(0, min(255, int(round(style.opacity * 255))))
        bg = style.background_color.lstrip("#")
        try:
            r, g, b = int(bg[0:2], 16), int(bg[2:4], 16), int(bg[4:6], 16)
        except (ValueError, IndexError):
            r, g, b = 0, 0, 0  # fallback: 검정
        self.setStyleSheet(
            f"QFrame {{ background-color: rgba({r}, {g}, {b}, {alpha}); "
            f"border-radius: 12px; }}"
        )

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(20, 12, 20, 12)
        self._layout.setSpacing(4)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # placeholder
        self._placeholder = QLabel(_PLACEHOLDER_TEXT, self)
        pfont = _resolve_font(style.font_families, style.font_size)
        self._placeholder.setFont(pfont)
        self._placeholder.setStyleSheet(f"color: {style.text_color};")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._layout.addWidget(self._placeholder)

    # ------------------------------------------------------------- public API

    def add_line(self, timestamp_epoch: float, text: str) -> None:
        """새 자막 줄 추가. 초과분은 페이드아웃 후 제거.

        Args:
            timestamp_epoch: time.time() 기준 epoch 초. [HH:MM:SS] 로 포맷됨.
            text: 본문.
        """
        text = (text or "").strip()
        if not text:
            return

        # placeholder 제거(최초 1회)
        if self._placeholder is not None:
            self._layout.removeWidget(self._placeholder)
            self._placeholder.deleteLater()
            self._placeholder = None

        ts_text = self._format_timestamp(timestamp_epoch)
        line = _SubtitleLine(
            timestamp_text=ts_text,
            body_text=text,
            style=self._style,
            show_timestamp=self._style.show_timestamp,
            parent=self,
        )
        self._layout.addWidget(line)
        self._lines.append(line)

        # max_lines 초과분은 오래된 것부터 페이드아웃
        while len(self._lines) > max(1, self._style.max_lines):
            oldest = self._lines.pop(0)
            self._fade_and_remove(oldest)

    def clear(self) -> None:
        """모든 라인 제거 후 placeholder 복원."""
        for line in self._lines:
            self._layout.removeWidget(line)
            line.deleteLater()
        self._lines.clear()
        if self._placeholder is None:
            self._placeholder = QLabel(_PLACEHOLDER_TEXT, self)
            pfont = _resolve_font(self._style.font_families, self._style.font_size)
            self._placeholder.setFont(pfont)
            self._placeholder.setStyleSheet(f"color: {self._style.text_color};")
            self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._layout.addWidget(self._placeholder)

    # ------------------------------------------------------------- helpers

    @staticmethod
    def _format_timestamp(epoch: float) -> str:
        try:
            return "[" + datetime.fromtimestamp(epoch).strftime("%H:%M:%S") + "]"
        except (OSError, ValueError, OverflowError):
            return "[--:--:--]"

    def _fade_and_remove(self, line: _SubtitleLine) -> None:
        """라인을 페이드아웃 → 레이아웃에서 제거 → 삭제."""
        def _cleanup() -> None:
            try:
                self._layout.removeWidget(line)
                line.deleteLater()
            except RuntimeError:
                # 이미 삭제된 경우 — 무시
                pass

        line.fade_out(self._style.fade_duration_ms, _cleanup)
