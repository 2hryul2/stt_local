"""마이크 입력 진단 스크립트.

config.yaml 의 device 설정을 무시하고, 사용 가능한 입력 디바이스 여러 개를
각각 5초씩 열어 실제 오디오가 들어오는지 RMS 레벨로 확인한다.

실행: python diagnose_mic.py
"""

from __future__ import annotations

import time
import sys
import numpy as np
import sounddevice as sd


def measure(device_idx: int, device_name: str, host_api: str, seconds: float = 5.0) -> float:
    """해당 디바이스에서 seconds 초 캡처, RMS 최대값 반환. 실패 시 -1."""
    levels: list[float] = []

    def cb(indata, frames, time_info, status):
        if status:
            pass
        mono = indata[:, 0] if indata.ndim > 1 else indata
        levels.append(float(np.sqrt(np.mean(mono * mono))))

    # 디바이스 native 채널 수 확인
    try:
        info = sd.query_devices(device_idx, "input")
        native_ch = int(info.get("max_input_channels", 0) or 0)
    except Exception:
        native_ch = 1

    # WASAPI auto_convert 적용
    extra = sd.WasapiSettings(auto_convert=True) if "WASAPI" in host_api else None

    # channels: 네이티브가 2+면 네이티브로, 아니면 1
    ch = native_ch if native_ch >= 2 else 1

    try:
        stream = sd.InputStream(
            device=device_idx,
            samplerate=16000,
            channels=ch,
            dtype="float32",
            callback=cb,
            extra_settings=extra,
        )
        stream.start()
        t_end = time.time() + seconds
        while time.time() < t_end:
            time.sleep(0.1)
        stream.stop()
        stream.close()
    except sd.PortAudioError as e:
        print(f"  ✗ 오픈 실패: {e}")
        return -1.0

    if not levels:
        return 0.0
    return max(levels)


def main():
    print("=" * 70)
    print("마이크 진단 — 각 디바이스를 5초씩 열어 RMS 측정")
    print("각 단계에서 **큰 소리로 '하나 둘 셋'** 말해주세요.")
    print("=" * 70)

    devices_all = sd.query_devices()
    input_devices = [
        (i, d) for i, d in enumerate(devices_all)
        if d["max_input_channels"] > 0
    ]

    # 원본 하드웨어 마이크만 필터 (VB-CABLE/스테레오믹스 제외)
    interesting = []
    for i, d in input_devices:
        name = d["name"]
        if "CABLE" in name or "Point" in name or "스테레오 믹스" in name:
            continue
        if "사운드 매퍼" in name or "주 사운드" in name:
            continue
        interesting.append((i, d))

    if not interesting:
        interesting = input_devices  # fallback

    results = []
    for i, d in interesting:
        host_api = sd.query_hostapis(d["hostapi"])["name"]
        name = d["name"][:50]
        print(f"\n[#{i}] {name}  ({host_api}, {d['max_input_channels']}ch)")
        print(f"       → 지금 말해주세요 (5초)...", end="", flush=True)
        rms = measure(i, name, host_api, 5.0)
        if rms < 0:
            status = "실패"
        elif rms < 0.001:
            status = "무음 (입력 없음)"
        elif rms < 0.01:
            status = "매우 작음"
        elif rms < 0.05:
            status = "약함"
        else:
            status = "정상"
        print(f"  RMS={rms:.4f}  [{status}]")
        results.append((i, name, host_api, rms, status))

    print("\n" + "=" * 70)
    print("진단 요약 (RMS 큰 순):")
    print("=" * 70)
    results.sort(key=lambda r: r[3], reverse=True)
    for i, name, host, rms, status in results[:10]:
        print(f"  #{i:3d}  {host:20s}  RMS={rms:.4f}  [{status}]  {name}")

    best = [r for r in results if r[3] >= 0.01]
    if best:
        i, name, host, rms, _ = best[0]
        print(f"\n권장: config.yaml audio.device: {i}   # {name} ({host})")
    else:
        print("\n⚠️  어떤 디바이스에서도 유의미한 신호 없음.")
        print("    Windows 설정 → 시스템 → 사운드 → 입력 에서 마이크 볼륨과")
        print("    음소거 상태를 확인하세요.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n중단됨.")
        sys.exit(0)
