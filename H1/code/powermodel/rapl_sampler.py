"""RAPL energy sampler (Intel/AMD powercap sysfs).

호스트 CPU 패키지의 누적 에너지 카운터(`energy_uj`)를 읽어 전력(Watt)을 산출한다.
- 카운터는 µJ 단위 누적값이며 `max_energy_range_uj`에서 wrap-around 한다.
- 본 환경: AMD Ryzen 5 5600이 powercap을 `intel-rapl:0`(package-0)로 노출, 하위에 `intel-rapl:0:0`(core).
- 주의: `energy_uj`는 보통 root만 읽기 가능(-r-------- root). 일반 사용자로 PermissionError 발생 시 sudo로 실행할 것.

사용 예:
    from powermodel.rapl_sampler import RaplReader
    r = RaplReader()
    watts = r.sample_power(duration_s=10.0, interval_s=1.0)  # {'package-0': 45.2, 'core': 30.1}
"""
from __future__ import annotations

import glob
import os
import time
from dataclasses import dataclass, field


POWERCAP_ROOT = "/sys/class/powercap"


@dataclass
class RaplDomain:
    """단일 RAPL 도메인(package / core / uncore 등)."""

    path: str
    name: str
    max_range_uj: int

    @property
    def energy_path(self) -> str:
        return os.path.join(self.path, "energy_uj")

    def read_uj(self) -> int:
        with open(self.energy_path, "r") as f:
            return int(f.read().strip())


@dataclass
class RaplReader:
    """powercap 하위의 모든 intel-rapl 도메인을 발견하고 전력을 측정한다."""

    root: str = POWERCAP_ROOT
    domains: list[RaplDomain] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.domains:
            self.domains = self._discover()
        if not self.domains:
            raise RuntimeError(
                f"No intel-rapl domains found under {self.root}. "
                "RAPL/powercap이 없거나 커널 모듈이 비활성일 수 있음."
            )

    def _discover(self) -> list[RaplDomain]:
        found: list[RaplDomain] = []
        # intel-rapl:0, intel-rapl:0:0, ... 모두 매칭
        for path in sorted(glob.glob(os.path.join(self.root, "intel-rapl:*"))):
            name_file = os.path.join(path, "name")
            max_file = os.path.join(path, "max_energy_range_uj")
            energy_file = os.path.join(path, "energy_uj")
            if not (os.path.exists(name_file) and os.path.exists(energy_file)):
                continue
            try:
                with open(name_file) as f:
                    name = f.read().strip()
                with open(max_file) as f:
                    max_range = int(f.read().strip())
            except OSError:
                continue
            found.append(RaplDomain(path=path, name=name, max_range_uj=max_range))
        return found

    def check_readable(self) -> None:
        """energy_uj 읽기 권한을 사전 점검. 실패 시 친절한 에러."""
        for d in self.domains:
            try:
                d.read_uj()
            except PermissionError as e:
                raise PermissionError(
                    f"'{d.energy_path}' 읽기 권한 거부. RAPL energy_uj는 보통 root 전용입니다.\n"
                    f"  → 'sudo python3 ...' 로 실행하거나, 임시로 "
                    f"'sudo chmod a+r {d.energy_path}' (재부팅 시 초기화) 하세요."
                ) from e

    def read_all_uj(self) -> dict[str, int]:
        return {d.name: d.read_uj() for d in self.domains}

    @staticmethod
    def _delta(prev: int, curr: int, max_range: int) -> int:
        """wrap-around 보정 에너지 delta(µJ)."""
        d = curr - prev
        if d < 0:
            d += max_range + 1
        return d

    def sample_power(
        self, duration_s: float, interval_s: float = 1.0, verbose: bool = False
    ) -> dict[str, float]:
        """duration_s 동안 평균 전력(Watt)을 도메인별로 반환.

        각 interval의 (Δenergy / Δt)를 누적해 평균.
        """
        self.check_readable()
        by_domain: dict[str, list[float]] = {d.name: [] for d in self.domains}

        prev = self.read_all_uj()
        prev_t = time.monotonic()
        elapsed = 0.0
        while elapsed < duration_s:
            time.sleep(interval_s)
            curr = self.read_all_uj()
            curr_t = time.monotonic()
            dt = curr_t - prev_t
            for d in self.domains:
                duj = self._delta(prev[d.name], curr[d.name], d.max_range_uj)
                watts = (duj / 1e6) / dt  # J / s = W
                by_domain[d.name].append(watts)
                if verbose:
                    print(f"  [{d.name}] {watts:6.2f} W")
            prev, prev_t = curr, curr_t
            elapsed += dt

        return {name: (sum(v) / len(v) if v else 0.0) for name, v in by_domain.items()}

    def measure_energy(self, duration_s: float) -> dict[str, float]:
        """duration_s 동안 누적 에너지(Joule)를 도메인별로 반환."""
        self.check_readable()
        start = self.read_all_uj()
        t0 = time.monotonic()
        time.sleep(duration_s)
        end = self.read_all_uj()
        dt = time.monotonic() - t0
        out = {}
        for d in self.domains:
            duj = self._delta(start[d.name], end[d.name], d.max_range_uj)
            out[d.name] = duj / 1e6  # Joule
        out["_seconds"] = dt
        return out


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="RAPL 전력 측정 (sudo 필요할 수 있음)")
    ap.add_argument("--duration", type=float, default=10.0, help="측정 시간(초)")
    ap.add_argument("--interval", type=float, default=1.0, help="샘플 간격(초)")
    args = ap.parse_args()

    reader = RaplReader()
    print("Discovered RAPL domains:")
    for dom in reader.domains:
        print(f"  - {dom.name:10s} (max_range={dom.max_range_uj} uj, path={dom.path})")
    print(f"\nSampling {args.duration}s @ {args.interval}s ...")
    result = reader.sample_power(args.duration, args.interval, verbose=True)
    print("\nAverage power (W):")
    for name, w in result.items():
        print(f"  {name:10s}: {w:6.2f} W")
