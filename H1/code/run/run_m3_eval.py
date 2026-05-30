#!/usr/bin/env python3
"""M3 평가: RL(DQN) vs {least, most, usage, phase-oracle} 공정 비교.

동일 eval 시드(학습과 분리)로 anti-phase 워크로드를 생성해 정책별 node-hours/QoS/E_model을
측정, node-hours–QoS Pareto로 비교. RL이 usage를 넘어 phase-oracle에 근접하는지 본다.

실행:
  python3 H1/code/run/run_m3_eval.py --nodes 4 --overcommit 2.0 --seeds 20 \
      --model H1/code/models/dqn_n4_oc2.0
"""
from __future__ import annotations

import argparse
import os
import statistics as st
import sys

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sim.cluster_env import ClusterEnv, EnvConfig  # noqa: E402
from sim.workload_gen import AntiphaseConfig, generate_antiphase  # noqa: E402
from sim.baselines import POLICIES, run_policy  # noqa: E402


def run_rl(env: ClusterEnv, model) -> dict:
    obs = env.reset()
    done = False
    total = 0.0
    while not done:
        a, _ = model.predict(np.asarray(obs, dtype=np.float32), deterministic=True)
        obs, r, done, _ = env.step(int(a))
        total += r
    s = env.summary()
    s["total_reward"] = total
    return s


def main() -> int:
    ap = argparse.ArgumentParser(description="M3 RL vs baseline 평가")
    ap.add_argument("--nodes", type=int, default=4)
    ap.add_argument("--overcommit", type=float, default=2.0)
    ap.add_argument("--arrival", type=float, default=0.06)
    ap.add_argument("--usage-noise", type=float, default=0.3)
    ap.add_argument("--class-noise", type=float, default=0.0, help="관측 위상 라벨 오류 확률")
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--seed-base", type=int, default=10_000, help="eval 시드 시작(학습과 분리)")
    ap.add_argument("--model", required=True)
    args = ap.parse_args()

    from stable_baselines3 import DQN
    model = DQN.load(args.model)

    arrival = args.arrival * args.nodes / 2.0
    wl_cfg = AntiphaseConfig(arrival_rate=arrival, usage_est_noise=args.usage_noise,
                             class_obs_noise=args.class_noise)
    env_cfg = EnvConfig(n_nodes=args.nodes, overcommit=args.overcommit)

    pols = ["least", "most", "usage", "phase", "rl"]
    agg = {p: {"node_hours": [], "qos_viol": [], "E_joule": [], "reward": []} for p in pols}

    seeds = [args.seed_base + i for i in range(args.seeds)]
    for sd in seeds:
        pods = generate_antiphase(wl_cfg, seed=sd)
        for p in pols:
            env = ClusterEnv(pods, env_cfg)
            s = run_rl(env, model) if p == "rl" else run_policy(env, POLICIES[p], seed=sd)
            for k in ("node_hours", "qos_viol", "E_joule"):
                agg[p][k].append(s[k])
            agg[p]["reward"].append(s["total_reward"])

    print("=" * 64)
    print(f"M3 평가 — RL vs baseline (N={args.nodes}, oc={args.overcommit}, seeds={args.seeds})")
    print("=" * 64)
    print(f"  {'policy':8s} {'node_hours':>13s} {'qos_viol':>14s} {'E(kJ)':>9s}")
    print("  " + "-" * 50)

    def ms(xs):
        return f"{st.mean(xs):.3f}±{(st.pstdev(xs) if len(xs) > 1 else 0):.3f}"

    for p in pols:
        a = agg[p]
        print(f"  {p:8s} {ms(a['node_hours']):>13s} {ms(a['qos_viol']):>14s} "
              f"{st.mean(a['E_joule'])/1000:>9.1f}")

    nh = {p: st.mean(agg[p]["node_hours"]) for p in pols}
    qv = {p: st.mean(agg[p]["qos_viol"]) for p in pols}
    print("  " + "-" * 50)
    print(f"  Pareto(nh↓,QoS↓): "
          f"usage({nh['usage']:.2f},{qv['usage']:.0f}) "
          f"phase({nh['phase']:.2f},{qv['phase']:.0f}) "
          f"rl({nh['rl']:.2f},{qv['rl']:.0f})")
    if qv['usage'] > 0:
        rl_vs_usage = (qv['usage'] - qv['rl']) / qv['usage'] * 100
        gap_closed = ((qv['usage'] - qv['rl']) / (qv['usage'] - qv['phase']) * 100
                      if qv['usage'] - qv['phase'] > 1e-9 else 0.0)
        nh_pen = (nh['rl'] - nh['usage']) / nh['usage'] * 100 if nh['usage'] else 0
        print(f"  RL vs usage: QoS {rl_vs_usage:+.1f}%, node-hours {nh_pen:+.1f}%")
        print(f"  RL이 usage→phase 갭의 {gap_closed:.0f}% 달성 "
              f"({'✅ RL이 학습으로 상보 colocation 획득' if gap_closed > 40 and nh_pen < 8 else '⚠️ 한정적'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
