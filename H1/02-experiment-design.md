# H1 — 실험 설계 (Experiment Design)

> 가설: [01-hypothesis.md](./01-hypothesis.md) · 환경: [../.claude/04-current-environment.md](../.claude/04-current-environment.md)

---

## 1. 방법론 개요

**2단계 전략 (Sim-to-Real):**

1. **Phase A — 시뮬레이터에서 RL 학습:** 실제 클러스터는 Pod 기동에 수십 초가 걸려 RL 학습(수만 step)에 부적합. 실제 노드 사양·전력모델을 모사한 **경량 Gym 시뮬레이터**에서 정책을 학습.
2. **Phase B — 실제 클러스터에서 평가:** 학습된 정책을 **커스텀 스케줄러**로 배포, 3-node KVM에서 baseline들과 동일 워크로드로 A/B/C 비교. **node-hours·활용률·QoS를 실측**하고, **에너지는 전력 모델로 산정**(§3 피벗 참조).

이 구조는 선행 연구의 KubeRLBridge 패턴과 동일(시뮬 학습 → 브리지로 실배포).

```
[Phase A] Gym Sim(전력모델) → DQN 학습 → policy.pt
                                   │
[Phase B] policy.pt → RL 커스텀 스케줄러 → 실제 3-node 클러스터
            ↑ 동일 워크로드 ↑     ↓ node-hours·util·QoS 실측 → 전력모델로 E_model 산정
      {LeastAllocated, MostAllocated, RL} 비교
```

> 📌 본 테스트베드는 **스케줄링 행동의 기능 검증 + node-hours 측정용**이다. 에너지 절감의 정량값은 **멀티서버 전력 모델로 산정**한다(단일 호스트 wall-power로는 검출 불가, [M0-findings.md](./M0-findings.md)).

---

## 2. 독립 변수 (Independent Variables)

### 2.1 주 독립 변수: 스케줄링 정책 (3 수준)
| 라벨 | 정책 | 설명 | 역할 |
|---|---|---|---|
| **C-SPREAD** | `NodeResourcesFit: LeastAllocated` | 쿠버 디폴트(분산) | baseline (하한) |
| **C-PACK** | `NodeResourcesFit: MostAllocated` | 정적 빈 패킹 | **핵심 비교 대상** |
| **C-RL** | RL 에이전트(DQN) | 학습된 통합 정책 | 제안 기법 |

> 공정 비교를 위해 **노드 절전(VM suspend)** 메커니즘은 세 정책 모두에 동일하게 적용한다: "워커가 비면(running pod=0이 T초 지속) 해당 VM을 suspend, 새 Pod가 필요하면 resume". 그래야 C-PACK도 절전 이득을 받고, RL 고유 이득만 분리된다.

### 2.2 부 독립 변수 (실험 조건/요인)
- **overcommit 계수 (핵심):** request 합 허용 배수 {1.0, 1.5, 2.0}. **M2에서 이것이 consolidation을 좌우함을 확인** ([M2-findings.md](./M2-findings.md)): 1.0=packing 무의미(음성 대조), 2.0=절감-QoS trade-off 선명. RL의 표적은 이 trade-off의 Pareto 개선.
- **워크로드 강도:** Low / Medium / High (도착률 λ).
- **워크로드 변동성:** 정적(steady) vs 버스트(bursty) — H1-b(시간 동특성)를 가르는 핵심 요인.
- **(확장, 선택) 노드 이기종성:** homogeneous(기본) vs 인위적 heterogeneous(vCPU/quota 차등).

### 2.3 통제 변수 (고정)
클러스터 구성(3노드 2vCPU/4GiB), K8s 버전(v1.29.15), CNI(Cilium), 워크로드 시드(동일 trace 재생), 측정 시간(episode 길이), 백그라운드 부하(기존 데모 Pod는 정지 또는 고정).

---

## 3. 종속 변수 (Dependent Variables / 평가 지표)

