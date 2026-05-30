"""노드별 CPU/메모리 활용률 시계열 수집기 (metrics-server 기반).

전력 모델 E_model 산정의 입력(노드별 util 시계열)과 node-hours 측정을 위해,
`kubectl top nodes` 를 일정 간격으로 폴링해 시계열로 기록한다. VM running 여부(virsh)도
함께 기록하여 active_n(t)(노드 on/off)를 추적한다.

출력: CSV (t, node, cpu_milli, cpu_util, mem_bytes, mem_util, active)
이후 node_model.ClusterPowerModel.integrate_energy 로 에너지/Node-hours 산정.

사용:
  collector = MetricsCollector(node_vcpu={'k8s-worker01':2,'k8s-worker02':2})
  collector.collect(duration_s=300, interval_s=5, out_csv='data/run.csv')
"""
from __future__ import annotations

import csv
import os
import subprocess
import time
from dataclasses import dataclass, field


def kubectl(*args: str, timeout: float = 30.0) -> str:
    env = dict(os.environ)
    env.setdefault("KUBECONFIG", "/home/gbhuni/.kube/config")
    proc = subprocess.run(["kubectl", *args], capture_output=True, text=True,
                          timeout=timeout, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def _parse_cpu_milli(s: str) -> float:
    """'250m' → 250, '1' → 1000."""
    s = s.strip()
    if s.endswith("m"):
        return float(s[:-1])
    return float(s) * 1000.0


def _parse_mem_bytes(s: str) -> float:
    """'2078Mi' → bytes."""
    s = s.strip()
    units = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "Ti": 1024**4}
    for u, mul in units.items():
        if s.endswith(u):
            return float(s[:-2]) * mul
    return float(s)


@dataclass
class MetricsCollector:
    node_vcpu: dict[str, int]
    node_mem_bytes: dict[str, float] = field(default_factory=dict)
    use_virsh: bool = True  # active 상태 추적(suspend된 노드는 metrics 안 나옴)

    def top_nodes(self) -> dict[str, dict[str, float]]:
        """{node: {cpu_milli, cpu_util, mem_bytes, mem_util}} (top 출력 파싱)."""
        out = kubectl("top", "nodes", "--no-headers")
        rows: dict[str, dict[str, float]] = {}
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            name, cpu_m, cpu_pct, mem_b, mem_pct = parts[0], parts[1], parts[2], parts[3], parts[4]
            cpu_milli = _parse_cpu_milli(cpu_m)
            vcpu = self.node_vcpu.get(name, 1)
            rows[name] = {
                "cpu_milli": cpu_milli,
                "cpu_util": cpu_milli / (vcpu * 1000.0),  # [0,1]
                "mem_bytes": _parse_mem_bytes(mem_b),
                "mem_util": float(mem_pct.rstrip("%")) / 100.0,
            }
        return rows

    def vm_active(self) -> dict[str, bool]:
        if not self.use_virsh:
            return {n: True for n in self.node_vcpu}
        try:
            from powermodel.vm_power import VmPower
            vp = VmPower()
            states = vp.list_domains()
            return {n: states.get(n, "").strip() == "running" for n in self.node_vcpu}
        except Exception:
            return {n: True for n in self.node_vcpu}

    def collect(self, duration_s: float, interval_s: float, out_csv: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(out_csv)), exist_ok=True)
        t0 = time.monotonic()
        with open(out_csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["t", "node", "cpu_milli", "cpu_util", "mem_bytes", "mem_util", "active"])
            while time.monotonic() - t0 < duration_s:
                t = time.monotonic() - t0
                try:
                    rows = self.top_nodes()
                except RuntimeError:
                    rows = {}
                active = self.vm_active()
                for node in self.node_vcpu:
                    r = rows.get(node, {})
                    is_active = active.get(node, True)
                    w.writerow([
                        f"{t:.1f}", node,
                        f"{r.get('cpu_milli', 0.0):.1f}",
                        f"{r.get('cpu_util', 0.0):.4f}",
                        f"{r.get('mem_bytes', 0.0):.0f}",
                        f"{r.get('mem_util', 0.0):.4f}",
                        int(is_active),
                    ])
                f.flush()
                time.sleep(interval_s)
        return os.path.abspath(out_csv)

    @staticmethod
    def load_samples(csv_path: str) -> list[tuple[float, dict[str, float], dict[str, bool]]]:
        """CSV → integrate_energy 입력 형식 [(t, {node:util}, {node:active})]."""
        by_t: dict[float, tuple[dict[str, float], dict[str, bool]]] = {}
        with open(csv_path) as f:
            for row in csv.DictReader(f):
                t = float(row["t"])
                util_map, active_map = by_t.setdefault(t, ({}, {}))
                util_map[row["node"]] = float(row["cpu_util"])
                active_map[row["node"]] = bool(int(row["active"]))
        return [(t, by_t[t][0], by_t[t][1]) for t in sorted(by_t)]


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="노드 활용률 시계열 수집")
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("--out", default="data/metrics.csv")
    args = ap.parse_args()

    mc = MetricsCollector(node_vcpu={"k8s-worker01": 2, "k8s-worker02": 2})
    path = mc.collect(args.duration, args.interval, args.out)
    print(f"saved: {path}")

    # 간단 산정 데모
    from powermodel.node_model import ClusterPowerModel
    cpm = ClusterPowerModel.homogeneous(["k8s-worker01", "k8s-worker02"],
                                        p_idle=43.64, p_max=60.28)
    res = cpm.integrate_energy(MetricsCollector.load_samples(path))
    print("E_model:", {k: round(v, 2) for k, v in res.items()})
