"""클러스터 스케줄링 시뮬레이터 (이벤트 구동 Semi-MDP).

[../04-mdp-formulation.md] 의 MDP를 구현. 외부 의존성 없음(gym/numpy 불필요) →
baseline을 바로 돌릴 수 있고, RL(M3)에서 얇은 gym 래퍼로 감싼다.

핵심 동역학:
  - 결정 시점 = Pod 도착(큐 head). step(action)=배치 노드 선택.
  - 결정 간 시간은 가변 → 그 구간의 에너지/QoS를 이벤트(완료/suspend) 단위로 적분.
  - 노드: running Pod≥1 이면 active(P_idle 소비). 비면 T_idle 후 suspend(전력 0).
  - admission: request 합 ≤ cpu_cap × overcommit. (overcommit=1.0이면 표준 k8s)
  - 에너지: 전력모델 P(u)=P_idle+(P_max-P_idle)·u, u=Σcpu_use/cap.
  - QoS 위반: Σcpu_use/cap 또는 Σmem_use/cap 이 θ 초과분을 시간 적분(과패킹 부작용).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sim.workload_gen import Pod

NUM_CLASSES = 2  # 관측에 노출하는 위상 클래스 수(anti-phase). 비버스트는 class0만 사용.


@dataclass
class EnvConfig:
    n_nodes: int = 2
    cpu_cap: float = 2000.0          # millicore / node
    mem_cap: float = 3900.0          # MiB / node
    pod_cap: int = 110
    p_idle: float = 43.64            # W (host_grounded)
    p_max: float = 60.28             # W
    overcommit: float = 1.0          # request admission 배수 (>1이면 usage-aware 여지)
    t_idle_suspend: float = 30.0     # 빈 노드 suspend 전 대기(s)
    theta_cpu: float = 0.90          # CPU 경합 임계
    theta_mem: float = 0.85          # MEM 경합 임계
    mem_penalty_mult: float = 2.0    # mem 초과 가중(OOM 위험)
    qos_burst_factor: float = 0.3    # (비버스트) QoS 유효사용 = use + f·(peak-use)
    qos_dt: float = 2.0              # (버스트) 순간 사용량 적분 서브스텝(s)
    # 보상 가중치
    w_energy: float = 1.0
    w_qos: float = 50.0
    w_pend: float = 5.0
    w_switch: float = 2.0
    # 보상 정규화: 에너지를 "노드1대 idle·1초" 단위로 스케일
    @property
    def energy_norm(self) -> float:
        return self.p_idle  # J per (node·s) at idle


@dataclass
class _NodeState:
    running: list[tuple[Pod, float]] = field(default_factory=list)  # (pod, finish_time)
    suspended: bool = True            # 시작은 꺼짐
    last_busy: float = 0.0

    def alloc_cpu(self) -> float:
        return sum(p.cpu_req for p, _ in self.running)

    def alloc_mem(self) -> float:
        return sum(p.mem_req for p, _ in self.running)

    def use_cpu(self) -> float:
        return sum(p.cpu_use for p, _ in self.running)

    def use_mem(self) -> float:
        return sum(p.mem_use for p, _ in self.running)

    def peak_cpu(self) -> float:
        return sum(p.cpu_peak for p, _ in self.running)

    def inst_use_cpu(self, t: float) -> float:
        return sum(p.inst_cpu(t) for p, _ in self.running)

    def class_use(self, k: int) -> float:
        """관측 클래스(obs_class) 기준 클래스별 사용. 스케줄러가 '보는' 구성."""
        return sum(p.cpu_use for p, _ in self.running if p.obs_class == k)


class ClusterEnv:
    """이벤트 구동 스케줄링 환경. reset()/step(action) 제공."""

    def __init__(self, pods: list[Pod], cfg: EnvConfig | None = None):
        self.cfg = cfg or EnvConfig()
        self._all_pods = sorted(pods, key=lambda p: p.arrival)
        self._has_bursts = any(p.burst_period > 0 for p in self._all_pods)
        self.obs_dim = self.cfg.n_nodes * (6 + NUM_CLASSES) + (3 + NUM_CLASSES)
        self.n_actions = self.cfg.n_nodes

    # ---------- 공개 API ----------
    def reset(self) -> list[float]:
        c = self.cfg
        self.nodes = [_NodeState() for _ in range(c.n_nodes)]
        self.t = 0.0
        self.idx = 0
        self.metrics = {
            "E_joule": 0.0, "node_seconds": 0.0, "qos_viol": 0.0,
            "pending_s": 0.0, "switches": 0, "placed": 0, "max_active": 0,
        }
        if self._all_pods:
            self.t = self._all_pods[0].arrival  # 첫 도착으로 점프(그 전엔 전부 꺼짐)
        return self._obs()

    def action_mask(self) -> list[bool]:
        """현재 Pod가 각 노드에 '지금' request 기준 들어가는가(=kube Filter 미러).
        모든 노드가 불가하면(만석) 전부 True로 폴백 → step이 그 노드에서 대기 처리."""
        c = self.cfg
        if self.idx >= len(self._all_pods):
            return [True] * c.n_nodes
        pod = self._all_pods[self.idx]
        cap_cpu, cap_mem = c.cpu_cap * c.overcommit, c.mem_cap * c.overcommit
        mask = [(n.alloc_cpu() + pod.cpu_req <= cap_cpu and
                 n.alloc_mem() + pod.mem_req <= cap_mem) for n in self.nodes]
        if not any(mask):
            return [True] * c.n_nodes
        return mask

    def step(self, action: int):
        """현재 Pod를 node[action]에 배치. (obs, reward, done, info) 반환."""
        c = self.cfg
        assert 0 <= action < c.n_nodes
        if self.idx >= len(self._all_pods):
            return self._obs(), 0.0, True, {"action_mask": self.action_mask()}

        pod = self._all_pods[self.idx]
        # 결정 시점은 pod.arrival. (이전 step에서 이미 t=pod.arrival 로 전진해 둠)
        e0, q0, p0, sw0 = (self.metrics["E_joule"], self.metrics["qos_viol"],
                           self.metrics["pending_s"], self.metrics["switches"])

        node = self.nodes[action]
        # admission: request 합이 넘으면 그 노드에 자리 날 때까지 대기(pending)
        cap_cpu = c.cpu_cap * c.overcommit
        cap_mem = c.mem_cap * c.overcommit
        while (node.alloc_cpu() + pod.cpu_req > cap_cpu or
               node.alloc_mem() + pod.mem_req > cap_mem):
            nxt = self._next_completion_time(node)
            if nxt is None:
                break  # 자리 못 냄(이론상 없음) → 그냥 배치
            self._advance(nxt)            # 완료까지 전진(에너지/qos 적분)
            self.metrics["pending_s"] += (nxt - pod.arrival) if nxt > pod.arrival else 0.0

        # 노드 전원 on (suspend 해제 시 switch)
        if node.suspended:
            node.suspended = False
            self.metrics["switches"] += 1
        node.running.append((pod, self.t + pod.duration))
        node.last_busy = self.t
        self.metrics["placed"] += 1

        # 다음 도착까지 전진(완료/suspend 이벤트 적분)
        self.idx += 1
        done = self.idx >= len(self._all_pods)
        if not done:
            self._advance(self._all_pods[self.idx].arrival)
        else:
            self._advance(float("inf"))   # drain: 모든 Pod 완료까지

        # 보상(이번 step 동안 증가분)
        dE = self.metrics["E_joule"] - e0
        dQ = self.metrics["qos_viol"] - q0
        dP = self.metrics["pending_s"] - p0
        dSw = self.metrics["switches"] - sw0
        reward = -(c.w_energy * (dE / c.energy_norm)
                   + c.w_qos * dQ
                   + c.w_pend * (dP / 60.0)
                   + c.w_switch * dSw)
        return self._obs(), reward, done, {"action_mask": self.action_mask()}

    def summary(self) -> dict:
        m = dict(self.metrics)
        m["node_hours"] = m["node_seconds"] / 3600.0
        return m

    # ---------- 내부: 이벤트 적분 ----------
    def _node_events(self, until: float) -> float:
        """현재 t 이후 가장 이른 이벤트 시각(완료 or suspend) 반환(없으면 until)."""
        c = self.cfg
        ev = until
        for n in self.nodes:
            for _, fin in n.running:
                if self.t < fin < ev:
                    ev = fin
            # suspend 전이: 비어있고 active면 last_busy+T_idle
            if not n.suspended and not n.running:
                st = n.last_busy + c.t_idle_suspend
                if self.t < st < ev:
                    ev = st
        return ev

    def _advance(self, target: float) -> None:
        """t→target 까지 이벤트 단위로 전진하며 에너지/QoS/node_seconds 적분."""
        c = self.cfg
        guard = 0
        while self.t < target:
            ev = self._node_events(target)
            if ev == float("inf"):
                break
            dt = ev - self.t
            if dt > 0:
                self._integrate_interval(dt)
                self.t = ev
            else:
                self.t = ev
            # 이벤트 적용: 완료 Pod 제거 + suspend 전이
            for n in self.nodes:
                before = len(n.running)
                n.running = [(p, f) for p, f in n.running if f > self.t]
                if len(n.running) < before and n.running == []:
                    n.last_busy = self.t  # 방금 비워짐
                # suspend 전이
                if (not n.suspended and not n.running
                        and self.t >= n.last_busy + c.t_idle_suspend):
                    n.suspended = True
            guard += 1
            if guard > 10_000_000:
                break
        if target != float("inf") and self.t < target:
            self._integrate_interval(target - self.t)
            self.t = target

    def _integrate_interval(self, dt: float) -> None:
        """길이 dt 구간(완료/suspend 이벤트 사이)의 에너지/QoS 적분.

        버스트 워크로드면 순간 사용량을 qos_dt 서브스텝으로 적분(피크 타이밍 반영),
        아니면 단일 스텝(평균+peak blend, M2.5 모델).
        """
        c = self.cfg
        if dt <= 0:
            return
        step = c.qos_dt if self._has_bursts else dt
        t0 = self.t
        done = 0.0
        while done < dt - 1e-9:
            sub = min(step, dt - done)
            tm = t0 + done + sub / 2.0
            active = 0
            for n in self.nodes:
                if n.suspended:
                    continue
                active += 1
                if self._has_bursts:
                    inst = n.inst_use_cpu(tm)            # 순간 사용(시간가변)
                    eff_cpu = inst
                    u_cpu = min(1.0, inst / c.cpu_cap)
                else:
                    u_cpu = min(1.0, n.use_cpu() / c.cpu_cap)
                    eff_cpu = n.use_cpu() + c.qos_burst_factor * (n.peak_cpu() - n.use_cpu())
                self.metrics["E_joule"] += (c.p_idle + (c.p_max - c.p_idle) * u_cpu) * sub
                over_cpu = max(0.0, eff_cpu / c.cpu_cap - c.theta_cpu)
                over_mem = max(0.0, n.use_mem() / c.mem_cap - c.theta_mem)
                self.metrics["qos_viol"] += (over_cpu + c.mem_penalty_mult * over_mem) * sub
            self.metrics["node_seconds"] += active * sub
            self.metrics["max_active"] = max(self.metrics["max_active"], active)
            done += sub

    def _next_completion_time(self, node: _NodeState):
        future = [f for _, f in node.running if f > self.t]
        return min(future) if future else None

    # ---------- 내부: 관측 ----------
    def _obs(self) -> list[float]:
        c = self.cfg
        v: list[float] = []
        for n in self.nodes:
            v += [
                min(1.0, n.alloc_cpu() / c.cpu_cap),
                min(1.0, n.use_cpu() / c.cpu_cap),
                min(1.0, n.alloc_mem() / c.mem_cap),
                min(1.0, n.use_mem() / c.mem_cap),
                min(1.0, len(n.running) / c.pod_cap),
                0.0 if n.suspended else 1.0,
            ]
            # 위상 클래스별 사용 비중(상보 통합 학습용)
            for k in range(NUM_CLASSES):
                v.append(min(1.0, n.class_use(k) / c.cpu_cap))
        if self.idx < len(self._all_pods):
            p = self._all_pods[self.idx]
            v += [min(1.0, p.cpu_req / c.cpu_cap),
                  min(1.0, p.mem_req / c.mem_cap),
                  min(1.0, p.cpu_use_est / c.cpu_cap)]  # usage 추정(노이즈 가능)
            for k in range(NUM_CLASSES):                # 들어온 Pod 관측 위상 클래스(one-hot, 노이즈 가능)
                v.append(1.0 if p.obs_class == k else 0.0)
        else:
            v += [0.0, 0.0, 0.0] + [0.0] * NUM_CLASSES
        return v
