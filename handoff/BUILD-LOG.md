# BUILD LOG — MeetingOverlay

> 실시간 회의록 + 오버레이 자막 시스템
> Owner: hrlee@shinhan.com
> Architect: Claude (senior lead)

---

## Project Decisions (2026-04-21)

| # | 결정 | 내용 |
|---|---|---|
| D-01 | 언어 | Python 3.11 단일 스택 |
| D-02 | 외부망 정책 | 전면 허용 — HuggingFace / Claude API / Clova API 사용 가능 |
| D-03 | 사용자 범위 | 팀 내 소수 5~10명 — Inno Setup 인스톨러 배포 |
| D-04 | 진입 방식 | Week 1 PoC 즉시 착수 (EARS 스펙은 Week 1 완료 후 작성) |

---

## Roadmap

| Week | 목표 | 상태 |
|---|---|---|
| Week 1 | PoC — 오디오 캡처 + VAD + 실시간 STT 콘솔 출력 + WAV 녹음 | 🟡 진행 중 |
| Week 2 | 오버레이 UI + SQLite 로깅 | ✅ Step 2 DEPLOYED (오버레이만 완료, SQLite는 Step 3) |
| Week 3 | diart 실시간 화자분리 통합 | ⏳ 대기 |
| Week 4 | 사후 파이프라인 + Claude 회의록 생성 + Inno Setup | ⏳ 대기 |

---

## Step Log

### Step 1 — 오디오 캡처 + VAD + 실시간 STT (콘솔 출력)
- 상태: ✅ Code complete, PoC 실측 대기 (PO)
- 개시: 2026-04-21
- Builder 완료: 2026-04-21 (Round 1)
- Review Round 1: 3 HIGH / 2 MEDIUM / 6 LOW 식별
- Builder Revision 2: 3 HIGH + 2 MEDIUM + 1 LOW landmine 수정
- Review Round 2: CLEAR with follow-ups (cosmetic comment drift만 Step 2로 이월)
- Code complete: 2026-04-21
- Live PoC 검증: ⏳ PO 실기 테스트 대기 (RTX 4060 + 마이크)
- Hotfix (2026-04-21): WASAPI 디바이스에서 `-9997 Invalid sample rate` 수정
  → `src/audio/capture.py` start()에 `sd.WasapiSettings(auto_convert=True)` 자동 주입
  → 48kHz 내장 마이크 네이티브 입력을 PortAudio 공유모드 리샘플링으로 16kHz 변환

### Step 1 Follow-ups
**Step 2에서 처리 완료 (3건)**:
- ✅ `requirements.txt` `scipy` 제거
- ✅ `src/audio/vad.py:182-187` comment drift 정정
- ✅ `src/stt/realtime_stt.py` `Iterable` → `Iterator`

**Step 3 이후로 이월 (4건)**:
- `VAD 초기화 완료` print 위치 정정
- `SessionRecorder._lock` 단일 writer 재평가
- `AudioConfig.max_queue_blocks` 노출 검토
- `.env.example` Step 9 주석 추가

### Step 2 — 오버레이 UI
- 상태: ✅ **DEPLOYED** — Live PoC 통과 (PO 확인 "된다" 2026-04-21)
- 개시: 2026-04-21
- Builder 완료: 2026-04-21
- Review Round 1: CLEAR with follow-ups (BLOCKER 0 / HIGH 0 / MEDIUM 1 / LOW 4)
- Architect 즉시 수정: MEDIUM 1건(트레이 "오버레이 표시/숨김" 중복 항목 → aboutToShow 기반 동적 라벨 토글 1개로 통합)
- LOW 4건 이월 (Step 3):
  - `OverlayConfig`가 `window.py`를 통해 재수출되는 import 경로 정리
  - `pipeline_task`가 KeyboardInterrupt fallback 경로에서만 사용되는 점
  - `tray.set_state("recording")`가 모델 로드 전에 호출됨 (순서 조정)
  - `QFontDatabase.families()` 라인별 반복 호출 → 1회 캐싱
- 추가 의존성: `PyQt6>=6.5.0`, `qasync>=0.27.0` — `pip install -r requirements.txt` 재실행 필요
- Live 검증 항목: R-02(PPT 슬라이드쇼 위 오버레이) 필수

---

## Known Gaps (Out of Current Step)

- 오버레이 UI (Step 4+)
- SQLite 로깅 (Step 5)
- 화자분리 (Step 7)
- Claude API 연동 (Step 9)
- Inno Setup 패키징 (Step 11)

---

## Risk Register

| ID | 위험 | 심각도 | 상태 |
|---|---|---|---|
| R-01 | 외부 API 보안 승인 | CRITICAL | ✅ 해소 (전면 허용) |
| R-02 | PPT 슬라이드쇼 위 오버레이 | HIGH | ✅ Step 2 Live PoC 통과 (2026-04-21) |
| R-03 | RTX 4060 VRAM 8GB 병목 | MEDIUM | INT8 완화책 적용 예정 |
| R-04 | 한국어 STT 정확도 | MEDIUM | initial_prompt + 환각 필터 + large-v3 적용 (2026-04-22) |
| R-05 | diart 실시간 화자분리 정확도 | MEDIUM | Week 3 스파이크 예정 |
| **R-08** | **Android 폰(S25) 회의 마이크 사용의 컴플라이언스** | HIGH | ❌ **2026-04-22 PO 결정으로 정식/실험 양쪽 모두 경로 제외**. scrcpy + VB-CABLE 기반 연동 시도했으나 PO가 금일 전체 취소 지시. 관련 변경사항(capture.py 폴백 체인, config.yaml VB-CABLE device, initial scrcpy/VB-CABLE 가이드)은 폐기. 다만 VB-CABLE 자체는 PC에 설치 상태로 남아있어 디바이스 인덱스가 재배열됨(향후 제거 원하면 별도 제어판에서 드라이버 제거). |
