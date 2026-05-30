# 02. 관련 연구 및 구현체 조사 (RL 기반 / 에너지 인지 K8s 스케줄러)

> 2024~2026 기준 조사. 각 항목은 RL 기법 / 상태·행동·보상 설계 / 통합 방식 / 결과 / 한계 위주로 정리.

---

## A. 핵심 논문 및 구현체

### 1. SDQN / SDQN-n — Compute-intensive Pod용 RL 커스텀 스케줄러
- **출처:** [arXiv:2601.13579](https://arxiv.org/abs/2601.13579) ([PDF](https://arxiv.org/pdf/2601.13579), [HTML](https://arxiv.org/html/2601.13579))
- **RL 기법:** Deep Q-Network(DQN) 기반 두 변형 — SDQN, SDQN-n.
- **목표:** 컨테이너화된 ML 학습 등 **compute-intensive 워크로드**의 Pod 배치 최적화.
- **결과:**
  - 기본 스케줄러 및 신경망 baseline(Transformer, LSTM) 대비 **노드당 평균 CPU 사용률 10% 감소**.
  - SDQN-n은 **Pod 통합(consolidation)** 전략으로 더 적은 노드에 집중 → **20% 이상** 절감.
  - 통합 전략이 **더 친환경적/에너지 효율적 데이터센터**에 기여.
- **한계:** 시나리오마다 다른 전략이 필요(일반화 한계). Abstract 수준이라 상세 reward 설계는 불명확.

### 2. Energy-Aware Framework for K8s Scheduling using RL (이론적 프레임워크)
- **출처:** [SpringerLink, 2025](https://link.springer.com/chapter/10.1007/978-3-031-91337-2_75)
- **RL 기법:** DQN.
- **특징:** 클러스터 상태/워크로드 특성에 **동적으로 적응**하는 아키텍처를 이론적으로 제안. 자원 할당 효율, 운영 비용 절감, 성능 향상을 목표로 함. (실험보다 framework 제안 중심)

### 3. RLKube — Scoring Plugin으로 통합된 DRL 스케줄러
- **출처:** [Survey 2508.05949](https://arxiv.org/html/2508.05949) 내 소개, RUC 석사 논문 [Energy-Aware Scheduling in Kubernetes Using RL](https://rucforsk.ruc.dk/ws/files/111189788/Thesis_Computer_Science_2025.pdf)
- **RL 기법:** **Double DQN + Prioritized Experience Replay(PER)**.
- **통합:** Kubernetes 스케줄링 파이프라인에 **Score 플러그인**으로 직접 통합 (out-of-tree).
- **상태(State):** Prometheus에서 수집한 **실시간 클러스터 메트릭**.
- **행동(Action):** 노드 선택.
- **보상(Reward):** **에너지 절감 + 공정성(fairness) + 처리량(throughput)** 의 조합.
- **목표:** 자원 활용률 및 Pod 처리량 극대화 + 에너지 효율 개선.

### 4. DRS — Microservice 기반 시스템용 DRL 스케줄러
- **출처:** [Preprint PDF](https://d197for5662m48.cloudfront.net/documents/publicationstatus/123639/preprint_pdf/9115f3d0d9e95898b479107b255359c4.pdf), **코드 공개:** [github.com/JolyonJian/DRS](https://github.com/JolyonJian/DRS)
- **RL 기법:** DQN.
- **목표:** 기본 스케줄러로 인한 **자원 사용 불균형(load imbalance) 완화**.
- **결과:** kube-scheduler 대비 **전체 자원 활용률 27.29% 향상**, **부하 불균형 평균 2.90× 감소**.
- **의의:** 실제 구현 코드가 공개되어 있어 **참고 베이스라인**으로 유용.

### 5. Smart-Kube — 활성 노드 최소화 DRL
- **출처:** [Survey 2508.05949](https://arxiv.org/html/2508.05949)
- **RL 기법:** DRL (sequential decision-making, MDP).
- **핵심 아이디어:** Job 스케줄링을 순차 의사결정으로 모델링하고, **활성 노드 수(active nodes)를 최소화**하여 에너지 소비 절감. → 빈 노드를 끄거나 절전 모드로 전환 가능 (consolidation 철학).

### 6. PPO 기반 에너지 최적화 스케줄러
- **출처:** [Survey 2508.05949](https://arxiv.org/html/2508.05949)
- **RL 기법:** **PPO (Proximal Policy Optimization)**.
- **결과:** 이기종(heterogeneous) 환경에서 기본 스케줄러 대비 **최대 24% 에너지 절감**. Custom Operator(CRD)로 구현.

### 7. EETS — Energy-Efficient Task Scheduling
- **출처:** [Survey 2508.05949](https://arxiv.org/html/2508.05949)
- **RL 기법:** **Double Dueling DQN + PER**.
- **모델링:** 배치 태스크 스케줄링을 MDP로.
- **보상:** **에너지 소비 + 대기 시간 + 실행 메트릭**을 **가중치 튜닝**으로 균형.

### 8. CarbonFlex — Case-based Learning, 탄소 인지
- **출처:** [Survey 2508.05949](https://arxiv.org/html/2508.05949)
- **기법:** Case-based learning으로 near-optimal 클러스터 자원 프로비저닝/탄력적 스케줄링을 모방. **과거 job + 탄소 배출 트레이스** 활용.

### 9. DL2 — Deep Learning 기반 스케줄러
- **출처:** [Survey 2508.05949](https://arxiv.org/html/2508.05949)
- **기법:** DL로 태스크별 자원 할당을 동적으로 조정. DL 전용 클러스터에서 fair-allocation 대비 효율 향상.

---

## B. 탄소/에너지 인지 스케줄링 (RL 외 + 보조 기법)

- **A Survey on Task Scheduling in Carbon-Aware Container Orchestration** — [arXiv:2508.05949](https://arxiv.org/pdf/2508.05949). 본 분야의 **가장 포괄적 서베이**. RL/휴리스틱/예측 기반 접근을 분류.
- **A survey of DRL techniques for Energy-efficient green cloud computing** — [Cluster Computing 2025](https://link.springer.com/article/10.1007/s10586-025-05727-w). DRL 기반 자원 할당/VM 배치/워크로드 스케줄링 정리.
- **Carbon emission-aware job scheduling for Kubernetes** — [J. Supercomputing 2023](https://link.springer.com/article/10.1007/s11227-023-05506-7). 탄소 배출 인지 잡 스케줄링.
- **Towards Carbon-Aware Container Orchestration (Federated Learning)** — [arXiv:2510.03970](https://arxiv.org/pdf/2510.03970). FL로 워크로드 **에너지 소비 예측** (프라이버시 보존). RL의 상태/보상에 쓸 수 있는 예측 모델.
- **Optimizing K8s Scheduling for Web Apps using ML** — [MDPI Electronics 2025](https://www.mdpi.com/2079-9292/14/5/863).
- **An RL-Based Model for Optimized K8s Scheduling** — [IEEE 2023](https://ieeexplore.ieee.org/document/10355623/).
- **Scheduling Kubernetes Tasks with RL (석사논문)** — [PoliTO](https://webthesis.biblio.polito.it/31868/1/tesi.pdf).

---

## C. 공개 코드 / 참고 구현

| 프로젝트 | 링크 | RL 기법 | 비고 |
|---|---|---|---|
| **DRS** | [github.com/JolyonJian/DRS](https://github.com/JolyonJian/DRS) | DQN | 마이크로서비스, 코드 공개 |
| RLKube | (논문/석사논문 기반) | DDQN + PER | Score 플러그인 통합, Prometheus 상태 |
| SDQN/SDQN-n | arXiv:2601.13579 | DQN | compute-intensive, consolidation |
| KubeRLBridge | (SpringerLink framework) | DQN | 시뮬레이터 학습 모델을 클러스터에 배포하는 브리지 컴포넌트 |

> **에너지 측정 도구(실험 단계 대비):** [Kepler](https://github.com/sustainable-computing-io/kepler) (eBPF + RAPL 기반 Pod 단위 전력 추정), Prometheus + node-exporter, Scaphandre 등.

---

## D. 공통 설계 패턴 (메타 정리)

문헌 전반에서 반복되는 RL 스케줄러 설계:

- **State(상태):** 노드별 CPU/Memory 활용률, 노드 특성(용량/이기종성), Pod 요구량, 네트워크 토폴로지, (탄소/전력 메트릭). 주로 **Prometheus**로 수집.
- **Action(행동):** 노드 선택(node selection)이 주류. 일부는 주파수 스케일링(DVFS), 자원 할당량 조정까지 포함.
- **Reward(보상):** **에너지 절감 / 지연(latency) 최소화 / QoS 준수 / 공정성 / 처리량** 의 **가중합**.
- **알고리즘:** DQN 계열이 압도적(DQN, Double DQN, Dueling DQN, PER 조합). 정책 기반은 PPO.
- **통합:** 대부분 **Score 플러그인** 또는 **Custom Operator(CRD)** 로 컨트롤 플레인에 통합.

## E. 식별된 공통 한계 / 오픈 챌린지

- **GPU 스케줄링**, AI 워크로드의 GPU 전력 관리 최적화.
- 성능 vs 지속가능성(sustainability)의 **알고리즘 트레이드오프**.
- **마이크로서비스 특화** 제약(의존성/통신).
- **다목적(multi-objective)** 데이터센터 최적화.
- **분산/연합** 환경에서의 학습 조율(federated coordination).
- Sim-to-real 격차: 시뮬레이터 학습 모델의 실제 클러스터 일반화.
