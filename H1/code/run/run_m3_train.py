#!/usr/bin/env python3
"""M3: DQN 학습 (N≥4 anti-phase 상보 통합).

목표: RL이 class feature로부터 상보(anti-phase) colocation을 학습하여, usage-greedy가
못 보는 QoS 절감을 얻고 phase-oracle에 근접하는가.

실행:
  python3 H1/code/run/run_m3_train.py --nodes 4 --overcommit 2.0 --steps 300000
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sim.cluster_env import EnvConfig  # noqa: E402
from sim.workload_gen import AntiphaseConfig  # noqa: E402
from sim.gym_env import SchedGymEnv  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="M3 DQN 학습")
    ap.add_argument("--nodes", type=int, default=4)
    ap.add_argument("--overcommit", type=float, default=2.0)
    ap.add_argument("--arrival", type=float, default=0.06, help="기준 도착률(노드수에 비례 스케일)")
    ap.add_argument("--usage-noise", type=float, default=0.3)
    ap.add_argument("--class-noise", type=float, default=0.0, help="관측 위상 라벨 오류 확률")
    ap.add_argument("--steps", type=int, default=300_000)
    ap.add_argument("--reward-scale", type=float, default=0.01)
    ap.add_argument("--w-qos", type=float, default=50.0, help="QoS 위반 보상 가중치")
    ap.add_argument("--w-energy", type=float, default=1.0, help="에너지 보상 가중치")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    from stable_baselines3 import DQN
    from stable_baselines3.common.monitor import Monitor

    arrival = args.arrival * args.nodes / 2.0
    env_cfg = EnvConfig(n_nodes=args.nodes, overcommit=args.overcommit,
                        w_qos=args.w_qos, w_energy=args.w_energy)
    wl_cfg = AntiphaseConfig(arrival_rate=arrival, usage_est_noise=args.usage_noise,
                             class_obs_noise=args.class_noise)

    env = Monitor(SchedGymEnv(env_cfg, wl_cfg, reward_scale=args.reward_scale,
                              seed_base=args.seed))

    model_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "models"))
    os.makedirs(model_dir, exist_ok=True)
    out = args.out or os.path.join(model_dir, f"dqn_n{args.nodes}_oc{args.overcommit}")

    model = DQN(
        "MlpPolicy", env,
        learning_rate=5e-4,
        buffer_size=200_000,
        learning_starts=5_000,
        batch_size=128,
        gamma=0.99,
        train_freq=4,
        gradient_steps=1,
        target_update_interval=2_000,
        exploration_fraction=0.3,
        exploration_initial_eps=1.0,
        exploration_final_eps=0.05,
        policy_kwargs=dict(net_arch=[128, 128]),
        verbose=1,
        seed=args.seed,
        device="auto",
        tensorboard_log=os.path.join(model_dir, "tb"),
    )
    print(f"[train] nodes={args.nodes} oc={args.overcommit} arrival={arrival:.3f} "
          f"steps={args.steps} device={model.device}")
    model.learn(total_timesteps=args.steps, progress_bar=False)
    model.save(out)
    with open(out + ".json", "w") as f:
        json.dump({"nodes": args.nodes, "overcommit": args.overcommit, "arrival": arrival,
                   "usage_noise": args.usage_noise, "steps": args.steps,
                   "reward_scale": args.reward_scale}, f, indent=2)
    print(f"[train] saved → {out}.zip")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
