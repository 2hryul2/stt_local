# ARCHITECT BRIEF — Step 2

> Target: Builder
> Scope: **화면 상시 오버레이 자막 UI** — 실시간 파이프라인 출력을 투명 윈도우로 표시
> 상태: Step 1 code complete (WASAPI hotfix 포함), Step 2 착수

---

## 목표 한 줄

Step 1 파이프라인의 STT 출력을 **콘솔 대신(또는 동시에) 화면 상단/하단의 반투명 오버레이 윈도우**로 실시간 표시한다. PPT 슬라이드쇼 등 다른 창 위에 항상 떠 있어야 한다.

---

## Step 2 범위 (이것만 만든다)

1. **PyQt6 투명 오버레이 윈도우**
   - frameless, always-on-top, 반투명 배경 (alpha 0.75)
   - 화면 하단 중앙 고정 (기본), 설정으로 상단도 선택 가능
   - 폭: 화면 폭의 80% 정도, 높이: 최대 5줄까지 표시
   - 최근 자막 5줄 유지, 자동 스크롤 (새 발화 추가 시 오래된 줄 제거)
   - 폰트: 시스템 폰트 (Pretendard → 나눔고딕 → 맑은 고딕 순 fallback), 20pt, 흰색 텍스트 + 검정 배경 반투명
   - 타임스탬프 prefix: `[HH:MM:SS]` 회색 소형 폰트, 본문은 흰색

2. **PPT 슬라이드쇼 위 렌더링 (리스크 R-02 대응)**
   - `Qt.WindowStaysOnTopHint` + Win32 `SetWindowPos(HWND_TOPMOST)` 500ms 주기 재설정 타이머
   - 마우스 이벤트 클릭 투과 (`Qt.WindowTransparentForInput`)

3. **시스템 트레이 아이콘**
   - 상태 표시 (idle / recording / error)
   - 컨텍스트 메뉴: `시작` / `중지` / `오버레이 표시/숨김` / `종료`
   - 좌클릭 → 오버레이 표시/숨김 토글

4. **파이프라인 → UI 브리지**
   - 기존 `RealtimePipeline`의 콘솔 print 경로는 **유지** (디버깅용)
   - 자막 이벤트(`(timestamp, text, confidence)`)를 Qt 스레드에 안전하게 전달
   - 통합 방식: **qasync 라이브러리** 사용 (Qt + asyncio 이벤트 루프 통합, 가장 안정)

5. **config.yaml 확장**
   - `overlay.position`: `"bottom"` / `"top"`
   - `overlay.opacity`: 0.0~1.0
   - `overlay.max_lines`: 정수
   - `overlay.font_family`, `overlay.font_size`
   - `overlay.show_timestamp`: bool

**Step 2에서 만들지 않는 것**: SQLite 로깅(→ Step 3), 화자분리(→ Step 4), 화자별 색상(→ Step 4), 위치 드래그 이동(→ Step 2b 필요 시), LLM 연동(→ Step 5+)

---

## 기술 결정 (Builder는 이대로 구현)

| 항목 | 값 | 비고 |
|---|---|---|
| UI 프레임워크 | PyQt6 | 이미 Ideation에서 확정 |
| 이벤트 루프 통합 | `qasync>=0.27` | asyncio + Qt 단일 스레드 통합 (공식 추천) |
| Windows Z-order | `ctypes.windll.user32.SetWindowPos` | PyQt의 `WindowStaysOnTopHint`만으로는 PPT 전체화면 위 불완전 |
| 폰트 로드 | `QFontDatabase` 시스템 검색, fallback 체인 | 패키징 시 ttf 동봉은 Step 11 |
| 트레이 아이콘 | `QSystemTrayIcon` | PyQt6 내장 |
| 아이콘 리소스 | 임시 SVG/PNG 또는 Qt 표준 아이콘 `QStyle.StandardPixmap` | 커스텀 아이콘은 Step 11 |
| 자막 데이터 전달 | `pyqtSignal(str, str, float)` (timestamp, text, confidence) | 스레드 안전 |
| 파이프라인 실행 | Qt 메인 스레드의 qasync 이벤트 루프 | 별도 스레드 X (복잡도 축소) |

---

## 요구사항 — 동작 정의

### R-01: 오버레이 표시
- 프로그램 시작 시 오버레이 윈도우가 자동으로 화면 하단 중앙에 나타남
- 윈도우 테두리/타이틀바 없음 (frameless)
- 배경 반투명 (기본 alpha 0.75)
- 자막 없는 초기 상태에서는 "마이크 대기 중..." 플레이스홀더 표시

