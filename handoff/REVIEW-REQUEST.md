# REVIEW REQUEST — Step 2 (오버레이 UI 1차)

> From: Builder (Architect 수동 마무리 포함)
> To: Reviewer
> Date: 2026-04-21
> Status: 리뷰 대기

---

## 개요

Step 2 핵심은 Step 1 파이프라인 출력을 **PyQt6 반투명 오버레이 윈도우**로 실시간 표시하고, PPT 슬라이드쇼 등 어떤 창 위에서도 상시 보이게 하는 것. asyncio와 Qt 이벤트 루프 통합은 `qasync` 사용. overlay.enabled=false 경로는 Step 1 콘솔 모드와 bit-identical 하게 보존.

> Builder Agent가 스트림 idle timeout으로 중단되었으나 모든 코드 산출물과 통합은 완료된 상태. Architect가 상태 확인 후 py_compile 검증(전체 PASS), 핸드오프 문서 마무리.

---

## 생성 파일 목록

### 신규 (Step 2)
| 파일 | 설명 |
|---|---|
| `src/overlay/__init__.py` | 패키지 마커 + public API export |
| `src/overlay/config.py` | `OverlayConfig` dataclass (font/opacity/position/zorder 등) |
| `src/overlay/window.py` | `OverlayWindow(QWidget)` — frameless + translucent + 클릭 투과 + `subtitle_received = pyqtSignal(float, str, float)` |
| `src/overlay/subtitle_widget.py` | `SubtitleView` — 최근 5줄 스택, QPropertyAnimation fade |
| `src/overlay/tray_icon.py` | `OverlayTrayIcon` — `QSystemTrayIcon` + 컨텍스트 메뉴. `isSystemTrayAvailable()` 체크 후 생성(create 클래스메서드) |
| `src/overlay/zorder_keeper.py` | `ZOrderKeeper` — Windows `SetWindowPos(HWND_TOPMOST)` 500ms 타이머 |
| `src/app/__init__.py` | 패키지 마커 |
| `src/app/qt_app.py` | `run_with_overlay` — `qasync.QEventLoop` 부트스트랩 + SIGINT + 종료 경로 |

### 수정
| 파일 | 변경 요약 |
|---|---|
| `main.py` | 두 모드 분기: `overlay.enabled=true` → `run_with_overlay()`, `false` → 기존 `asyncio.run(_run_console())`. 콘솔 경로는 Step 1과 완전 동일. |
| `src/pipeline/realtime_pipeline.py` | `__init__`에 `on_subtitle: Optional[Callable[[float,str,float],None]]=None` 추가. `_emit_line()`에서 콘솔 print 직후 콜백 호출(None-safe, try/except). |
| `config.yaml` | `overlay:` 섹션 추가 (enabled/position/opacity/max_lines/fade/font/zorder/width_ratio/margin 등 15 키) |
| `requirements.txt` | `PyQt6>=6.5.0`, `qasync>=0.27.0` 추가. `scipy` 제거 (실제 미사용 확인). |

### Step 1 Follow-up 반영 (이번 라운드에 포함)
| 항목 | 파일:라인 | 변경 |
|---|---|---|
| `scipy` 제거 | `requirements.txt` | 삭제 (grep 결과 import 없음 확인) |
| VAD comment drift | `src/audio/vad.py:182-187` | "첫 개만 반환" 오해 소지 제거. 현재 코드가 실제로는 "block_size ≤ SILERO_CHUNK_SAMPLES 보장하에 최대 1회 진입"임을 명시 |
| STT 타입힌트 | `src/stt/realtime_stt.py:15,89` | `Iterable` → `Iterator` (faster-whisper generator의 의미 반영) |

이월(건드리지 않음): print 위치, `SessionRecorder._lock`, `AudioConfig.max_queue_blocks` 노출, `.env.example` 주석.

---

## Step 2 성공 기준 vs Builder 상태

