#!/usr/bin/env python3
"""M0 PoC: 워커 VM suspend가 호스트 RAPL 전력을 실제로 줄이는지 검증.

H1의 전제 — "단일 물리 CPU를 공유하는 3-VM 환경에서, 비운 워커 VM을 suspend하면
호스트 전력(RAPL)이 의미 있게 감소하는가" — 를 측정으로 1차 확인한다.

절차:
  1) baseline: 모든 워커 running 상태에서 전력 측정
  2) 대상 워커 suspend → settle 후 전력 측정
  3) 워커 resume(복구)
  4) baseline vs suspended 전력/에너지 비교 리포트

주의:
  - RAPL energy_uj 및 virsh 모두 root 권한 필요 → 'sudo python3 run_m0_poc.py' 로 실행 권장.
  - suspend 구간이 kubelet node-monitor-grace-period(~40s)를 넘기면 노드가 NotReady가 되어
    Pod eviction 위험. 기본값은 settle+measure < 35s 로 잡았다. 늘릴 땐 주의.

실행 예:
  sudo python3 H1/code/run/run_m0_poc.py --node k8s-worker02 --measure 15 --settle 5 --repeat 2
"""
from __future__ import annotations

import argparse
import os
import sys
import time

# powermodel 패키지 임포트 경로 보정
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from powermodel.rapl_sampler import RaplReader  # noqa: E402
from powermodel.vm_power import VmPower  # noqa: E402


def measure(reader: RaplReader, seconds: float, label: str) -> dict[str, float]:
    print(f"  [{label}] {seconds:.0f}s 측정 중...", flush=True)
    watts = reader.sample_power(seconds, interval_s=1.0)
    for name, w in watts.items():
        print(f"      {name:10s}: {w:6.2f} W")
    return watts


def main() -> int:
    ap = argparse.ArgumentParser(description="M0 PoC: VM suspend의 RAPL 전력 영향 측정")
    ap.add_argument("--node", default="k8s-worker02", help="suspend할 워커 노드(도메인)")
    ap.add_argument("--measure", type=float, default=15.0, help="각 구간 측정 시간(초)")
    ap.add_argument("--settle", type=float, default=5.0, help="suspend 후 안정화 대기(초)")
    ap.add_argument("--repeat", type=int, default=1, help="baseline/suspend 쌍 반복 횟수")
    args = ap.parse_args()

    reader = RaplReader()
    vp = VmPower()

    print("=" * 60)
    print("M0 PoC — VM suspend → host RAPL 전력 변화 측정")
    print("=" * 60)
    print("RAPL domains:", ", ".join(d.name for d in reader.domains))
    domains = vp.list_domains()
    print("VM 상태:")
    for n, st in domains.items():
        print(f"  {n:14s} {st}")
    if args.node not in domains:
        print(f"[에러] '{args.node}' 도메인을 찾을 수 없음.", file=sys.stderr)
        return 1

    suspend_window = args.settle + args.measure
    if suspend_window > 35:
        print(
            f"[경고] suspend 구간 {suspend_window:.0f}s 가 길어 노드 NotReady/eviction 위험. "
            "settle+measure를 35s 이하로 권장."
        )

    pkg_results: list[tuple[float, float]] = []  # (baseline_W, suspended_W) for package

    try:
        for i in range(args.repeat):
            print(f"\n--- Round {i + 1}/{args.repeat} ---")

            # 1) baseline (모두 running 보장)
            vp.resume(args.node)
            time.sleep(2)
            base = measure(reader, args.measure, "baseline (all running)")

            # 2) suspend 대상 워커
            print(f"  → suspend {args.node}")
            vp.suspend(args.node)
            print(f"     state: {vp.state(args.node)}")
            time.sleep(args.settle)
            susp = measure(reader, args.measure, f"{args.node} suspended")

            # 3) 즉시 복구
            print(f"  → resume {args.node}")
            vp.resume(args.node)
            print(f"     state: {vp.state(args.node)}")

            # package-0 기준 비교 수집
            pkg = "package-0" if "package-0" in base else next(iter(base))
            pkg_results.append((base[pkg], susp[pkg]))

            db = base[pkg] - susp[pkg]
            pct = (db / base[pkg] * 100) if base[pkg] else 0.0
            print(f"  Δ({pkg}): {db:+.2f} W  ({pct:+.1f}%)")

    finally:
        # 안전 복구
        print(f"\n[정리] {args.node} resume 보장")
        try:
            vp.resume(args.node)
        except Exception as e:  # noqa: BLE001
            print(f"  resume 실패(수동 확인 필요): {e}", file=sys.stderr)

    # 요약
    print("\n" + "=" * 60)
    print("결과 요약 (package-0)")
    print("=" * 60)
    bs = [b for b, _ in pkg_results]
    ss = [s for _, s in pkg_results]
    b_avg = sum(bs) / len(bs)
    s_avg = sum(ss) / len(ss)
    delta = b_avg - s_avg
    pct = (delta / b_avg * 100) if b_avg else 0.0
    print(f"  baseline 평균 : {b_avg:6.2f} W")
    print(f"  suspended 평균: {s_avg:6.2f} W")
    print(f"  절감          : {delta:+.2f} W  ({pct:+.1f}%)")
    print("-" * 60)
    if delta > 1.0:
        print("판정: ✅ suspend로 호스트 전력이 측정 가능하게 감소 → H1 측정 경로 유효.")
    else:
        print(
            "판정: ⚠️ 전력 변화 미미. 단일 물리 CPU 공유로 idle VM 영향이 작을 수 있음.\n"
            "      → shutdown(완전 종료) 비교 또는 시뮬레이터 전력모델 기반 평가로 전환 검토."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