### R-02: 실시간 자막 표시
- 파이프라인이 STT 결과를 emit하면 즉시 오버레이에 새 줄 추가
- 최근 5줄 유지, 초과 시 오래된 줄부터 사라짐 (페이드아웃 0.3초)
- 각 줄 형식: `[HH:MM:SS] 인식된 텍스트`

### R-03: PPT 위 상시 표시 (R-02 리스크)
- PowerPoint 슬라이드쇼(F5) 실행 중에도 오버레이가 위에 유지
- 500ms 주기로 `SetWindowPos(HWND_TOPMOST)` 재호출

### R-04: 트레이 아이콘
- 최소화/숨김 상태에서도 트레이 아이콘으로 제어 가능
- `시작`/`중지`: 파이프라인 상태 토글 (마이크 캡처 on/off)
- `오버레이 표시/숨김`: 창 가시성 토글
- `종료`: 정상 종료 (Ctrl+C와 동일 경로)

### R-05: 클릭 투과
- 오버레이 영역 클릭 시 뒤쪽 창(예: PPT)으로 이벤트 전달
- `Qt.WindowTransparentForInput` + `WS_EX_LAYERED | WS_EX_TRANSPARENT`

### R-06: 안정 종료
- 트레이 메뉴 `종료` 또는 `Ctrl+C` 시 Step 1과 동일한 정리 경로 재사용
- 마이크 stop → 큐 drain → VAD flush → STT 마무리 → WAV close → Qt app quit

---

## 폴더/파일 변경

### 신규 파일

```
src/overlay/
├── __init__.py
├── window.py              # OverlayWindow (QWidget, frameless + transparent)
├── subtitle_widget.py     # SubtitleView (줄 스택, 페이드 관리)
├── tray_icon.py           # OverlayTrayIcon (QSystemTrayIcon)
└── zorder_keeper.py       # Windows SetWindowPos 500ms 타이머

src/app/
├── __init__.py
└── qt_app.py              # QApplication 부트스트랩 + qasync 통합
```

### 수정 파일

- `main.py` — asyncio.run 엔트리를 qasync 기반으로 교체. Qt app 생성 + 오버레이 생성 + 파이프라인 태스크 실행.
- `src/pipeline/realtime_pipeline.py` — STT 결과 emit 시점에 콜백 1개 더 호출 (subtitle_emitted). 콘솔 print는 유지.
- `config.yaml` — `overlay:` 섹션 추가.

---

## config.yaml 증분 (Step 2 추가)

```yaml
overlay:
  enabled: true
  position: "bottom"           # bottom | top
  opacity: 0.75                # 0.0 ~ 1.0
  max_lines: 5
  fade_duration_ms: 300
  font_family: "Pretendard, 나눔고딕, 맑은 고딕, Arial"
  font_size: 20
  text_color: "#FFFFFF"
  background_color: "#000000"
  show_timestamp: true
  click_through: true
  zorder_reassert_interval_ms: 500
  width_ratio: 0.8             # 화면 폭 대비 오버레이 폭 비율
  margin_bottom_px: 80         # 작업표시줄 위 여백
```

---

## qasync 통합 패턴 (레퍼런스)

```python
# src/app/qt_app.py (골격만 제시 — Builder가 살 붙임)
import asyncio
import qasync
from PyQt6.QtWidgets import QApplication

def run_app(pipeline, overlay_window, tray_icon):
    app = QApplication.instance() or QApplication([])
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    overlay_window.show()
    tray_icon.show()

    with loop:
        loop.create_task(pipeline.run())  # 기존 RealtimePipeline.run()
        loop.run_forever()
```

---

## 자막 이벤트 흐름

```
RealtimePipeline._stt_consumer_loop
        │ (utterance 텍스트 확정)
        ▼
  콜백 호출: self._on_subtitle(ts, text, confidence)
        │
        ▼  (main.py에서 주입한 콜백)
  OverlayWindow.append_subtitle.emit(ts, text, confidence)
        │  (pyqtSignal — Qt 슬롯으로 스레드 안전하게 전달)
        ▼
  SubtitleView.add_line(ts, text) → QLabel append + fade 관리
```

- `self._on_subtitle`는 파이프라인 __init__에 Optional 콜백으로 주입. None일 수 있음 (콘솔 모드)
- 콘솔 print는 유지 (기존 동작 비파괴)

---

## PPT 슬라이드쇼 위 Z-order 재설정 (Windows 전용)

```python
# src/overlay/zorder_keeper.py
import ctypes
from ctypes import wintypes
from PyQt6.QtCore import QTimer

HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010

def reassert_topmost(hwnd: int) -> None:
    ctypes.windll.user32.SetWindowPos(
        wintypes.HWND(hwnd), wintypes.HWND(HWND_TOPMOST),
        0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )
```

500ms 타이머로 `reassert_topmost(window.winId())` 반복 호출.

