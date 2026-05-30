"""합성 워크로드 생성기 (trace-grounded synthetic).

실 trace(Alibaba/Borg) 풀 다운로드가 비현실적이므로([../../PROGRESS.md] D4),
실 trace 분석 문헌의 통계 특성을 반영한 합성 Pod 스트림을 생성한다.

핵심 설계 (H1-b 검증용):
  - request 와 actual usage 를 **분리** 생성. usage = request × ratio, ratio<1(과대 프로비저닝)
    이 일반적이며 분산·버스트 부여. → 정적 MostAllocated(request만 봄)와 RL(usage 봄)의 분기점.
  - 도착: Poisson 또는 2-state 버스트(MMPP 근사).
  - 크기: small/medium/large 혼합. 수명: short job vs long service 이봉(bimodal).

단위: CPU=millicore(노드 2000m), MEM=MiB(노드 ~3900MiB). 절대값으로 둠.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field


@dataclass
class Pod:
    pid: int
    arrival: float          # s, 트레이스 시작 기준
    cpu_req: float          # millicore, 스케줄러 admission 기준
    mem_req: float          # MiB
    cpu_use: float          # millicore, 실제 평균 사용(동역학·전력 구동)
    mem_use: float          # MiB
    duration: float         # s
    cpu_peak: float         # millicore, 실제 피크(버스트) — QoS 경합 구동
    klass: str = "med"      # small/med/large (해석용)
    cpu_use_est: float = -1.0  # 스케줄러가 보는 usage 추정(노이즈). <0이면 cpu_use로 채움
    # --- 시간가변 버스트 (시나리오 4: anti-phase 상보 통합) ---
    burst_period: float = 0.0   # s. <=0이면 버스트 없음(정적: inst=cpu_use)
    burst_phase: float = 0.0    # [0,1) 위상. 같은 period·phase = 피크 동시 발생
    burst_duty: float = 0.3     # 한 주기 중 피크 비율
    cpu_base: float = 0.0       # 비피크 시 사용(millicore)
    burst_class: int = 0        # 진짜 위상 클래스 (dynamics/QoS 구동)
    obs_class: int = -1         # 스케줄러가 '관측'하는 클래스(노이즈 가능). <0이면 burst_class

    def __post_init__(self) -> None:
        if self.cpu_use_est < 0:
            self.cpu_use_est = self.cpu_use
        if self.obs_class < 0:
            self.obs_class = self.burst_class

    def inst_cpu(self, t: float) -> float:
        """절대시각 t에서의 순간 CPU 사용(millicore)."""
        if self.burst_period <= 0:
            return self.cpu_use
        pos = (t / self.burst_period + self.burst_phase) % 1.0
        return self.cpu_peak if pos < self.burst_duty else self.cpu_base

    @property
    def finish_unbound(self) -> float:
        return self.arrival + self.duration


@dataclass
class WorkloadConfig:
    horizon_s: float = 1800.0        # 트레이스 길이(가상 30분)
    arrival_rate: float = 0.05       # Poisson λ (pods/s) — Medium 기본
    bursty: bool = False             # True면 2-state MMPP
    burst_rate_mult: float = 4.0     # 버스트 구간 λ 배수
    burst_frac: float = 0.3          # 버스트 상태 체류 비율
    burst_switch_s: float = 120.0    # 상태 평균 체류시간

    # 크기 클래스: (확률, cpu_req millicore 범위, mem_req MiB 범위)
    size_classes: tuple = (
        ("small", 0.5, (100, 300), (64, 256)),
        ("med",   0.35, (300, 800), (256, 768)),
        ("large", 0.15, (800, 1600), (768, 2048)),
    )
    # 수명 이봉: (확률, 로그정규 mu, sigma) — short job vs long service
    life_modes: tuple = (
        (0.6, 2.5, 0.8),     # short: exp(2.5)=~12s 중심
        (0.4, 5.5, 0.7),     # long:  exp(5.5)=~245s 중심
    )
    # request 대비 실제 사용률 분포 (과대 프로비저닝): 평균/표준편차, 클립
    usage_ratio_mean: float = 0.45
    usage_ratio_std: float = 0.2
    usage_ratio_clip: tuple = (0.05, 1.1)
    # 피크 배수: 평균 사용 대비 순간 피크 (버스트성)
    peak_mult_mean: float = 1.8
    peak_mult_std: float = 0.6
    # 스케줄러가 보는 usage 추정의 로그정규 노이즈(σ). 0이면 오라클.
    usage_est_noise: float = 0.0


def _sample_class(rng: random.Random, classes) -> tuple:
    r = rng.random()
    acc = 0.0
    for name, p, cpu_rng, mem_rng in classes:
        acc += p
        if r <= acc:
            return name, cpu_rng, mem_rng
    return classes[-1][0], classes[-1][2], classes[-1][3]


def _sample_lifetime(rng: random.Random, modes) -> float:
    r = rng.random()
    acc = 0.0
    for p, mu, sigma in modes:
        acc += p
        if r <= acc:
            return max(1.0, rng.lognormvariate(mu, sigma))
    p, mu, sigma = modes[-1]
    return max(1.0, rng.lognormvariate(mu, sigma))


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def generate(cfg: WorkloadConfig, seed: int = 0) -> list[Pod]:
    """설정·시드로 결정적 Pod 트레이스 생성."""
    rng = random.Random(seed)
    pods: list[Pod] = []
    t = 0.0
    pid = 0
    # 버스트 상태머신
    in_burst = False
    next_switch = rng.expovariate(1.0 / cfg.burst_switch_s) if cfg.bursty else float("inf")

    while t < cfg.horizon_s:
        # 현재 도착률
        lam = cfg.arrival_rate * (cfg.burst_rate_mult if in_burst else 1.0)
        dt = rng.expovariate(lam)
        t += dt
        if cfg.bursty and t >= next_switch:
            in_burst = not in_burst
            mean = cfg.burst_switch_s * (cfg.burst_frac if in_burst else (1 - cfg.burst_frac))
            next_switch = t + rng.expovariate(1.0 / max(1.0, mean))
        if t >= cfg.horizon_s:
            break

        name, cpu_rng, mem_rng = _sample_class(rng, cfg.size_classes)
        cpu_req = rng.uniform(*cpu_rng)
        mem_req = rng.uniform(*mem_rng)
        ratio = _clip(rng.gauss(cfg.usage_ratio_mean, cfg.usage_ratio_std), *cfg.usage_ratio_clip)
        cpu_use = cpu_req * ratio
        mem_use = mem_req * _clip(rng.gauss(cfg.usage_ratio_mean + 0.2, cfg.usage_ratio_std),
                                  *cfg.usage_ratio_clip)
        peak_mult = max(1.0, rng.gauss(cfg.peak_mult_mean, cfg.peak_mult_std))
        cpu_peak = min(cpu_req * 1.5, cpu_use * peak_mult)  # 피크는 req의 1.5배까지 허용
        dur = _sample_lifetime(rng, cfg.life_modes)

        # usage 추정(노이즈). 실배포의 예측기 오차 모사.
        if cfg.usage_est_noise > 0:
            cpu_use_est = max(0.0, cpu_use * rng.lognormvariate(0.0, cfg.usage_est_noise))
        else:
            cpu_use_est = cpu_use

        pods.append(Pod(pid=pid, arrival=t, cpu_req=cpu_req, mem_req=mem_req,
                        cpu_use=cpu_use, mem_use=mem_use, duration=dur,
                        cpu_peak=cpu_peak, klass=name, cpu_use_est=cpu_use_est))
        pid += 1

    return pods


@dataclass
class AntiphaseConfig:
    """시나리오 4: 2개 위상 클래스(anti-phase)가 섞여 도착.

    같은 클래스끼리 co-locate → 피크 동시 발생(경합). 서로 다른 클래스(anti-phase)를
    섞으면 피크가 안 겹쳐 안전하게 통합 가능. usage 평균만 보는 greedy는 구분 못 함.
    """
    horizon_s: float = 1800.0
    arrival_rate: float = 0.06
    period: float = 40.0            # 공통 주기(s)
    duty: float = 0.3              # 피크 비율
    phases: tuple = (0.0, 0.5)     # 클래스별 위상(anti-phase)
    peak_range: tuple = (900.0, 1400.0)   # 피크 millicore (두 개 합>2000이면 경합)
    base_frac: float = 0.15        # base = base_frac × peak
    req_over_peak: float = 1.0     # request = peak × 이 값
    mem_range: tuple = (256.0, 768.0)
    life_modes: tuple = ((0.5, 3.5, 0.7), (0.5, 5.2, 0.6))
    usage_est_noise: float = 0.0
    class_obs_noise: float = 0.0   # 관측 위상 라벨이 틀릴 확률(0=완벽 라벨). dynamics는 불변.


def generate_antiphase(cfg: AntiphaseConfig, seed: int = 0) -> list[Pod]:
    rng = random.Random(seed)
    # 관측 라벨 노이즈는 별도 RNG → 노이즈 수준이 워크로드(도착/크기/수명/진짜위상)를
    # 바꾸지 않게 분리. 노이즈 sweep 간 동일 워크로드 보장(공정 비교).
    obs_rng = random.Random(seed ^ 0x5DEECE66D)
    pods: list[Pod] = []
    t, pid = 0.0, 0
    while t < cfg.horizon_s:
        t += rng.expovariate(cfg.arrival_rate)
        if t >= cfg.horizon_s:
            break
        cls = rng.randrange(len(cfg.phases))         # 클래스 균등
        phase = cfg.phases[cls]
        peak = rng.uniform(*cfg.peak_range)
        base = cfg.base_frac * peak
        avg = cfg.duty * peak + (1 - cfg.duty) * base
        cpu_req = peak * cfg.req_over_peak
        mem_req = rng.uniform(*cfg.mem_range)
        dur = max(cfg.period, _sample_lifetime(rng, cfg.life_modes))  # 최소 1주기
        est = avg
        if cfg.usage_est_noise > 0:
            est = max(0.0, avg * rng.lognormvariate(0.0, cfg.usage_est_noise))
        # 관측 위상 라벨: 확률적으로 틀림(진짜 cls는 dynamics 유지). 별도 RNG 사용.
        obs_cls = cls
        if cfg.class_obs_noise > 0 and obs_rng.random() < cfg.class_obs_noise:
            obs_cls = obs_rng.randrange(len(cfg.phases))  # 랜덤(틀릴 수 있음)
        pods.append(Pod(pid=pid, arrival=t, cpu_req=cpu_req, mem_req=mem_req,
                        cpu_use=avg, mem_use=mem_req * 0.5, duration=dur,
                        cpu_peak=peak, klass=f"cls{cls}", cpu_use_est=est,
                        burst_period=cfg.period, burst_phase=phase,
                        burst_duty=cfg.duty, cpu_base=base, burst_class=cls,
                        obs_class=obs_cls))
        pid += 1
    return pods


# 사전 정의 시나리오 (02 실험 매트릭스용)
SCENARIOS = {
    "low_steady":   WorkloadConfig(arrival_rate=0.02, bursty=False),
    "med_steady":   WorkloadConfig(arrival_rate=0.05, bursty=False),
    "med_bursty":   WorkloadConfig(arrival_rate=0.05, bursty=True),
    "high_bursty":  WorkloadConfig(arrival_rate=0.10, bursty=True),
}


def summarize(pods: list[Pod]) -> dict:
    if not pods:
        return {"n": 0}
    import statistics as st
    return {
        "n": len(pods),
        "cpu_req_mean": round(st.mean(p.cpu_req for p in pods), 1),
        "cpu_use_mean": round(st.mean(p.cpu_use for p in pods), 1),
        "usage_ratio_mean": round(st.mean(p.cpu_use / p.cpu_req for p in pods), 3),
        "dur_median": round(st.median(p.duration for p in pods), 1),
        "class_mix": {c: sum(1 for p in pods if p.klass == c) for c in ("small", "med", "large")},
        "arrival_span": round(pods[-1].arrival - pods[0].arrival, 1),
    }


if __name__ == "__main__":
    for name, cfg in SCENARIOS.items():
        pods = generate(cfg, seed=0)
        print(f"{name:12s}: {summarize(pods)}")
