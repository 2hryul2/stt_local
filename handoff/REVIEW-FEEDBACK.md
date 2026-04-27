# REVIEW FEEDBACK — Step 2 (Round 1)

> From: Reviewer
> Date: 2026-04-21
> Verdict: CLEAR with follow-ups

## Summary
Step 2 brings up a clean PyQt6 overlay UI on top of the Step 1 pipeline without regressing console mode. qasync integration is textbook (QApplication → QEventLoop → set_event_loop, single `with loop:` scope), the shutdown path is well-sequenced and idempotent, and the overlay.enabled=false branch remains bit-identical to Step 1 (no PyQt6 import at top level, no callback injection). Z-order reassert uses lazy HWND fetch so showEvent timing is safe. Biggest wins: defensive `on_subtitle` try/except in `_emit_line`, idempotent `_request_shutdown`, Z-order start/stop bound to showEvent/hideEvent. Biggest concerns are minor: tray menu has two semantically identical entries ("표시"/"숨김" both call toggle), `OverlayConfig` is re-exported via `window.py` instead of imported directly from `config.py`, and `pipeline_task` created inside `with loop:` uses `run_forever()` whose exit via `app.quit()` may not guarantee the task has fully awaited — though `_runner`'s own `finally` means in practice the 6-step shutdown completes before `app.quit()` is called, so this is defense-in-depth only. No blockers, no Step 1 regressions.

## Findings

### BLOCKER
_(none)_

### HIGH
_(none)_

### MEDIUM
- **src/overlay/tray_icon.py:119-125** — Two menu items "오버레이 표시" and "오버레이 숨김" both wired to the same `on_toggle` callback. Functionally works but confuses the user: whichever item is clicked, the visibility toggles regardless of label. Why it matters: low-severity UX smell that will surface in first PO testing. Fix (deferrable to Step 2b): collapse to a single "오버레이 표시/숨김" action, or have the action dynamically update its label via `menu.aboutToShow.connect(...)` reading `overlay_window.isVisible()`. Either acceptable.

### LOW / NIT
- **src/app/qt_app.py:26** — `from src.overlay.window import OverlayConfig, OverlayWindow`. `OverlayConfig` lives in `src/overlay/config.py` and is merely re-exported by `window.py`'s imports. Prefer `from src.overlay.config import OverlayConfig` + `from src.overlay.window import OverlayWindow`, or use the package-level `from src.overlay import OverlayConfig` (already exported in `__init__.py`). Current form works but makes the import graph harder to reason about.
- **src/app/qt_app.py:126-135** — `pipeline_task` is captured only for the `KeyboardInterrupt` fallback path. On the normal path (`_runner.finally` → `app.quit()` → `run_forever()` returns), the task is already complete by definition. No bug, but the unused-in-happy-path variable is slightly misleading. A comment clarifying "only used on KeyboardInterrupt fallback" would help.
- **src/overlay/tray_icon.py:42** — Initial icon is `SP_MediaPlay`, duplicated with `set_state("recording")` in `qt_app.py:99` which immediately switches to `SP_MediaStop`. The brief moment of "play icon at startup" is invisible in practice; a NIT.
- **src/overlay/subtitle_widget.py:74-78** — `_resolve_font` called twice per new line (body + timestamp), each time re-computing `QFontDatabase.families()`. For Step 2 scale (≤5 lines on new utterance) this is negligible; could cache the families set and/or the resolved body/ts QFont at `SubtitleView.__init__`.
- **src/app/qt_app.py:97-99** — `tray.set_state("recording")` is called eagerly at startup, before the pipeline's model has actually loaded. State is cosmetic in Step 2, so fine; future Step 3 will want this tied to a real state machine.

## Step 1 Follow-up Verification
- [x] scipy removed and truly unused — `grep "import scipy\|from scipy"` across `src/` and `main.py` returns **0 matches**. `requirements.txt` no longer lists scipy. `src/audio/recorder.py:6` comment confirms "scipy 의존 불필요".
- [x] VAD comment drift fixed correctly — `src/audio/vad.py:182-187` now states "block_size ≤ SILERO_CHUNK_SAMPLES 보장 하에(RealtimePipeline.run의 assert 참조) 한 feed 호출당 실제로 처리되는 청크는 최대 1개". Matches the actual loop behavior (single pass under the assert in `RealtimePipeline.run:175-179`).
- [x] STT Iterable → Iterator applied — `src/stt/realtime_stt.py:15` `from typing import Iterator, Optional`, `:89` `def _run_inference(self, audio: np.ndarray) -> Iterator:`. No other uses of `Iterable` remain. Behavior unchanged.

## Brief Compliance Check
- [x] qasync used (no `asyncio.run` + `app.exec` mix) — `qt_app.py:42-43` + `with loop:` at `:125`; no `app.exec()` anywhere in the overlay branch.
- [x] Window flags exact per brief — `window.py:38-47`: `FramelessWindowHint | WindowStaysOnTopHint | Tool | WindowTransparentForInput` (conditional on `cfg.click_through`) + `WA_TranslucentBackground` + `WA_ShowWithoutActivating`.
- [x] Z-order ctypes reassert timer implemented — `zorder_keeper.py:28-56` uses `ctypes.windll.user32.SetWindowPos` with `HWND_TOPMOST | SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE`. Timer interval from `cfg.zorder_reassert_interval_ms` (`window.py:71`). Lazy HWND via provider lambda handles lazy-create correctly; `_on_tick` returns early if `hwnd == 0`.
- [x] Two-mode main.py (overlay.enabled true/false) — `main.py:216-230` branches cleanly. PyQt6/qasync import is inside `if overlay_cfg.enabled:` branch at `:219` (lazy).
- [x] `overlay.enabled: false` regression = zero (Step 1 bit-identical) — `_run_console` (`main.py:173-202`) constructs `RealtimePipeline(pipeline_cfg)` with no `on_subtitle`. `_emit_line` short-circuits the callback path when `self._on_subtitle is None`. Console print line unchanged.
- [x] All config keys present — 15 keys in `config.yaml` (enabled, position, opacity, max_lines, fade_duration_ms, font_family, font_size, text_color, background_color, show_timestamp, click_through, zorder_reassert_interval_ms, width_ratio, margin_bottom_px, margin_top_px). `OverlayConfig` covers all 15. `margin_top_px` is an addition beyond the brief — justified by `position: top` support.
- [x] Windows path rules, error-message 3-요소 — all paths via `pathlib.Path`; error messages include function name + operation + cause (e.g. `[main._load_config] 설정 파일 파싱 실패 - path=... 원인=...`, `[ZOrderKeeper._on_tick] HWND 조회 실패 - 원인=...`).

## Scope Discipline
- [x] No SQLite — no sqlite imports/usage in new files.
- [x] No speaker color — no speaker_id / color-per-speaker logic in `subtitle_widget.py`.
- [x] No drag-to-move — `WindowTransparentForInput` makes it impossible anyway; no mousePressEvent / mouseMoveEvent handlers added.
- [x] No tests added — `tests/` untouched (per brief's "테스트 미작성" flag).
- [x] No unrelated refactors — `realtime_pipeline.py` diff is additive only: new `on_subtitle` param in `__init__`, None-safe call in `_emit_line`. No other behavior changes. Step 1 shutdown 6-step sequence intact.

## Recommendation to Architect
Deploy Step 2. The MEDIUM tray menu duplication and LOW-tier import/caching points are not worth blocking on — fold into Step 2b or the next touch of those files. Live PC testing (R-02 PPT slideshow overlay-on-top, click-through verification) is the only remaining gate.

**Step 2 clear with follow-ups**
