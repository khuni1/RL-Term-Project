#!/usr/bin/env python3
"""M2.5+ : 시나리오4(anti-phase 상보 통합)에서 갭 검증.

질문: usage-greedy(평균만 봄)가 같은 위상 Pod를 몰아 경합을 일으키는가? 그리고
     위상 인지 정책(phase, oracle)이 anti-phase를 섞어 같은 node-hours에서 QoS를
     줄이는가? → 그렇다면 RL이 class feature로부터 학습할 '진짜 갭'이 존재.

실행: python3 H1/code/run/run_m25_antiphase.py --seeds 8 --overcommit 2.0 --usage-noise 0.3
"""
from __future__ import annotations

import argparse
import os
import statistics as st
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sim.workload_gen import AntiphaseConfig, generate_antiphase  # noqa: E402
from sim.cluster_env import ClusterEnv, EnvConfig  # noqa: E402
from sim.baselines import POLICIES, run_policy  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="시나리오4 anti-phase 갭 검증")
    ap.add_argument("--seeds", type=int, default=8)
    ap.add_argument("--overcommit", type=float, default=2.0)
    ap.add_argument("--usage-noise", type=float, default=0.3)
    ap.add_argument("--arrival", type=float, default=0.06)
    ap.add_argument("--nodes", type=int, default=2, help="시뮬 노드 수(자유도)")
    args = ap.parse_args()

    # 노드 수에 비례해 도착률 스케일(노드를 채울 만큼 부하 공급)
    arrival = args.arrival * args.nodes / 2.0
    cfg_wl = AntiphaseConfig(arrival_rate=arrival, usage_est_noise=args.usage_noise)
    env_cfg_kwargs = {"overcommit": args.overcommit, "n_nodes": args.nodes}
    print("=" * 72)
    print(f"M2.5+ anti-phase 상보 통합 (seeds={args.seeds}, overcommit={args.overcommit}, "
          f"noise={args.usage_noise})")
    print(f"  period={cfg_wl.period}s duty={cfg_wl.duty} phases={cfg_wl.phases} "
          f"peak={cfg_wl.peak_range}mcore")
    print("=" * 72)

    pols = ["least", "most", "usage", "phase", "random"]
    agg = {p: {"node_hours": [], "E_joule": [], "qos_viol": [], "reward": []} for p in pols}

    for seed in range(args.seeds):
        pods = generate_antiphase(cfg_wl, seed=seed)
        for p in pols:
            env = ClusterEnv(pods, EnvConfig(**env_cfg_kwargs))
            s = run_policy(env, POLICIES[p], seed=seed)
            for k in ("node_hours", "E_joule", "qos_viol"):
                agg[p][k].append(s[k])
            agg[p]["reward"].append(s["total_reward"])

    print(f"\n  {'policy':8s} {'node_hours':>12s} {'qos_viol':>12s} {'E(kJ)':>9s} {'reward':>10s}")
    print("  " + "-" * 56)

    def ms(xs):
        return f"{st.mean(xs):.3f}±{(st.pstdev(xs) if len(xs) > 1 else 0):.3f}"

    for p in pols:
        a = agg[p]
        print(f"  {p:8s} {ms(a['node_hours']):>12s} {ms(a['qos_viol']):>12s} "
              f"{st.mean(a['E_joule'])/1000:>9.1f} {st.mean(a['reward']):>10.1f}")

    nh = {p: st.mean(agg[p]["node_hours"]) for p in pols}
    qv = {p: st.mean(agg[p]["qos_viol"]) for p in pols}
    print("  " + "-" * 56)
    print(f"  Pareto(nh↓,QoS↓): usage({nh['usage']:.2f},{qv['usage']:.1f})  "
          f"phase({nh['phase']:.2f},{qv['phase']:.1f})")
    # 갭: phase가 usage 대비 비슷한 node-hours에서 QoS를 의미있게 줄이는가?
    if qv['usage'] > 0:
        qos_red = (qv['usage'] - qv['phase']) / qv['usage'] * 100
        nh_diff = (nh['phase'] - nh['usage']) / nh['usage'] * 100 if nh['usage'] else 0
        print(f"  phase vs usage: QoS {qos_red:+.1f}%, node-hours {nh_diff:+.1f}%")
        if qos_red > 15 and nh_diff < 10:
            print("  → ✅ 갭 존재: 위상 인지가 같은 통합도에서 QoS를 줄임. RL이 학습할 표적 확보.")
        else:
            print("  → ⚠️ 갭 작음: 위상 인지 이득이 미미. (파라미터 조정 또는 RL 정당성 재검토)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
