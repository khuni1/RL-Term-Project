#!/usr/bin/env python3
"""M1: 호스트 전력-부하 캘리브레이션.

vCPU-burn 개수를 0..N 으로 sweep하며 host RAPL 전력을 측정, 선형 모델
    P_host(k) = a + b·k        (k = 활성 vCPU-burn 수, b = W/vCPU)
을 최소제곱 적합한다. 목적:
  1) 전력이 부하에 선형인지(모델 형태) 검증 → R².
  2) dynamic slope b(W/vCPU) 실측 → 전력 모델 scale grounding.
  3) per-VM idle 비용(공유 호스트) 가늠.

결과는 config/cluster.yaml 의 calibration 섹션으로 저장(수기 반영용 출력).

주의: RAPL(root)+virsh(root) → sudo. kubectl은 KUBECONFIG 지정. cpu-burner는 busybox.
부하는 두 워커에 라운드로빈 분산(특정 노드 과포화 회피). 각 워커 2 vCPU → 최대 k=4.

실행 예:
  echo PW | sudo -S env KUBECONFIG=/home/gbhuni/.kube/config \
      python3 H1/code/run/run_m1_calibrate.py --max-cpu 4 --measure 18 --settle 6
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from powermodel.rapl_sampler import RaplReader  # noqa: E402

NS = "h1-bench"
WORKERS = ["k8s-worker01", "k8s-worker02"]
CPU_PER_WORKER = 2


def kubectl(*args: str, input_str: str | None = None, timeout: float = 60.0) -> str:
    env = dict(os.environ)
    env.setdefault("KUBECONFIG", "/home/gbhuni/.kube/config")
    proc = subprocess.run(["kubectl", *args], input=input_str, capture_output=True,
                          text=True, timeout=timeout, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def burner_yaml(name: str, node: str, cpus: int) -> str:
    burn = f"i=0; while [ $i -lt {cpus} ]; do (while :; do :; done) & i=$((i+1)); done; wait"
    return f"""apiVersion: v1
kind: Pod
metadata: {{name: {name}, namespace: {NS}, labels: {{app: h1-cal}}}}
spec:
  nodeName: {node}
  terminationGracePeriodSeconds: 0
  containers:
  - name: burn
    image: busybox
    imagePullPolicy: IfNotPresent
    command: ["sh", "-c", "{burn}"]
    resources: {{requests: {{cpu: "100m", memory: "16Mi"}}}}
"""


def cleanup() -> None:
    try:
        kubectl("delete", "-n", NS, "pods", "-l", "app=h1-cal",
                "--grace-period=0", "--force", "--ignore-not-found")
    except RuntimeError:
        pass


def place_load(k: int) -> list[str]:
    """k개의 vCPU-burn을 두 워커에 라운드로빈 배치. 생성된 pod명 리스트 반환."""
    # 워커별 burn 수 계산
    per: dict[str, int] = {w: 0 for w in WORKERS}
    for i in range(k):
        per[WORKERS[i % len(WORKERS)]] += 1
    pods = []
    for w, c in per.items():
        if c == 0:
            continue
        name = f"cal-{w[-1]}-{c}"
        kubectl("apply", "-f", "-", input_str=burner_yaml(name, w, c))
        pods.append(name)
    for name in pods:
        kubectl("wait", "-n", NS, f"pod/{name}", "--for=condition=Ready", "--timeout=60s")
    return pods


def linfit(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    """단순 최소제곱 y=a+b x. (a, b, R²) 반환."""
    n = len(xs)
    sx, sy = sum(xs), sum(ys)
    sxx = sum(x * x for x in xs)
    sxy = sum(x * y for x, y in zip(xs, ys))
    denom = n * sxx - sx * sx
    b = (n * sxy - sx * sy) / denom
    a = (sy - b * sx) / n
    ybar = sy / n
    ss_tot = sum((y - ybar) ** 2 for y in ys)
    ss_res = sum((y - (a + b * x)) ** 2 for x, y in zip(xs, ys))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 1.0
    return a, b, r2


def main() -> int:
    ap = argparse.ArgumentParser(description="M1 호스트 전력-부하 캘리브레이션")
    ap.add_argument("--max-cpu", type=int, default=CPU_PER_WORKER * len(WORKERS),
                    help="최대 vCPU-burn 수 (기본 4)")
    ap.add_argument("--measure", type=float, default=18.0)
    ap.add_argument("--settle", type=float, default=6.0)
    ap.add_argument("--repeat", type=int, default=1, help="각 부하점 반복")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..",
                    "data", "calibration.json"))
    args = ap.parse_args()

    reader = RaplReader()
    reader.check_readable()
    try:
        kubectl("get", "ns", NS)
    except RuntimeError:
        kubectl("create", "ns", NS)

    print("=" * 60)
    print("M1 — 호스트 전력-부하 캘리브레이션")
    print("=" * 60)

    xs: list[float] = []
    ys: list[float] = []
    table: list[tuple[int, float]] = []

    try:
        for k in range(0, args.max_cpu + 1):
            for r in range(args.repeat):
                cleanup()
                time.sleep(2)
                if k > 0:
                    place_load(k)
                print(f"  k={k} vCPU-burn  (rep {r+1}/{args.repeat}) settle {args.settle:.0f}s ...")
                time.sleep(args.settle)
                watts = reader.sample_power(args.measure, interval_s=1.0)
                pkg = watts.get("package-0", next(iter(watts.values())))
                print(f"      package: {pkg:6.2f} W")
                xs.append(float(k))
                ys.append(pkg)
                table.append((k, pkg))
    finally:
        cleanup()

    a, b, r2 = linfit(xs, ys)
    print("\n" + "=" * 60)
    print("측정 데이터 (k, W):")
    for k, w in table:
        print(f"  k={k}: {w:6.2f} W")
    print("-" * 60)
    print(f"선형 적합: P_host(k) = {a:.2f} + {b:.2f}·k   (R²={r2:.4f})")
    print(f"  → host idle(0부하) ≈ {a:.2f} W")
    print(f"  → dynamic slope    ≈ {b:.2f} W / vCPU")
    print(f"  → per-VM idle 몫(참고): host idle / 3VM ≈ {a/3:.2f} W")

    result = {
        "measured": [{"k": k, "watt": w} for k, w in table],
        "fit": {"intercept_W": a, "slope_W_per_vcpu": b, "r2": r2},
        "notes": "호스트 RAPL package-0. slope는 전력모델 scale grounding용. "
                 "per-node P_idle/P_max는 실 서버 대표값을 cluster.yaml에서 주입.",
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(os.path.abspath(args.out), "w") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"\n저장: {os.path.abspath(args.out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
