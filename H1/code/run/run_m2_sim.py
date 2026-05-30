#!/usr/bin/env python3
"""M2: 시뮬레이터 + baseline 검증.

목적: 전력 모델 안에서 consolidation 이득이 실제로 나타나는지 확인.
기대: node-hours(most/PACK) < node-hours(least/SPREAD), E_model도 동일 경향.
     (RL 우위는 M3에서; 여기선 시뮬레이터·모델 sanity check)

여러 시나리오 × baseline × 시드 반복 → 평균±표준편차 표.

실행: python3 H1/code/run/run_m2_sim.py --seeds 5
"""
from __future__ import annotations

import argparse
import os
import statistics as st
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sim.workload_gen import SCENARIOS, generate, summarize  # noqa: E402
from sim.cluster_env import ClusterEnv, EnvConfig  # noqa: E402
from sim.baselines import POLICIES, run_policy  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="M2 baseline 시뮬레이션 비교")
    ap.add_argument("--seeds", type=int, default=5, help="시나리오당 시드 수")
    ap.add_argument("--overcommit", type=float, default=1.0,
                    help="request admission 배수(>1이면 usage-aware 여지)")
    ap.add_argument("--usage-noise", type=float, default=0.0,
                    help="usage 추정 로그정규 노이즈 σ (0=오라클)")
    ap.add_argument("--scenarios", nargs="*", default=list(SCENARIOS.keys()))
    args = ap.parse_args()

    print("=" * 78)
    print(f"M2 시뮬레이션 — baseline 비교 (seeds={args.seeds}, overcommit={args.overcommit})")
    print("=" * 78)

    for scen in args.scenarios:
        cfg_wl = SCENARIOS[scen]
        cfg_wl.usage_est_noise = args.usage_noise
        print(f"\n### 시나리오: {scen}  ({summarize(generate(cfg_wl, 0))})")
        # 정책별 시드 반복 결과 수집
        agg: dict[str, dict[str, list[float]]] = {
            p: {"node_hours": [], "E_joule": [], "qos_viol": [], "switches": [],
                "max_active": [], "reward": []}
            for p in POLICIES
        }
        for seed in range(args.seeds):
            pods = generate(cfg_wl, seed=seed)
            for pname, pfn in POLICIES.items():
                env = ClusterEnv(pods, EnvConfig(overcommit=args.overcommit))
                s = run_policy(env, pfn, seed=seed)
                agg[pname]["node_hours"].append(s["node_hours"])
                agg[pname]["E_joule"].append(s["E_joule"])
                agg[pname]["qos_viol"].append(s["qos_viol"])
                agg[pname]["switches"].append(s["switches"])
                agg[pname]["max_active"].append(s["max_active"])
                agg[pname]["reward"].append(s["total_reward"])

        # 표 출력
        hdr = f"  {'policy':8s} {'node_hours':>12s} {'E_model(kJ)':>12s} {'qos_viol':>10s} {'switch':>7s} {'reward':>9s}"
        print(hdr)
        print("  " + "-" * (len(hdr) - 2))

        def ms(xs: list[float]) -> str:
            return f"{st.mean(xs):.3f}±{(st.pstdev(xs) if len(xs)>1 else 0):.3f}"

        for pname in ("least", "most", "usage", "random"):
            a = agg[pname]
            print(f"  {pname:8s} "
                  f"{ms(a['node_hours']):>12s} "
                  f"{st.mean(a['E_joule'])/1000:>9.2f}±{(st.pstdev(a['E_joule'])/1000 if args.seeds>1 else 0):>0.2f} "
                  f"{st.mean(a['qos_viol']):>10.3f} "
                  f"{st.mean(a['switches']):>7.1f} "
                  f"{st.mean(a['reward']):>9.1f}")

        # Pareto 해석: node-hours(낮을수록 좋음) vs QoS_viol(낮을수록 좋음)
        nh = {p: st.mean(agg[p]["node_hours"]) for p in ("least", "most", "usage")}
        qv = {p: st.mean(agg[p]["qos_viol"]) for p in ("least", "most", "usage")}
        print(f"  → Pareto(node-hours↓, QoS↓): "
              f"least({nh['least']:.2f},{qv['least']:.1f}) "
              f"most({nh['most']:.2f},{qv['most']:.1f}) "
              f"usage({nh['usage']:.2f},{qv['usage']:.1f})")
        # usage가 most의 절감을 QoS 폭증 없이 가져가는가?
        save_u = (nh['least'] - nh['usage']) / nh['least'] * 100 if nh['least'] else 0
        dominates_most = nh['usage'] <= nh['most'] * 1.05 and qv['usage'] < qv['most'] * 0.7
        print(f"     usage: node-hours 절감 {save_u:+.1f}% vs least, "
              f"QoS {qv['usage']:.1f} vs most {qv['most']:.1f} "
              f"→ {'usage가 most 지배(RL 갭 작음 가능)' if dominates_most else 'most 미지배(갭 존재 가능)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
