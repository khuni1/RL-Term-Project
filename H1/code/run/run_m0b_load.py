#!/usr/bin/env python3
"""M0-B PoC (옵션 A): 부하 하에서 SPREAD vs PACK 의 호스트 전력 비교.

M0(idle suspend)에서 신호가 약했던 한계를 보완. 동일 총 작업량(2 vCPU-burn)을
(a) 두 워커에 분산(SPREAD) vs (b) 한 워커에 집중하고 다른 워커 suspend(PACK) 했을 때
호스트 RAPL 전력이 어떻게 달라지는지 측정한다.

측정 페이즈 (각각 settle 후 measure 동안 RAPL 평균):
  P0 baseline_idle : stress 없음, 두 워커 running           (참조)
  P1 SPREAD        : worker01=1cpu + worker02=1cpu (둘 다 running)
  P2 PACK_suspend  : worker01=2cpu, worker02 suspended
  P3 PACK_idle     : worker01=2cpu, worker02 running(idle)   (suspend 순효과 분리용)

비교 해석:
  SPREAD vs PACK_suspend  → H1 순효과(집중+노드 끄기)
  PACK_idle vs PACK_suspend → 순수 suspend 이득
  SPREAD vs PACK_idle     → 순수 집중(consolidation) 효과(둘 다 켜진 상태)

전제:
  - RAPL(root) + virsh(root) 필요 → 'sudo' 실행. kubectl은 KUBECONFIG로 사용자 설정 지정.
  - cpu-burner는 busybox(노드 캐시됨) sh 루프. CPU limit 없음(throttle 방지).
  - 각 suspend 구간 < node-monitor-grace-period(~40s) 유지.

실행 예:
  echo PW | sudo -S env KUBECONFIG=/home/gbhuni/.kube/config \
      python3 H1/code/run/run_m0b_load.py --measure 20 --settle 6
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from powermodel.rapl_sampler import RaplReader  # noqa: E402
from powermodel.vm_power import VmPower  # noqa: E402

NS = "h1-bench"
W1 = "k8s-worker01"
W2 = "k8s-worker02"


def kubectl(*args: str, input_str: str | None = None, timeout: float = 60.0) -> str:
    env = dict(os.environ)
    env.setdefault("KUBECONFIG", "/home/gbhuni/.kube/config")
    proc = subprocess.run(
        ["kubectl", *args],
        input=input_str,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def burner_pod_yaml(name: str, node: str, cpus: int) -> str:
    # busybox로 cpus개의 busy-loop를 띄워 각 ~1 vCPU 점유. CPU limit 없음.
    burn = (
        f"i=0; while [ $i -lt {cpus} ]; do (while :; do :; done) & "
        f"i=$((i+1)); done; wait"
    )
    return f"""apiVersion: v1
kind: Pod
metadata:
  name: {name}
  namespace: {NS}
  labels: {{app: h1-stress}}
spec:
  nodeName: {node}
  terminationGracePeriodSeconds: 0
  containers:
  - name: burn
    image: busybox
    imagePullPolicy: IfNotPresent
    command: ["sh", "-c", "{burn}"]
    resources:
      requests: {{cpu: "100m", memory: "16Mi"}}
