# SESSION CHECKPOINT

> Last updated: 2026-04-21 (세션 종료 시점)
> Project: MeetingOverlay — 실시간 회의록 + 오버레이 자막 시스템
> Owner: hrlee@shinhan.com
> Architect: Claude (senior lead)

---

## 현재 상태 (한 줄 요약)

**Step 1 code complete + Review Round 2 CLEAR.** PO의 RTX 4060 실기기 PoC 검증만 남음. 성공 시 Step 2(오버레이 UI) 착수.

---

## 진행 현황

### ✅ 완료
- 원본 기획서 분석 → Ideation 문서 생성
  - `ideation/ideation_실시간회의록오버레이_20260421_1539.md`
- PO 3가지 핵심 결정
  - 외부망 전면 허용
  - 사용자 범위: 팀 내 소수 5~10명 (Inno Setup 인스톨러)
  - Week 1 PoC 즉시 착수
- Step 1 구현 (Builder Round 1)
- Step 1 검증 (Reviewer Round 1) — 3 HIGH + 2 MEDIUM + 6 LOW 식별
- Step 1 수정 (Builder Revision 2) — 3 HIGH + 2 MEDIUM + 1 LOW landmine 반영
- Step 1 재검증 (Reviewer Round 2) — CLEAR with follow-ups

### 🟡 대기 중 (PO 액션 필요)
**Live PoC 검증** — 다음을 수행해야 Step 1 공식 완료:
1. Python 3.11 venv 생성 및 활성화
2. PyTorch CUDA 휠 설치 (RTX 4060)
   ```powershell
   pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121
   ```
3. 나머지 의존성 설치
   ```powershell
   pip install -r requirements.txt
   ```
4. 첫 실행 시 faster-whisper medium 모델 자동 다운로드 (~1.5GB, `%USERPROFILE%\.cache\huggingface\`)
5. `python main.py` 실행
6. 다음 6개 성공 기준 검증:
   - [ ] 한국어 발화 → 2초 이내 콘솔 출력
   - [ ] 일상 대화 정확도 85%+
   - [ ] 30분 연속 구동 VRAM 누수 없음 (nvidia-smi 모니터)
   - [ ] CPU 50% 이하
   - [ ] WAV가 회의 전체 길이만큼 손실 없이 저장
   - [ ] Ctrl+C 정상 종료

### ⏳ 다음 단계 (Step 1 승인 후)
- **Step 2**: 오버레이 UI + SQLite 로깅
  - PyQt6 투명 윈도우 (TOPMOST + Z-order 재설정 타이머)
  - PPT 슬라이드쇼 위 오버레이 실기기 검증 (R-02 리스크)
  - SQLite 스키마 구축 (meetings, utterances, meeting_summary)
  - Step 1 Follow-ups 일괄 반영

---

## 결정 등록부

| ID | 결정 | 일자 |
|---|---|---|
| D-01 | Python 3.11 단일 스택 | 2026-04-21 |
| D-02 | 외부망 전면 허용 (HuggingFace / Claude API / Clova API) | 2026-04-21 |
| D-03 | 팀 내 소수 5~10명 (Inno Setup 인스톨러) | 2026-04-21 |
| D-04 | Week 1 PoC 즉시 착수, EARS 스펙은 Week 1 완료 후 | 2026-04-21 |
| D-05 | STT `compute_type="int8_float16"` (VRAM 완화) | 2026-04-21 |
| D-06 | VAD 발화 완결성 기반 분할 (청크 분할 ❌) | 2026-04-21 |
| D-07 | Step 1 STT 직렬화 — 단일 consumer asyncio.Queue | 2026-04-21 (Review Round 2) |

---

## 리스크 등록부

| ID | 위험 | 심각도 | 상태 |
|---|---|---|---|
| R-01 | 외부 API 보안 승인 | CRITICAL | ✅ 해소 (전면 허용) |
| R-02 | PPT 슬라이드쇼 위 오버레이 | HIGH | ⏳ Step 2 착수 시 실기 검증 |
| R-03 | RTX 4060 VRAM 8GB 병목 | MEDIUM | INT8 적용, PoC 실측 대기 |
| R-04 | 한국어 STT 정확도 | MEDIUM | initial_prompt 전략, Step 3에서 사내용어 주입 |
| R-05 | diart 실시간 화자분리 정확도 | MEDIUM | Week 3 스파이크 예정 |
| R-06 | 오디오 원본 장기 저장 보안 | LOW | 30일 자동 삭제 정책 (Step 5) |
| R-07 | 설치 파일 크기 과다 | LOW | 모델 분리 다운로드 전략 (Step 11) |

---

## 핵심 파일 안내

| 파일 | 목적 |
|---|---|
| `ideation/ideation_실시간회의록오버레이_20260421_1539.md` | 아키텍처 분석 (언어/구현방안/제약/극복) |
| `handoff/ARCHITECT-BRIEF.md` | Step 1 기술 결정 및 구현 지침 |
| `handoff/REVIEW-REQUEST.md` | Builder Revision 2 자기보고 |
| `handoff/REVIEW-FEEDBACK.md` | Reviewer Round 2 최종 판정 |
| `handoff/BUILD-LOG.md` | 프로젝트 전체 로그 + 결정/리스크/Follow-ups |
| `doc/개발노트_실시간회의록오버레이_20260421.md` | 일자별 작업 기록 |
| `VERSION` | 0.1.0 |
| `main.py` | 엔트리포인트 |
| `config.yaml` | 전체 설정 |
| `requirements.txt` | 의존성 (PyTorch CUDA 휠은 별도 설치) |

---

## 다음 세션 시작 시

1. 이 파일(`SESSION-CHECKPOINT.md`)을 먼저 읽을 것
2. PO에게 Live PoC 검증 결과 확인
   - 성공 시 → Step 2 브리프 작성 착수
   - 실패 시 → 실패 원인 분석 후 재수정 라운드
3. git 적용 여부 확인 (현재 비-git 프로젝트) — Step 2 진입 전 `git init` 권장
