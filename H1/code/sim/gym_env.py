"""ClusterEnv를 Gymnasium 인터페이스로 래핑 (RL 학습용).

- 관측: Box([0,1]^obs_dim) float32.
- 행동: Discrete(n_nodes). (env.step이 만석 노드 선택 시 대기 처리 → 무효행동 없음)
- 보상: ClusterEnv의 step 보상 × reward_scale (DQN 안정화용 스케일).
- reset마다 새 시드로 워크로드를 재생성 → 단일 trace 과적합 방지(일반화).
"""
from __future__ import annotations

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from sim.cluster_env import ClusterEnv, EnvConfig
from sim.workload_gen import AntiphaseConfig, generate_antiphase


class SchedGymEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, env_cfg: EnvConfig, wl_cfg: AntiphaseConfig,
                 reward_scale: float = 0.01, seed_base: int = 0,
                 fixed_seeds: list[int] | None = None):
        super().__init__()
        self.env_cfg = env_cfg
        self.wl_cfg = wl_cfg
        self.reward_scale = reward_scale
        self._rng = np.random.default_rng(seed_base)
        self.fixed_seeds = fixed_seeds          # 평가용 결정적 시드 순환
        self._fi = 0

        probe = ClusterEnv(generate_antiphase(wl_cfg, 0), env_cfg)
        self.observation_space = spaces.Box(0.0, 1.0, shape=(probe.obs_dim,), dtype=np.float32)
        self.action_space = spaces.Discrete(env_cfg.n_nodes)
        self.env: ClusterEnv | None = None
        self.last_summary: dict | None = None

    def _next_seed(self) -> int:
        if self.fixed_seeds:
            s = self.fixed_seeds[self._fi % len(self.fixed_seeds)]
            self._fi += 1
            return s
        return int(self._rng.integers(0, 2**31 - 1))

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        pods = generate_antiphase(self.wl_cfg, seed=self._next_seed())
        self.env = ClusterEnv(pods, self.env_cfg)
        obs = self.env.reset()
        return np.asarray(obs, dtype=np.float32), {}

    def step(self, action):
        obs, r, done, info = self.env.step(int(action))
        if done:
            self.last_summary = self.env.summary()
            info = {**info, "summary": self.last_summary}
        return (np.asarray(obs, dtype=np.float32), float(r) * self.reward_scale,
                bool(done), False, info)

    def action_masks(self) -> np.ndarray:
        return np.asarray(self.env.action_mask(), dtype=bool)