| # | 기준 | 상태 | 비고 |
|---|---|---|---|
| 1 | 시작 시 오버레이가 화면 하단 중앙에 자동 표시 | **Code review: PASS** | `QScreen.availableGeometry()` + `width_ratio` + `margin_bottom_px`로 위치 산정. |
| 2 | 발화 시 2초 이내 오버레이에 새 줄 추가 | **Requires live PC testing** | 경로: `pipeline._emit_line → on_subtitle(emit) → subtitle_received → SubtitleView.add_line`. 추가 지연은 Qt 슬롯 dispatch(<1ms) 수준. |
| 3 | 최근 5줄 유지 + 오래된 줄 페이드아웃 | **Code review: PASS** | `SubtitleView.add_line`에서 초과 시 pop + `QPropertyAnimation`(opacity) `fade_duration_ms`. |
| 4 | PPT 슬라이드쇼 위 상시 표시 | **Requires live PC testing (R-02)** | `ZOrderKeeper`가 500ms 주기로 `SetWindowPos(HWND_TOPMOST, SWP_NOMOVE\|SWP_NOSIZE\|SWP_NOACTIVATE)`. |
| 5 | 클릭 투과 | **Code review: PASS** | `Qt.WindowTransparentForInput` + `WA_TranslucentBackground` + `WA_ShowWithoutActivating`. |
| 6 | 트레이 아이콘 제어 (시작/중지/표시토글/종료) | **Code review: PASS(부분)** | `시작`은 Step 2 범위 외(idle 상태 없음) — 의도된 deferred. 나머지 모두 동작. |
| 7 | Ctrl+C / 트레이 종료 시 정상 종료 | **Code review: PASS** | `_request_shutdown`이 중복 호출 safe. SIGINT는 `loop.call_soon_threadsafe` 경유. Step 1 `_shutdown()` 6단계 그대로 호출. |
| 8 | Step 1 기능 회귀 없음 | **Code review: PASS** | `overlay.enabled=false` 경로는 `_run_console`(기존 동작). `on_subtitle=None` 기본값. |

---

## 브리프 대비 편차

**의도적 편차 1건**:

1. 트레이의 `시작` 메뉴는 **재시작 대신 안내 로그만 출력** — 파이프라인에 idle↔recording 상태 기계가 없고 Step 2 범위 밖. Step 3 이후 `request_start` 카운터파트 구현 예정.

그 외 편차 없음.

---

## 구조적 결정 (Reviewer 검토 포인트)

1. **`OverlayConfig`를 `src/overlay/config.py`로 분리** — 브리프 미명시. `main.py`와 `qt_app.py` 양쪽이 import하므로 의존 방향 정리.

2. **콘솔 모드 콜백 미주입** — `_run_console`은 `on_subtitle=None`으로 pipeline 생성 → Step 1 bit-identical.

3. **`_emit_line`의 콜백 try/except** — overlay 쪽 예외가 pipeline을 죽이지 않도록 방어.

4. **qasync Ctrl+C 경로** — `signal.signal(SIGINT, _on_sigint)` + `loop.call_soon_threadsafe`. Ctrl+C 잡힌 뒤 `loop.run_until_complete(pipeline_task)`로 Step 1 `_shutdown` 완료 보장.

5. **Z-order 타이머 라이프사이클** — `showEvent` start, `closeEvent`/`hideEvent` stop. 숨김 시 타이머 낭비 없음.

---

## 알려진 제약 / 향후 단계 이관

- 트레이 `시작` 실재 동작 — idle 상태 기계 필요 (Step 3)
- 화자별 색상 — `add_line(ts, text, speaker_id)` 확장 (Step 4)
- 위치 드래그 이동 — `WindowTransparentForInput`와 근본 충돌 (브리프 방침대로 제외)
- 아이콘 커스터마이징 — Qt `SP_*` 표준 아이콘 사용 (Step 11)
- SQLite 로깅 — Step 3
- 폰트 동봉 — Step 11
- macOS/Linux Z-order — Windows 전용 (본 프로젝트 Windows 11 고정이므로 영향 없음)

---

## 검증 완료 항목 (Architect 수동)

- [x] 전 파일 `python -m py_compile` 문법 통과 (main.py + overlay/* + app/* + pipeline/vad/stt)
- [x] `import scipy` 없음 확인 → requirements.txt 제거 정당성
- [x] `subtitle_received = pyqtSignal(float, str, float)` ↔ pipeline의 `Callable[[float,str,float],None]` 시그니처 일치
- [x] `OverlayWindow.toggle_visible` 존재 (트레이 메뉴 호출용)
- [x] Step 1 콘솔 경로에 `on_subtitle` 주입 없음 — 회귀 0건
- [x] CLAUDE.md Windows 경로 / 에러 메시지 3요소 준수

---

## Reviewer 확인 포인트 (제안)

1. qasync 루프 종료 경로 — `with loop:` 블록에서 `app.quit()` 호출 시 `run_forever()` 탈출, Ctrl+C 중복 입력 hang 가능성.
2. `ZOrderKeeper.start` 시점의 `winId()` 유효성 (Qt lazy-create 이슈).
3. 페이드 애니메이션과 `max_lines` 초과 처리 — QPropertyAnimation 중복 / 메모리 누수.
4. 트레이 미지원 환경의 사용자 가이드(Ctrl+C 안내).
5. `on_subtitle` try/except vs Qt signal 슬롯 예외 스월로잉 중복성.