"""


def ensure_ns() -> None:
    try:
        kubectl("get", "ns", NS)
    except RuntimeError:
        kubectl("create", "ns", NS)


def apply_pod(name: str, node: str, cpus: int) -> None:
    kubectl("apply", "-f", "-", input_str=burner_pod_yaml(name, node, cpus))


def wait_running(name: str, timeout: float = 60.0) -> None:
    kubectl(
        "wait", "-n", NS, f"pod/{name}", "--for=condition=Ready",
        f"--timeout={int(timeout)}s",
    )


def delete_pod(name: str) -> None:
    try:
        kubectl("delete", "-n", NS, "pod", name, "--grace-period=0", "--force",
                "--ignore-not-found")
    except RuntimeError as e:
        print(f"  [warn] delete {name}: {e}", file=sys.stderr)


def cleanup_all() -> None:
    try:
        kubectl("delete", "-n", NS, "pods", "-l", "app=h1-stress",
                "--grace-period=0", "--force", "--ignore-not-found")
    except RuntimeError:
        pass


def measure(reader: RaplReader, settle: float, seconds: float, label: str) -> float:
    print(f"  [{label}] settle {settle:.0f}s → measure {seconds:.0f}s ...", flush=True)
    time.sleep(settle)
    watts = reader.sample_power(seconds, interval_s=1.0)
    pkg = "package-0" if "package-0" in watts else next(iter(watts))
    print(f"      package: {watts[pkg]:6.2f} W   (core: {watts.get('core', float('nan')):.2f} W)")
    return watts[pkg]


def main() -> int:
    ap = argparse.ArgumentParser(description="M0-B: 부하 하 SPREAD vs PACK 전력 비교")
    ap.add_argument("--measure", type=float, default=20.0, help="페이즈별 측정 시간(초)")
    ap.add_argument("--settle", type=float, default=6.0, help="페이즈별 안정화 대기(초)")
    ap.add_argument("--repeat", type=int, default=1, help="전체 시퀀스 반복")
    args = ap.parse_args()

    reader = RaplReader()
    vp = VmPower()
    reader.check_readable()

    print("=" * 64)
    print("M0-B PoC — 부하 하 SPREAD vs PACK 호스트 전력 비교")
    print("=" * 64)

    results: dict[str, list[float]] = {
        "baseline_idle": [], "SPREAD": [], "PACK_suspend": [], "PACK_idle": []
    }

    ensure_ns()
    try:
        for r in range(args.repeat):
            print(f"\n########## Sequence {r + 1}/{args.repeat} ##########")
            vp.resume(W2)
            cleanup_all()
            time.sleep(3)

            # P0 baseline idle
            results["baseline_idle"].append(
                measure(reader, args.settle, args.measure, "P0 baseline_idle"))

            # P1 SPREAD: 1+1
            print("  → deploy SPREAD (w1=1cpu, w2=1cpu)")
            apply_pod("stress-w1", W1, 1)
            apply_pod("stress-w2", W2, 1)
            wait_running("stress-w1"); wait_running("stress-w2")
            results["SPREAD"].append(
                measure(reader, args.settle, args.measure, "P1 SPREAD"))
            cleanup_all(); time.sleep(3)

            # P3 PACK_idle: w1=2cpu, w2 running idle (먼저 측정: suspend 전)
            print("  → deploy PACK (w1=2cpu), w2 running idle")
            apply_pod("stress-w1", W1, 2)
            wait_running("stress-w1")
            results["PACK_idle"].append(
                measure(reader, args.settle, args.measure, "P3 PACK_idle"))

            # P2 PACK_suspend: 동일 부하에서 w2 suspend
            print(f"  → suspend {W2}")
            vp.suspend(W2)
            print(f"     state: {vp.state(W2)}")
            results["PACK_suspend"].append(
                measure(reader, args.settle, args.measure, "P2 PACK_suspend"))
            print(f"  → resume {W2}")
            vp.resume(W2)
            cleanup_all(); time.sleep(3)
    finally:
        print("\n[정리] stress pod 삭제 + worker02 resume")
        cleanup_all()
        try:
            vp.resume(W2)
        except Exception as e:  # noqa: BLE001
            print(f"  resume 실패(수동확인): {e}", file=sys.stderr)

    # ----- 요약 -----
    def avg(k: str) -> float:
        v = results[k]
        return sum(v) / len(v) if v else float("nan")

    print("\n" + "=" * 64)
    print("결과 요약 (package-0 평균 W)")
    print("=" * 64)
    for k in ["baseline_idle", "SPREAD", "PACK_idle", "PACK_suspend"]:
        print(f"  {k:14s}: {avg(k):6.2f} W   (n={len(results[k])})")

    spread, pack_s, pack_i = avg("SPREAD"), avg("PACK_suspend"), avg("PACK_idle")
    print("-" * 64)

    def line(label: str, a: float, b: float) -> None:
        d = a - b
        pct = (d / a * 100) if a else 0.0
        print(f"  {label:34s}: {d:+6.2f} W  ({pct:+5.1f}%)")

    line("H1 순효과 (SPREAD - PACK_suspend)", spread, pack_s)
    line("순수 집중 (SPREAD - PACK_idle)", spread, pack_i)
    line("순수 suspend (PACK_idle - PACK_suspend)", pack_i, pack_s)
    print("-" * 64)
    net = spread - pack_s
    if net > 2.0:
        print("판정: ✅ 부하 하에서 consolidation+suspend의 전력 절감이 뚜렷 → H1 실측 평가 유효.")
    elif net > 0.5:
        print("판정: ◻️ 절감은 있으나 작음. node-hours proxy + 시뮬레이터 전력모델로 보강 권장.")
    else:
        print("판정: ⚠️ 절감 거의 없음. 공유 물리 CPU 한계. 시뮬레이터 전력모델 중심 평가로 전환 검토.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
