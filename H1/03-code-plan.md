# H1 — 코드 작성 계획 (Implementation Plan)

> 설계: [02-experiment-design.md](./02-experiment-design.md) · 코드 위치: `H1/code/`

---

## 1. 디렉토리 구조 (제안)

```
H1/code/
├── README.md
├── requirements.txt              # gymnasium, stable-baselines3/torch, kubernetes, prometheus-api-client, numpy, pandas, matplotlib
├── config/
│   ├── cluster.yaml              # 노드 사양, 전력모델 계수(캘리브레이션 결과)
│   └── workload.yaml             # 도착률, Pod 크기/수명/버스트 분포
│
├── powermodel/                   # ── 전력 측정 & 모델 ──
│   ├── rapl_sampler.py           # /sys/.../intel-rapl:0/energy_uj 적분(랩어라운드 보정)
│   ├── vm_power.py               # virsh suspend/resume/shutdown 래퍼 (노드 절전)
│   └── calibrate.py              # {n_active, util}→Watt 측정→P(util,n) 피팅
│
├── sim/                          # ── Phase A: 시뮬레이터 ──
│   ├── cluster_env.py            # Gymnasium Env: state/action/reward/transition
│   ├── workload_gen.py           # Pod trace 생성(request≠actual, 버스트)
│   └── power.py                  # 시뮬용 전력모델(calibrate 계수 로드)
│
├── agent/                        # ── RL 에이전트 ──
│   ├── train.py                  # DQN(Double/Dueling+PER) 학습 → policy.pt
│   ├── policy.py                 # 네트워크 정의 + inference 래퍼
│   └── checkpoints/policy.pt
│
├── scheduler/                    # ── Phase B: 실 클러스터 커스텀 스케줄러 ──
│   ├── rl_scheduler.py           # schedulerName=rl-sched, 미스케줄 Pod watch→bind
│   ├── baselines.py              # least/most-allocated/random 동일 인터페이스
│   ├── state_builder.py          # metrics-server/Prometheus → state 벡터
│   └── binder.py                 # k8s API Binding 호출 + 절전 트리거
│
├── workload/                     # ── 워크로드/부하 ──
│   ├── pod_template.yaml         # stress-ng 기반 부하 Pod 템플릿
│   ├── replay.py                 # trace 재생기(schedulerName 라우팅)
│   └── boutique/                 # Online Boutique + locust 부하
│
├── eval/                         # ── 측정/집계/시각화 ──
│   ├── collector.py              # RAPL+metrics 1Hz 수집 → parquet
│   ├── metrics.py                # E_total, node-hours, EDP, SLA위반, p99 계산
│   ├── stats.py                  # 반복측정 통계검정(t-test/Wilcoxon)
│   └── plots.py                  # 정책별 비교 그래프
│
└── run/
    ├── run_calibration.sh
    ├── run_train.sh
    └── run_eval.sh               # 정책×조건 매트릭스 실행
```

---

## 2. 핵심 모듈 명세

### 2.1 `powermodel/rapl_sampler.py`
- `read_energy_uj()` → `/sys/class/powercap/intel-rapl:0/energy_uj` 읽기.
- 누적 카운터이므로 **랩어라운드 보정**: `max_energy_range_uj` 참조, delta<0이면 +max.
- `EnergyMeter` 컨텍스트: start/stop 사이 Joule 반환. 1Hz 샘플링 스레드 제공.
- ⚠️ 권한: 일부 배포판은 `energy_uj` 읽기에 root 필요 → 권한 확인/안내.

### 2.2 `powermodel/vm_power.py`
- `suspend(node)`, `resume(node)`, `is_active(node)` — `virsh`(sudo) 래퍼.
- 노드명↔VM명 매핑(`k8s-worker01` ↔ libvirt domain).
- **모든 정책 공통**으로 "빈 워커 T초 후 suspend" 정책 적용(02 설계 §2.1).

### 2.3 `sim/cluster_env.py` (Gymnasium)
- `reset()`: 워크로드 trace 인스턴스화, 노드 상태 초기화.
- `step(action)`: Pod 배치 → util 갱신 → 전력 누적 → QoS 위반 체크 → reward 산출 → 다음 Pod까지 advance.
- `observation_space`/`action_space`: 02 설계 §6 MDP 그대로.
- reward: `-(ΔE) - λ_qos·viol - λ_act·n_active (+완료보상)`.

### 2.4 `agent/train.py`
- **stable-baselines3 DQN**(우선) 또는 커스텀 Double/Dueling DQN + PER.
- 여러 시드 학습, 수렴 곡선 로깅(tensorboard), best policy 저장.
- 작은 action space라 빠르게 수렴 기대.

