"""Baseline 스케줄링 정책 ([../04-mdp-formulation.md] §7).

모두 동일 관측 벡터(ClusterEnv._obs)를 입력받아 action(노드 index) 반환.
관측 레이아웃(N=2): per node [alloc_cpu, util_cpu, alloc_mem, util_mem, npod, active] ×N
                   + pod [req_cpu, req_mem, use_cpu]
"""
from __future__ import annotations

import random

NUM_CLASSES = 2
N_NODE_FEATS = 6 + NUM_CLASSES   # [alloc,util,mem_alloc,mem_util,npod,active, cls0_use,cls1_use]


def _node_feats(obs: list[float], n_nodes: int) -> list[list[float]]:
    return [obs[i * N_NODE_FEATS:(i + 1) * N_NODE_FEATS] for i in range(n_nodes)]


def _pod_feats(obs: list[float], n_nodes: int) -> list[float]:
    """Pod 블록: [req_cpu, req_mem, use_est, cls0_onehot, cls1_onehot]."""
    return obs[n_nodes * N_NODE_FEATS:]


def _pod_use(obs: list[float], n_nodes: int) -> float:
    return _pod_feats(obs, n_nodes)[2]


def _pod_class(obs: list[float], n_nodes: int) -> int:
    onehot = _pod_feats(obs, n_nodes)[3:3 + NUM_CLASSES]
    return max(range(NUM_CLASSES), key=lambda k: onehot[k]) if onehot else 0


def least_allocated(obs: list[float], n_nodes: int, mask: list[bool], rng=None) -> int:
    """가장 비어있는(alloc_cpu 최소) 노드 → 분산(spreading). k8s 디폴트."""
    feats = _node_feats(obs, n_nodes)
    best, best_alloc = 0, float("inf")
    for i in range(n_nodes):
        if not mask[i]:
            continue
        alloc = feats[i][0]
        if alloc < best_alloc:
            best, best_alloc = i, alloc
    return best


def most_allocated(obs: list[float], n_nodes: int, mask: list[bool], rng=None) -> int:
    """들어갈 수 있는(mask=fit) 노드 중 alloc_cpu 최대 → 빈 패킹(consolidation).

    mask가 'fit 가능' 노드만 표시하므로, 켜진(찬) 노드가 들어가면 그걸 채우고,
    안 들어갈 때만 빈 노드를 연다(=정석 bin-packing, first-fit-into-fullest).
    request 기준만 본다(usage 무시) — 정적 빈 패킹의 한계 = RL 비교 기준.
    """
    feats = _node_feats(obs, n_nodes)
    best, best_alloc = None, -1.0
    for i in range(n_nodes):
        if not mask[i]:
            continue
        alloc = feats[i][0]
        if alloc > best_alloc:
            best, best_alloc = i, alloc
    return best if best is not None else 0


def usage_aware(obs: list[float], n_nodes: int, mask: list[bool], rng=None,
                theta_safe: float = 0.85) -> int:
    """실사용(추정) 기반 best-fit 통합. RL이 넘어야 할 진짜 휴리스틱 baseline.

    - request-fit(mask) 노드 중, 배치 후 추정 usage가 안전 임계 θ_safe 이하로 유지되는
      노드들 → 그 중 usage 최대(=가장 꽉 채우되 안전, best-fit) 선택 → 안전한 통합.
    - 안전하게 들어갈 active 노드가 없으면 → usage 최소 노드로 분산(과부하 회피).
    관측: per-node [alloc, util_cpu, ...], pod use_est = obs[-1].
    """
    feats = _node_feats(obs, n_nodes)
    pod_use = _pod_use(obs, n_nodes)  # 정규화된 추정 usage(평균)
    safe = []
    for i in range(n_nodes):
        if not mask[i]:
            continue
        if feats[i][1] + pod_use <= theta_safe:  # util_cpu + pod_use ≤ θ_safe
            safe.append(i)
    if safe:
        # 켜진 노드 우선 + usage 최대(best-fit). active=feats[i][5]>0.5
        return max(safe, key=lambda i: (feats[i][5] > 0.5, feats[i][1]))
    # 안전 통합 불가 → 가장 덜 쓰는 노드로 분산
    cand = [i for i in range(n_nodes) if mask[i]]
    return min(cand, key=lambda i: feats[i][1]) if cand else 0


def phase_aware(obs: list[float], n_nodes: int, mask: list[bool], rng=None,
                theta_safe: float = 0.85) -> int:
    """위상 인지 상보 통합(oracle 휴리스틱). 시나리오4에서 '갭이 존재함'을 증명용.

    들어온 Pod의 클래스와 **다른 클래스(anti-phase)**가 많은 노드를 선호해 피크 겹침 회피.
    동시에 통합(usage 채우기)도 추구. usage-greedy(평균만)가 못 하는 것을 명시적으로 수행.
    이상적으로는 RL이 class one-hot feature로부터 이 전략을 '학습'해야 함.
    """
    feats = _node_feats(obs, n_nodes)
    pod_use = _pod_use(obs, n_nodes)
    cls = _pod_class(obs, n_nodes)
    same_idx = 6 + cls               # 같은 클래스 use 비중 인덱스
    cand = [i for i in range(n_nodes) if mask[i]]
    # 안전(평균기준)하게 들어갈 노드 중, 같은 클래스 부하가 적고(피크 회피) 통합도 높은 노드.
    safe = [i for i in cand if feats[i][1] + pod_use <= theta_safe]
    pool = safe if safe else cand
    # 점수: 같은 클래스 부하 낮을수록↑, active·전체 util 높을수록↑(통합)
    def score(i):
        same_load = feats[i][same_idx]
        consolidate = (1.0 if feats[i][5] > 0.5 else 0.0) + feats[i][1]
        return (-same_load, consolidate)
    return max(pool, key=score)


def random_policy(obs: list[float], n_nodes: int, mask: list[bool], rng=None) -> int:
    rng = rng or random
    choices = [i for i in range(n_nodes) if mask[i]]
    return rng.choice(choices)


POLICIES = {
    "least": least_allocated,    # C-SPREAD (request 분산)
    "most": most_allocated,      # C-PACK (request 빈패킹, usage 무시)
    "usage": usage_aware,        # C-USAGE (실사용 평균 기반 안전 통합)
    "phase": phase_aware,        # C-PHASE (위상 인지 상보 통합, oracle) ← 갭 증명용
    "random": random_policy,
}


def run_policy(env, policy_fn, seed: int = 0) -> dict:
    """env에서 정책을 끝까지 실행하고 summary 반환."""
    rng = random.Random(seed)
    obs = env.reset()
    done = False
    total_reward = 0.0
    while not done:
        mask = env.action_mask()
        a = policy_fn(obs, env.cfg.n_nodes, mask, rng)
        obs, r, done, info = env.step(a)
        total_reward += r
    s = env.summary()
    s["total_reward"] = total_reward
    return s
