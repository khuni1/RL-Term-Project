"""libvirt(virsh) 기반 노드(VM) 전력 제어 래퍼.

비워진 워커 VM을 suspend(=vCPU 동결)하여 호스트 전력을 줄이고, 필요 시 resume 한다.
- 노드명 ↔ libvirt 도메인명: 본 환경에선 1:1 동일 (k8s-worker01 등).
- virsh는 보통 root 권한 필요. root로 실행 중이면 직접 호출, 아니면 'sudo -S' 사용.
  비root 실행 시 환경변수 SUDO_PASSWORD 로 비밀번호를 넘길 수 있다(파일 저장 금지).

주의:
  suspend는 vCPU를 동결할 뿐 메모리는 유지된다(빠른 resume 가능). 단, suspend가
  kubelet의 node-monitor-grace-period(기본 ~40s)를 넘기면 노드가 NotReady로 표시되어
  Pod eviction이 발생할 수 있다. 측정용 단기 suspend는 이 한도 아래로 유지할 것.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass


@dataclass
class VmPower:
    use_sudo: bool | None = None  # None이면 자동(현재 uid로 판단)
    virsh_bin: str = "virsh"

    def __post_init__(self) -> None:
        if self.use_sudo is None:
            self.use_sudo = os.geteuid() != 0

    def _virsh(self, *args: str, timeout: float = 30.0) -> str:
        cmd: list[str] = []
        input_data = None
        if self.use_sudo:
            cmd += ["sudo", "-S"]
            pw = os.environ.get("SUDO_PASSWORD")
            if pw:
                input_data = pw + "\n"
        cmd += [self.virsh_bin, *args]
        proc = subprocess.run(
            cmd,
            input=input_data,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"virsh {' '.join(args)} failed (rc={proc.returncode}): {proc.stderr.strip()}"
            )
        return proc.stdout.strip()

    def list_domains(self) -> dict[str, str]:
        """{도메인명: 상태} 반환 (예: {'k8s-worker01': 'running'})."""
        out = self._virsh("list", "--all")
        result: dict[str, str] = {}
        for line in out.splitlines():
            line = line.strip()
            if not line or line.startswith("Id") or line.startswith("---"):
                continue
            parts = line.split()
            if len(parts) < 3:
                continue
            # 형식: <Id> <Name> <State...>
            name = parts[1]
            state = " ".join(parts[2:])
            result[name] = state
        return result

    def state(self, node: str) -> str:
        return self._virsh("domstate", node)

    def is_running(self, node: str) -> bool:
        return self.state(node).strip() == "running"

    def is_paused(self, node: str) -> bool:
        return self.state(node).strip() == "paused"

    def suspend(self, node: str) -> None:
        """vCPU 동결(메모리 유지). 이미 paused면 no-op."""
        if not self.is_paused(node):
            self._virsh("suspend", node)

    def resume(self, node: str) -> None:
        """suspend 해제. 이미 running이면 no-op."""
        if self.is_paused(node):
            self._virsh("resume", node)

    def shutdown(self, node: str) -> None:
        """게스트 정상 종료(ACPI). resume보다 절전 크지만 재기동 느림."""
        self._virsh("shutdown", node)

    def start(self, node: str) -> None:
        self._virsh("start", node)


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="VM 전력 제어 (virsh)")
    ap.add_argument("action", choices=["list", "state", "suspend", "resume"], help="동작")
    ap.add_argument("--node", help="대상 노드(도메인)명")
    args = ap.parse_args()

    vp = VmPower()
    if args.action == "list":
        for name, st in vp.list_domains().items():
            print(f"  {name:14s} {st}")
    else:
        if not args.node:
            ap.error("--node 필요")
        getattr(vp, args.action)(args.node) if args.action in ("suspend", "resume") else None
        print(f"{args.node}: {vp.state(args.node)}")
