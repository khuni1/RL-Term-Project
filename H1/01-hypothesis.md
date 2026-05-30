# H1 — 가설: Consolidation 학습으로 idle 노드 전력 절감

> 상위 문서: [../.claude/03-hypotheses-rl-energy-improvement.md](../.claude/03-hypotheses-rl-energy-improvement.md) 가설 1
> 환경 제약: [../.claude/04-current-environment.md](../.claude/04-current-environment.md)

---

## 1. 핵심 가설 (H1)

> **RL 에이전트가 워크로드를 더 적은 노드에 *안전하게* 통합(consolidation)하도록 학습하면, 비워진 노드를 절전/종료시켜 클러스터 총 전력을 줄일 수 있다. 그리고 이 절감은 정적 빈 패킹(`MostAllocated`)보다 더 크거나, 같은 절감을 더 적은 QoS 위반으로 달성한다.**

### 세부 명제로 분해

- **H1-a (기본 대비):** RL 스케줄러는 디폴트 `LeastAllocated`(spreading) 대비 동일 워크로드를 더 적은 active node-hour로 처리하여 총 에너지(J)를 줄인다.
- **H1-b (정적 팩킹 대비 — 진짜 연구 질문):** RL 스케줄러는 정적 `MostAllocated`(bin-packing) 대비
  - (i) **request가 아닌 실제 사용량**을 기준으로 통합하고,
  - (ii) **시간적 버스트/동시 피크**를 회피하여,
  - **같은 에너지에서 QoS 위반이 더 적거나, 같은 QoS에서 에너지를 더 절감**한다.

> ⚠️ **H1의 약점과 스코핑:** "몰아넣으면 전력이 준다"는 사실 자체는 RL 없이 `MostAllocated` config 한 줄로 달성된다. 따라서 본 연구의 기여는 H1-b, 즉 **"정적 빈 패킹이 못 하는 부분(실측 사용량·시간 동특성·QoS 경계 학습)을 RL이 메우는가"** 에 있다. 평가는 반드시 세 baseline `{LeastAllocated, MostAllocated, RL}` 비교로 설계한다.

---

## 2. 이론적 근거

### 2.1 서버 전력의 비선형성
- 서버는 idle 상태에서도 peak의 **약 50~60%** 전력을 소비(고정 비용). 따라서 **노드 수(켜져 있는 노드)** 가 총 전력의 1차 결정 요인.
- 활용률을 조금 높이는 한계 전력(dynamic)보다, **idle 노드 하나를 제거**하는 절감이 훨씬 큼.
- → 같은 작업을 **더 적은 노드**에 몰고 나머지를 끄는 것이 에너지 우위.

### 2.2 정적 빈 패킹의 한계 = RL의 기회
| 정적 `MostAllocated` | RL의 보완 |
|---|---|
| **request** 기준 (선언값, 과대/부정확) | **실측 usage** 기준 |
| Pod 하나씩 greedy·정적 | **시퀀스/시간축** 고려, 동시 피크 회피 |
| co-location **간섭 모델 없음** | 잘 맞는 조합 학습 |
| 에너지 **간접**(자원비율) | 전력(RAPL)·QoS **직접 보상** |
| 노드 **안 끔** | 통합→절전을 한 목적함수로 |

### 2.3 선행 연구 방증
- SDQN-n: consolidation으로 노드당 CPU 20%↑ 절감.
- Smart-Kube: active node 최소화로 에너지 절감.
- PPO 기반: 최대 24% 에너지 절감.

---

## 3. 본 환경에서의 구체화 (3-node KVM)

- 클러스터: master(control-plane, taint로 일반 Pod 제외 가정) + **worker01, worker02** (각 2vCPU/4GiB, 동질적).
- **스케줄링 결정 공간:** 들어오는 Pod를 worker01 / worker02 중 어디에 둘지.
  - Spreading: 두 worker에 분산 → 항상 2개 켜짐.
  - Consolidation: worker01에 몰고 **worker02를 절전/종료** → 1개만 켜짐.
- **전력 측정:** 호스트 **RAPL(`intel-rapl:0`, package-0)** 로 물리 패키지 전력 측정.

> 🔑 **결정적 제약:** 3 VM이 **단일 물리 CPU 패키지를 공유**한다. worker02에 Pod를 안 두기만 하고 **VM을 켜둔 채로면 host RAPL은 거의 안 변한다**(idle VM ≈ idle). 따라서 H1의 에너지 절감을 실제로 실현·측정하려면 **비워진 worker VM을 `virsh suspend`/`shutdown`** 하여 vCPU 스레드를 반납해야 한다. → **"통합 + 노드 절전" 액션을 한 세트로** 다뤄야 함.

> 🔒 **검증 불가 항목:** 노드가 동질적이라 가설 3(이기종 perf/Watt)은 본 환경에서 테스트 불가. 필요 시 worker01/02에 `virsh schedinfo`(cpu quota) 또는 vCPU 수를 차등 부여해 인위적 이기종성을 만든 *확장 실험*으로만 가능.

---

## 4. 가설이 기각될 조건 (falsifiability)
- RL이 `MostAllocated` 대비 **유의미한 에너지·QoS 개선을 못 보이면** H1-b 기각 (= RL은 config 한 줄 대비 가치 없음).
- 공격적 통합이 **QoS 위반(지연 p99↑, throttling, OOM, pending 증가)** 을 에너지 절감분 이상으로 유발하면 H1 기각.
- 단일 물리 CPU 공유 탓에 VM suspend로도 host RAPL이 유의미하게 안 줄면, **본 환경에서의 측정 가능성** 자체에 한계 (→ 시뮬레이터 전력모델로 보강).