---

## requirements.txt 추가

```
PyQt6>=6.5.0
qasync>=0.27.0
```

---

## 구현 지침 (Builder가 반드시 따를 것)

### 1) asyncio ↔ Qt 통합
- 별도 스레드 X. qasync로 단일 이벤트 루프.
- 파이프라인의 `asyncio.to_thread(STT)` 호출은 그대로 동작 (qasync가 asyncio 호환 루프 제공).

### 2) 파이프라인 콜백 주입 — 비파괴 변경
- `RealtimePipeline.__init__`에 `on_subtitle: Optional[Callable[[float, str, float], None]] = None` 추가
- STT 결과 emit 지점에서 콜백 있으면 호출, 없으면 기존 동작(콘솔 print만)
- **Step 1 기존 동작 완전 보존** — 콜백 없이 실행 시 기존 콘솔 모드와 동일

### 3) 오버레이 윈도우 플래그 (정확히)
```python
flags = (
    Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.Tool                    # 작업표시줄에 안 보이게
    | Qt.WindowType.WindowTransparentForInput  # 클릭 투과
)
self.setWindowFlags(flags)
self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
```

### 4) 폰트 fallback
- `QFontDatabase.families()`에서 config의 fallback 체인을 순서대로 검색
- 첫 번째로 존재하는 폰트 사용, 모두 없으면 `QFont()` 기본

### 5) 트레이 아이콘 필수 체크
- `QSystemTrayIcon.isSystemTrayAvailable()` 체크 후 생성
- 미지원 환경이면 로그 경고 + 오버레이만 실행 (종료 단축키는 터미널 Ctrl+C)

### 6) Windows 경로/에러 (CLAUDE.md 준수)
- 모든 경로 pathlib
- `raise` 메시지: 함수명 + 동작 + 원인
- 시크릿 없음, config에서 로드

---

## Step 1 Follow-ups (Step 2에서 같이 정리)

SESSION-CHECKPOINT에 기록된 7개 중 아래만 이번 Step에서 정리:

1. `requirements.txt` `scipy` 제거 (실제로 안 씀)
2. `src/audio/vad.py:182-183` comment drift 정정
3. `src/stt/realtime_stt.py` `Iterable` → `Iterator`

나머지(print 위치, lock, AudioConfig 노출, .env.example 주석)는 Step 3 이후로 이월.

---

## PoC 성공 기준 (Step 2 완료 판정)

- [ ] `python main.py` 실행 시 오버레이 윈도우가 화면 하단 중앙에 나타남
- [ ] 발화 시 2초 이내 오버레이에 새 줄 추가됨
- [ ] 최근 5줄 유지, 초과 시 오래된 줄 자연스럽게 사라짐
- [ ] PowerPoint 슬라이드쇼(F5) 위에서도 오버레이 계속 표시됨 (**PO 실기 검증 필수**)
- [ ] 오버레이 영역 클릭 시 뒤 창으로 이벤트 통과
- [ ] 트레이 아이콘으로 `시작`/`중지`/`종료` 동작
- [ ] Ctrl+C 또는 트레이 `종료` 시 마이크 stop → WAV close → app quit 순서대로 정상 종료
- [ ] Step 1 기능(콘솔 출력, WAV 녹음) 100% 회귀 없음

---

## Flag (Builder가 추측하지 말 것)

- ⚠️ **qasync 사용 필수**. `asyncio.run()` + `QApplication.exec()` 직접 조합 금지 (이벤트 루프 충돌).
- ⚠️ **화자별 색상은 이번 Step에서 구현 X**. Step 4(화자분리) 이후 단일 branch에서 적용.
- ⚠️ **드래그로 위치 이동 기능 X**. `Qt.WindowTransparentForInput`이면 드래그도 투과되므로 설정파일 기반 위치만 지원.
- ⚠️ **아이콘 리소스는 Qt 표준 또는 임시 SVG**. 커스텀 로고 제작은 Step 11.
- ⚠️ **SQLite 로깅 X**. Step 3에서 별도 설계.
- ⚠️ **테스트 미작성** — Step 1과 동일 정책.
- ⚠️ **main.py의 qasync 전환이 Step 1 콘솔 모드를 깨뜨리지 않도록**. `overlay.enabled: false`면 기존 asyncio.run() 경로 사용하는 2-way branch 필수.

---

## Builder 완료 시

1. `handoff/REVIEW-REQUEST.md` 작성 (생성/수정 파일, 성공 기준 코드 리뷰 결과, Step 1 follow-up 정리 내용)
2. `handoff/BUILD-LOG.md` Step 2 상태 업데이트
3. 한 줄 보고: "Step 2 빌드 완료, 리뷰 요청 제출"