> ⚠️ **방법론 피벗 (M0 결과 반영, [M0-findings.md](./M0-findings.md)):** 단일 물리 CPU 위 3-VM 환경에서는 consolidation의 호스트 wall-power 절감이 ≈0이라 **RAPL 실측을 에너지 주지표로 쓸 수 없다**(작업량 보존 + 공유 고정비용). 따라서 **주지표를 `active node-hours`(실측 가능 proxy)** 로 두고, **에너지는 멀티서버 전력 모델로 산정(model-based)** 한다. 선행 RL 스케줄링 연구의 표준 방식과 동일.

### 3.1 에너지 / 자원 효율 (주 지표)
| 지표 | 정의 | 측정/산정 |
|---|---|---|
| **Active node-hours** (주) | Σ(active 노드 × 시간) | VM running 상태 적분 — **실측**. 실 멀티서버에서 에너지로 직결되는 proxy |
| **E_model** (보조) | 전력 모델 기반 총 에너지 (Joule) | `E = Σ_n ∫ P_node(u_n(t))·active_n(t) dt`, `P_node(u)=P_idle+(P_max−P_idle)·u`. 노드별 CPU 활용률(metrics-server) 실측을 입력으로 산정 |
| **EDP** (보조) | Energy-Delay Product | E_model × makespan |
| (참고) host RAPL | 호스트 패키지 전력 | 실측하되 **노드 분해 불가**·절감 미검출 → 보조 참고만 |

> **전력 모델 캘리브레이션:** dynamic slope는 본 호스트 실측값(**≈9 W/vCPU**, M0-B)으로, `P_idle/P_max`는 대표 서버 사양 가정값(또는 문헌값)으로 설정. 노드를 끄면 해당 항이 0 → 모델 안에서 consolidation 이득 발생.

### 3.2 QoS / 성능 (제약 지표 — 절감이 공짜인지 검증)
| 지표 | 정의 |
|---|---|
| **Pending time** | Pod가 스케줄될 때까지 대기(p50/p95) |
| **Latency p99** | (Online Boutique 사용 시) 요청 응답 지연 |
| **CPU throttling** | `container_cpu_cfs_throttled_seconds` 증가량 |
| **OOMKilled / eviction 수** | 과도 통합의 부작용 |
| **SLA 위반율** | 위 임계치 초과 비율 |

### 3.3 행동 특성 (해석용)
- 평균 active 노드 수, 통합도(packing ratio), 마이그레이션/재스케줄 횟수, throughput(완료 Pod/분), makespan.

### 3.4 종합 비교 기준
> **1순위:** 동일 SLA 위반율 제약 하에서 **active node-hours 최소** (또는 동일 node-hours에서 SLA 위반 최소). 
> **2순위:** 전력 모델 기반 **E_model / EDP** 로 에너지-성능 trade-off 종합.

---

## 4. 사용 데이터 / 워크로드

> **워크로드 모델 결정 (2026-05-30): (a) 합성 분포 채택.** 실 trace 풀 다운로드는 비현실적임을 확인 — Alibaba cluster-trace-v2018 압축 98GB(`container_usage` 28GB, `batch_instance` 20GB), Google Borg 2011 41GB / 2019 클러스터당 ~1TB. Zenodo 소형 subset(DataCenter-Traces-Datasets)은 **집계 활용률 시계열만** 담고 per-task 도착시각·request가 없어 Pod 스케줄링 sim 입력으로 부적합. → **실 trace 통계(도착 패턴·크기·수명·request↔usage 비)를 반영한 합성 생성기**로 진행. 향후 실 trace 슬라이스 스트리밍 샘플링은 (b) 확장으로 분리([PROGRESS.md](./PROGRESS.md) 참조).

### 4.1 합성 워크로드 (주력, 채택) — trace-grounded synthetic
- **Pod 스트림 trace:** 도착시각, CPU/Mem **request**, 그리고 **실제 사용 프로파일**(시간에 따른 util 곡선)을 분리 생성.
  - request ≠ actual 을 의도적으로 부여 → H1-b(i) "실측 기준 통합" 검증의 핵심.
  - 부하 생성(실 클러스터 평가 시): busybox/`stress-ng` 컨테이너로 지정 util 재현.
- **분포(문헌 기반 grounding):** 도착=Poisson/버스트(MMPP), Pod 크기(small/medium/large 혼합), 수명(short job vs long service, 로그정규 근사), request/usage 비(과대 프로비저닝 모사). 파라미터는 Alibaba/Borg 분석 문헌의 대표값으로 초기화.
- **(b) 확장(후속):** 실 trace 슬라이스를 스트리밍으로 첫 K행만 읽어 경험분포를 추정→샘플링. 풀 다운로드 불요.

