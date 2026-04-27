"""시스템 트레이 아이콘 및 컨텍스트 메뉴.

메뉴 항목:
    시작 / 중지 / 오버레이 표시|숨김(상태 반영) / ─── / 종료

커스텀 아이콘 리소스는 Step 11(패키징) 에서 교체. 임시로 QStyle 표준 픽스맵 사용.

시스템 트레이 미지원 환경에서는 create() 클래스메서드가 None 을 반환하므로
오버레이만 실행 가능하다 (종료는 터미널 Ctrl+C).
"""

from __future__ import annotations

from typing import Callable, Optional

from loguru import logger
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon


class OverlayTrayIcon(QSystemTrayIcon):
    """QSystemTrayIcon 래퍼 — 컨텍스트 메뉴 + 좌클릭 토글.

    콜백 시그니처:
        on_start():      파이프라인 시작 요청 (Step 2 범위에서는 "재시작" 까지는 미구현)
        on_stop():       파이프라인 중지 요청 (pipeline.request_stop)
        on_toggle():     오버레이 가시성 토글
        on_quit():       앱 정상 종료 (pipeline stop → tray hide → app.quit)
    """

    def __init__(
        self,
        app: QApplication,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_toggle: Callable[[], None],
        on_quit: Callable[[], None],
        is_overlay_visible: Optional[Callable[[], bool]] = None,
        parent=None,
    ) -> None:
        # 기본 아이콘 — Qt 표준 픽스맵 (Step 11 에서 커스텀 교체)
        style = app.style()
        icon = QIcon(style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        super().__init__(icon, parent)
        self._app = app
        self._on_start = on_start
        self._on_stop = on_stop
        self._on_toggle = on_toggle
        self._on_quit = on_quit
        # 메뉴 열릴 때마다 라벨을 상태에 맞게 갱신하기 위한 상태 조회 콜백
        self._is_overlay_visible = is_overlay_visible
        self._act_toggle: Optional[QAction] = None

        self.setToolTip("MeetingOverlay")
        self._build_menu()

        # 좌클릭 = 오버레이 토글
        self.activated.connect(self._on_activated)

    # --------------------------------------------------------------- factory

    @classmethod
    def create(
        cls,
        app: QApplication,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_toggle: Callable[[], None],
        on_quit: Callable[[], None],
        is_overlay_visible: Optional[Callable[[], bool]] = None,
    ) -> Optional["OverlayTrayIcon"]:
        """시스템 트레이 지원 여부 확인 후 생성. 미지원이면 None.

        브리프 §5) 트레이 미지원 환경(예: headless) 방어.
        """
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logger.warning(
                "[OverlayTrayIcon.create] 시스템 트레이 미지원 환경 — "
                "트레이 아이콘 없이 오버레이만 실행합니다. 종료는 Ctrl+C 사용."
            )
            return None
        return cls(app, on_start, on_stop, on_toggle, on_quit, is_overlay_visible)

    # --------------------------------------------------------------- state update

    def set_state(self, state: str) -> None:
        """상태(idle / recording / error)에 따라 아이콘 교체.

        Step 2 범위에서는 Qt 표준 픽스맵만 사용. Step 11 에서 커스텀 아이콘 리소스.
        """
        style = self._app.style()
        mapping = {
            "idle": QStyle.StandardPixmap.SP_MediaPlay,
            "recording": QStyle.StandardPixmap.SP_MediaStop,
            "error": QStyle.StandardPixmap.SP_MessageBoxWarning,
        }
        pix = mapping.get(state, QStyle.StandardPixmap.SP_MediaPlay)
        self.setIcon(QIcon(style.standardIcon(pix)))

    # --------------------------------------------------------------- internals

    def _build_menu(self) -> None:
        menu = QMenu()
        style = self._app.style()

        act_start = QAction(
            style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay),
            "시작",
            menu,
        )
        act_start.triggered.connect(self._safe_call(self._on_start))
        menu.addAction(act_start)

        act_stop = QAction(
            style.standardIcon(QStyle.StandardPixmap.SP_MediaStop),
            "중지",
            menu,
        )
        act_stop.triggered.connect(self._safe_call(self._on_stop))
        menu.addAction(act_stop)

        menu.addSeparator()

        # 오버레이 표시/숨김을 하나의 토글 액션으로 통합 — 메뉴가 열릴 때마다
        # 현재 가시 상태에 맞게 라벨을 갱신한다. 두 개의 중복 항목 제거.
        act_toggle = QAction("오버레이 숨김", menu)
        act_toggle.triggered.connect(self._safe_call(self._on_toggle))
        menu.addAction(act_toggle)
        self._act_toggle = act_toggle
        menu.aboutToShow.connect(self._refresh_toggle_label)

        menu.addSeparator()

        act_quit = QAction(
            style.standardIcon(QStyle.StandardPixmap.SP_DialogCloseButton),
            "종료",
            menu,
        )
        act_quit.triggered.connect(self._safe_call(self._on_quit))
        menu.addAction(act_quit)

        # 메뉴 객체 수명 보존을 위해 self 에 보관
        self._menu = menu
        self.setContextMenu(menu)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """좌클릭 → 오버레이 토글. 우클릭은 Qt 가 자동으로 컨텍스트 메뉴 표시."""
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._safe_call(self._on_toggle)()

    def _refresh_toggle_label(self) -> None:
        """메뉴가 열리기 직전 토글 라벨을 가시 상태에 맞게 갱신.

        `is_overlay_visible` 콜백이 주입되지 않은 경우(헤드리스 테스트 등)는
        기본 문구를 유지한다.
        """
        if self._act_toggle is None:
            return
        if self._is_overlay_visible is None:
            return
        try:
            visible = bool(self._is_overlay_visible())
        except Exception as e:
            logger.warning(
                f"[OverlayTrayIcon._refresh_toggle_label] 상태 조회 실패 - 원인={e}"
            )
            return
        self._act_toggle.setText("오버레이 숨김" if visible else "오버레이 표시")

    @staticmethod
    def _safe_call(fn: Callable[[], None]) -> Callable[..., None]:
        """Qt action.triggered 는 bool 인자를 줄 수 있으므로 흡수 + 예외 보호."""
        def _wrapped(*_args, **_kwargs) -> None:
            try:
                fn()
            except Exception as e:
                logger.warning(
                    f"[OverlayTrayIcon] 메뉴 콜백 실행 실패 - fn={fn!r} 원인={e}"
                )
        return _wrapped
