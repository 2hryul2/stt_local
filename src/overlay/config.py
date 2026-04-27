"""OverlayConfig — PyQt6 에 의존하지 않는 순수 dataclass.

main.py 에서 콘솔 모드(PyQt6 미설치 환경)로도 안전하게 import 할 수 있도록
윈도우/위젯 쪽 파일과 분리한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List


@dataclass
class OverlayConfig:
    """config.yaml 의 overlay: 섹션을 dataclass 로 직렬화."""

    enabled: bool = True
    position: str = "bottom"          # "bottom" | "top"
    opacity: float = 0.75
    max_lines: int = 5
    fade_duration_ms: int = 300
    font_family: str = "Pretendard, 나눔고딕, 맑은 고딕, Arial"
    font_size: int = 20
    text_color: str = "#FFFFFF"
    background_color: str = "#000000"
    show_timestamp: bool = True
    click_through: bool = True
    zorder_reassert_interval_ms: int = 500
    width_ratio: float = 0.8
    margin_bottom_px: int = 80
    margin_top_px: int = 40

    def font_family_list(self) -> List[str]:
        """쉼표로 구분된 font_family 문자열을 리스트로 분해."""
        return [s.strip() for s in self.font_family.split(",") if s.strip()]