### 4.2 현실 워크로드 (보조, 외적 타당성)
- 기존 `microservice-demo`(**Online Boutique**)에 **load generator(locust/k6)** 로 트래픽 인가 → latency p99 측정으로 QoS 지표 확보.

### 4.3 전력 모델 데이터 (시뮬레이터 캘리브레이션용)
- 실제 클러스터에서 **{노드 수, 총 CPU util} → host RAPL 전력** 을 사전 측정(캘리브레이션 그리드)하여, 시뮬레이터 전력모델 `P(util, n_active)` 의 계수(idle baseline, dynamic slope)를 fitting.

---

## 5. 실험 절차 (Protocol)

1. **캘리브레이션:** worker 0/1/2개 active × util 0~100%를 sweep하며 RAPL 측정 → 전력모델 fitting.
2. **Phase A 학습:** 시뮬레이터에서 DQN 학습(여러 시드), 수렴 곡선 기록 → `policy.pt`.
3. **Phase B 평가 (각 정책 × 각 조건):**
   - 클러스터 초기화(워커 모두 resume, 데모 Pod 정지).
   - 동일 워크로드 trace 재생(`schedulerName`으로 정책 라우팅).
   - 에피소드 동안 RAPL·metrics 1Hz 수집.
   - 종료 후 지표 집계.
   - **각 셀 ≥ 5 반복**(다른 시드/trace 인스턴스) → 평균±표준편차.
4. **통계 검정:** 정책 간 E_total·SLA 차이를 반복 측정으로 **유의성 검정**(예: paired t-test / Wilcoxon), 효과크기 보고.

### 실험 매트릭스 (예시)
| 조건 \ 정책 | C-SPREAD | C-PACK | C-RL |
|---|---|---|---|
| Low / steady | ×5 | ×5 | ×5 |
| Med / steady | ×5 | ×5 | ×5 |
| Med / **bursty** | ×5 | ×5 | ×5 |
| High / bursty | ×5 | ×5 | ×5 |

---

## 6. RL 문제 정식화 (MDP) — 평가 대상 정책의 명세

- **State (s):** 각 worker별 `[cpu_alloc, cpu_actual_util, mem_alloc, mem_actual_util, n_pods, is_active]` + 들어온 Pod `[cpu_req, mem_req, (예측 usage), 추정 수명]` + (선택) 최근 도착률.
- **Action (a):** Pod를 배치할 워커 선택 `{worker01, worker02, ...}` (필요 시 "보류/대기" 추가). 비활성 워커 선택 = resume 동반.
- **Transition:** 배치 후 다음 Pod 도착까지 진행, 비워진 워커 절전.
- **Reward (r):** `r = -(ΔE_energy) - λ_qos·(QoS 위반) - λ_act·(active node 수)` (+ 정상 완료 보상). 가중치 λ는 운영 목표에 맞춰 튜닝(가설 4와 연결).
- **Objective:** 에피소드 누적 보상 최대 = 장기 에너지·QoS 균형.

> action space가 작아(worker 2~) **DQN 계열**(Double/Dueling DQN + PER) 적합. 노드 확장 시 노드별 점수 회귀형(Score-plugin 스타일)으로 일반화.

---

## 7. 타당성 위협 (Threats to Validity)
- **측정:** 단일 물리 CPU 공유 → VM suspend 없으면 RAPL 무변화. 절전 메커니즘을 모든 정책에 동일 적용해 통제. RAPL은 호스트 전체라 노드/Pod 분해 불가 → node-hours를 보조 proxy로.
- **내적 타당성:** 백그라운드 데모 Pod·스왑 사용(현재 1.7Gi)·thermal 변동 통제 필요.
- **외적 타당성:** 3노드·동질·소규모 → 일반화 주장 제한. Online Boutique로 현실성 보강하되 결론은 "소규모 동질 클러스터" 범위로 한정.
- **재현성:** 동일 trace 시드·정책 라우팅·반복 측정으로 확보.