### 2.5 `scheduler/rl_scheduler.py` (실배포)
- **python `kubernetes` client**로 `schedulerName: rl-sched` & `Pending` Pod watch.
- `state_builder`로 현재 클러스터 상태 벡터화 → `policy.infer()` → 노드 선택.
- `binder`로 `V1Binding` 생성(=배치), 필요 시 대상 워커 `resume`.
- `baselines.py`는 동일 인터페이스로 least/most-allocated/random 제공 → 공정 비교.
- ⚠️ 단순화: 처음엔 **단일 스케줄러 프로세스**(호스트에서 kubeconfig로 실행)로 구현, 이후 in-cluster Deployment화.

### 2.6 `eval/`
- `collector`: RAPL Joule + `kubectl top`/Prometheus(CPU/mem/throttle) + Pod 이벤트(pending/OOM) 동시 수집.
- `metrics`: 02 설계 §3 지표 계산.
- `stats`/`plots`: 정책별 평균±std, 검정, 막대/박스플롯/EDP 산점도.

---

## 3. 구현 순서 (마일스톤)

| # | 마일스톤 | 산출물 | 검증 | 상태 |
|---|---|---|---|---|
| M0 | **전력 측정 PoC** | `rapl_sampler`, `vm_power`, `run_m0_poc`, `run_m0b_load` | suspend/consolidation의 host RAPL 영향 측정 | ✅ **완료** → 절감 ≈0, **방법론 피벗 결정** ([M0-findings.md](./M0-findings.md)) |
| M1 | **전력 모델 캘리브레이션 + 활용률 수집** | `calibrate.py`, `metrics_collector.py`, `cluster.yaml`(P_idle/P_max/slope) | dynamic slope 실측(≈9W/vCPU 확인됨), node별 util 수집 파이프라인 | ▶ **다음** |
| M2 | **시뮬레이터 + baseline** | `cluster_env`, `workload_gen`, sim상 least/most | 시뮬에서 spread vs pack의 **node-hours/E_model** 차이 재현 | |
| M3 | **RL 학습** | `train.py`, `policy.pt` | 시뮬에서 RL ≥ most-allocated (node-hours·QoS) | |
| M4 | **실 클러스터 커스텀 스케줄러** | `rl_scheduler`, `baselines`, `replay` | 3정책이 동일 trace를 실제로 스케줄, node-hours 실측 | |
| M5 | **풀 평가 + 분석** | `eval/*`, 결과 그래프/표 | 02 실험 매트릭스 실행, 통계검정, H1 판정 | |

> **M0 결과로 평가 통화 변경:** "host RAPL 실측 에너지" → "**active node-hours(실측) + 전력 모델 기반 E_model(산정)**". 단일 물리 CPU 공유 환경에서는 wall-power로 consolidation 이득을 검출할 수 없음이 M0에서 확인됨. 이후 마일스톤은 이 피벗을 전제로 한다.

---

## 4. 기술 스택 / 의존성
- **RL:** Python 3.10+, PyTorch, Gymnasium, stable-baselines3.
- **K8s 연동:** `kubernetes`(python client), (선택) Prometheus(`prometheus-api-client`), 기존 metrics-server.
- **부하:** stress-ng 컨테이너, locust/k6(Online Boutique).
- **전력:** RAPL sysfs 직접 read, libvirt `virsh`(sudo). (선택) Kepler 설치 시 Pod 단위 전력 보강.
- **분석:** numpy/pandas/scipy/matplotlib.

## 5. 리스크 & 대응
| 리스크 | 대응 |
|---|---|
| RAPL 읽기 권한(root) | sudo wrapper로 해결됨(M0). 주지표는 node-hours라 RAPL 의존도 낮음 |
| ~~VM suspend가 RAPL 무변화~~ | **M0에서 현실화됨** → 전력 모델 기반 E_model로 피벗 완료([M0-findings.md](./M0-findings.md)) |
| 실 클러스터 학습 느림 | sim-to-real 구조로 회피(학습은 sim에서만) |
| sim↔real 격차 | 캘리브레이션 + 실측 보정, 결론을 측정 범위로 한정 |
| action space 확장성 | 노드별 점수 회귀형으로 일반화(향후) |

## 6. 비범위 (Out of Scope, H1 한정)
- 이기종 perf/Watt(가설 3), 탄소 인지(가설 5), 워크로드 예측 결합(가설 6)은 H1에서 제외 — 후속 H로 분리.
- 라이브 마이그레이션(실행 중 Pod 재배치)은 1차 제외(배치 시점 결정만). 필요 시 descheduler 연동을 확장으로.
