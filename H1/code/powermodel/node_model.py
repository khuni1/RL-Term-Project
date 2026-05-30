"""멀티서버 전력 모델 (model-based energy).

M0 결과([../../M0-findings.md]): 단일 물리 CPU 위 VM의 wall-power로는 consolidation
이득을 측정할 수 없다. 따라서 에너지는 **노드별 전력 모델로 산정**한다. 이는 선행 RL
스케줄링 연구의 표준 방식이다.

표준 선형 모델 (per node):
    P_node(u) = P_idle + (P_max - P_idle) * u        # u = CPU 활용률 [0,1]
    노드가 꺼져 있으면(active=False) P_node = 0

클러스터 에너지:
    E = Σ_nodes ∫ P_node(u_n(t)) * active_n(t) dt

매개변수 P_idle / P_max:
    실 물리 서버를 대표하는 값. 본 테스트베드는 공유 CPU라 노드별 물리 전력을 직접
    측정할 수 없으므로, (a) 문헌/사양 대표값 또는 (b) 호스트 캘리브레이션으로 grounding한
    값을 config(cluster.yaml)에서 주입한다. 모델 형태(선형)와 dynamic scale는
    run_m1_calibrate.py 의 호스트 실측으로 검증/보정한다.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class NodePowerModel:
    """단일 노드의 선형 전력 모델."""

    name: str
    p_idle: float  # W, 켜져 있고 util=0 일 때
    p_max: float   # W, util=1 일 때

    def power(self, util: float, active: bool = True) -> float:
        """util∈[0,1]에서의 순간 전력(W). active=False면 0(노드 꺼짐)."""
        if not active:
            return 0.0
        u = max(0.0, min(1.0, util))
        return self.p_idle + (self.p_max - self.p_idle) * u


@dataclass
class ClusterPowerModel:
    """노드별 모델 묶음 + 시계열 에너지 적분."""

    nodes: dict[str, NodePowerModel]

    @classmethod
    def homogeneous(cls, names: list[str], p_idle: float, p_max: float) -> "ClusterPowerModel":
        return cls(nodes={n: NodePowerModel(n, p_idle, p_max) for n in names})

    def instant_power(self, util: dict[str, float], active: dict[str, bool] | None = None) -> float:
        """현재 시점 클러스터 총 전력(W)."""
        active = active or {}
        total = 0.0
        for n, m in self.nodes.items():
            total += m.power(util.get(n, 0.0), active.get(n, True))
        return total

    def integrate_energy(
        self,
        samples: list[tuple[float, dict[str, float], dict[str, bool]]],
    ) -> dict[str, float]:
        """시계열로부터 에너지(J)와 node-hours 산정.

        samples: [(t_seconds, {node: util}, {node: active}), ...] 시간 오름차순.
        사다리꼴 적분. 반환: {'E_joule', 'node_seconds', 'avg_power_W', 'duration_s', per-node J}.
        """
        if len(samples) < 2:
            return {"E_joule": 0.0, "node_seconds": 0.0, "avg_power_W": 0.0, "duration_s": 0.0}

        e_total = 0.0
        node_seconds = 0.0
        per_node: dict[str, float] = {n: 0.0 for n in self.nodes}

        for (t0, u0, a0), (t1, u1, a1) in zip(samples, samples[1:]):
            dt = t1 - t0
            if dt <= 0:
                continue
            # 구간 전력은 양 끝 평균(사다리꼴)
            for n, m in self.nodes.items():
                p0 = m.power(u0.get(n, 0.0), a0.get(n, True))
                p1 = m.power(u1.get(n, 0.0), a1.get(n, True))
                e = (p0 + p1) / 2.0 * dt
                per_node[n] += e
                e_total += e
            # node-seconds: active 노드 수 적분
            n0 = sum(1 for n in self.nodes if a0.get(n, True))
            n1 = sum(1 for n in self.nodes if a1.get(n, True))
            node_seconds += (n0 + n1) / 2.0 * dt

        duration = samples[-1][0] - samples[0][0]
        out = {
            "E_joule": e_total,
            "node_seconds": node_seconds,
            "node_hours": node_seconds / 3600.0,
            "avg_power_W": e_total / duration if duration > 0 else 0.0,
            "duration_s": duration,
        }
        for n, e in per_node.items():
            out[f"E_joule[{n}]"] = e
        return out


# 대표 서버 프리셋(문헌/사양 기반 가정값). cluster.yaml에서 오버라이드.
PRESETS = {
    # 1U 범용 x86 서버 대략값 (idle≈peak의 ~50%)
    "generic_server": {"p_idle": 100.0, "p_max": 250.0},
    # 저전력/엣지 노드
    "low_power_node": {"p_idle": 30.0, "p_max": 90.0},
}
