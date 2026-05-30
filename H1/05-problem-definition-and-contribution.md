# H1 — 문제 정의 및 기여 (선행연구 대비)

> 선행 2편을 근거로 우리 문제를 정확히 좌표화하고, 메우는 빈틈(기여)을 명시한다.
> 참조: `Reference/DRS ...pdf` (Jian et al., SPE 2024) · `Reference/An_RL-Based_Model_for_Optimized_Kubernetes_Scheduling.pdf` (Rothman & Chamanara, IEEE ICNP 2023)
> 근거 결과: [M0](./M0-findings.md)·[M2](./M2-findings.md)·[M2.5](./M2.5-findings.md)·[M3](./M3-findings.md)·[M3.5](./M3.5-findings.md) · 종합 [REPORT](./REPORT.md)

---

## 1. 선행연구 핵심 (정확히)

### DRS (Jian et al., 2024) — "RL k8s 스케줄러 + MDP"의 대표 앵커
- **정식화:** 스케줄링을 MDP로. **State** = 노드별 6자원 활용률(CPU·Mem·net recv/tran·disk r/w) + Pod 요청, [0,100] 정규화. **Action** = 노드 선택. **Reward** = `α·AvgUtil − β·Imbalance`.
- **목표:** **자원 활용률↑ + 부하 불균형↓ (load balancing).** → 보상이 *평균 활용률을 올리고 노드 간 표준편차를 줄이는* 방향 = **분산/균형** 지향.
- **구현:** DQN, KSF 기반 second scheduler, 노드별 DRS monitor(socket), 5노드(이기종) 실클러스터.
- **결과:** Kube-scheduler 대비 활용률 +27.29%, imbalance −2.90×, CPU 오버헤드 3.27%.

### RLKube (Rothman & Chamanara, 2023) — "에너지 목적 + DDQN+PER + plugin"의 앵커
- **정식화:** **State** = [노드 활용률]+[용량]+[Pod 요청] 정규화. **Action** = 노드. **DDQN+PER**, PreScore scoring plugin(Go), Prometheus+NodeExporter+InfluxDB.
- **다목적 보상/정책:** π^Z = **빈 머신 비율**(|Z|/|M|, =active 머신 최소화 → 에너지), π^U = 활용률 거듭제곱 평균(에너지), π^O = Pod당 +1(throughput), π^Y = log(pods)/active(혼합), π^F = fragmentation.
- **baseline:** K8s-LA(LeastAllocated, 디폴트=throughput용) vs **K8s-MA(MostAllocated, 에너지용)**.
- **핵심 결과(주목):** energy(=사용 머신 수)에서 **K8s-MA(정적 휴리스틱)가 RL 정책들보다 머신을 더 잘 줄였고**, π^U는 MA 대비 *marginal* 개선에 그침. throughput에선 대부분 LA를 능가.
- **저자 결론의 future work:** DQN 고정 입출력의 비확장성; 그리고 **"classification을 추가 입력 feature로 넣어 모델이 입력 분류에 따라 의사결정을 적응"** 하는 통합 모델 제안.

---

## 2. 두 논문이 남긴 빈틈 (Gaps)

| # | 빈틈 | DRS | RLKube | 우리 대응 |
|---|---|---|---|---|
| G1 | **에너지 목적 부재 / 약한 baseline** | 에너지 목적 없음(균형 지향) | 에너지 목적 O, 그러나 **정적 MA가 RL을 이김** — "RL이 강한 휴리스틱 대비 무엇을 더하나" 미규명 | usage/phase-aware **강한 휴리스틱**을 baseline으로 두고 RL 한계기여 정량화 (M2.5/M3) |
| G2 | **에너지 측정 가능성 미검토** | util/imbalance proxy, 실전력 X | "사용 머신 수" proxy, 실전력 X | 단일 호스트 wall-power 측정 불가를 실증→**캘리브레이션 전력모델 + node-hours**로 명시적 피벗 (M0/M1) |
| G3 | **상태가 순간 스냅샷** (시간 동특성 무시) | 수초 평균 util | 순간 util | **시간가변 버스트 + 위상 상관(anti-phase)** 도입, 상보 colocation을 새 축으로 (M2.5+) |
| G4 | **완벽한 모니터링 가정** | Prometheus/monitor 정확 가정 | Prometheus 정확 가정 | **신호 불완전(라벨 노이즈) 하 강건성**을 RL의 진짜 우위로 규명 (M3.5) |
| G5 | **overcommit 레버 미식별** | (해당 없음) | 암묵적 | request 기반에선 packing 무의미, **consolidation 이득=overcommit**을 명시 (M2) |

> 특히 **RLKube의 자기 결과(MA가 RL을 이김)와 결론(classification feature 제안)** 은 우리 연구가 들어갈 빈틈을 *그들 스스로* 가리키고 있다: (a) 강한 휴리스틱 대비 RL의 가치를 따져야 하고, (b) 입력 분류(=우리 위상 클래스) feature가 핵심일 수 있다.

---

## 3. 우리 문제 정의 (Refined Problem Statement)

> **Kubernetes pod-to-node 스케줄링을 MDP로 두고(=DRS), 에너지 효율(consolidation)을 목적으로(=RLKube) RL을 적용하되 — 정적 휴리스틱이 강력한 이 문제에서 *학습이 실제로 언제·왜 가치 있는가*를, 에너지 측정 가능성·시간적 워크로드 상관·신호 불완전성까지 통제하여 규명한다.**

구체 세팅: N개 동질 노드, overcommit 허용, Pod는 시간가변 버스트(위상 클래스 보유). 주지표 = **active node-hours**(+ 캘리브레이션 전력모델 E_model), 제약지표 = QoS 위반(피크 경합). baseline = {default(Least), Most, **usage-aware greedy**, **phase-oracle**}.

---

## 4. 우리 기여 (Contributions)

- **C1 — 강한 baseline 하 RL 한계기여의 정직한 규명 (G1).** default뿐 아니라 **usage-aware/phase-aware 휴리스틱**과 비교. 결과: **완벽 신호에선 휴리스틱이 RL과 같거나 낫다**(M3). 이는 RLKube가 "MA가 RL을 이김"으로 부분 관찰한 현상을 *일반화·설명*한 것.
- **C2 — 에너지 측정 가능성의 명시적 처리 (G2).** 단일 물리 호스트에서 consolidation의 wall-power 절감 ≈0임을 실측(M0). → **node-hours + 캘리브레이션 전력모델**로 평가 통화를 전환하고, 에너지 주장의 *지위*(측정 아닌 모델 산정)를 투명화. (선행 2편은 proxy를 쓰면서 이 한계를 명시하지 않음.)
- **C3 — consolidation 이득의 레버 = overcommit 규명 (G5).** request 기반(overcommit=1)에선 packing 정책이 node-hours 무관, overcommit에서만 절감 발생하나 정적 packing은 QoS 폭증. RL 표적을 정확히 좌표화.
- **C4 — 시간적 버스트 상관(anti-phase) 축 도입 (G3).** 순간 스냅샷을 넘어, 피크 타이밍 상관을 모델링. **상보 colocation**을 학습 표적으로 제시하고, RL이 class feature로부터 그 전략을 *자동 학습*함을 보임(M3, 갭 92~118% 회복).
- **C5 — 불완전 신호 강건성 = RL의 진짜 우위 (G4, 핵심).** 위상 라벨에 노이즈를 주되 dynamics는 불변. **완벽 라벨이면 규칙(oracle) 우세지만, 신호가 불완전해지면(P≥0.1) RL이 oracle을 역전**(QoS −8~9%). → RLKube가 future work로 가리킨 "classification feature 기반 적응"을 실증하고, **학습의 가치가 불확실성에 있음**을 규명.

---

## 5. 한 줄 포지셔닝

> DRS는 *RL로 k8s 부하를 균형*시켰고, RLKube는 *RL로 에너지를 목적화*했으나 정적 휴리스틱을 확실히 넘지 못했다. **우리는 이 문제에서 "학습이 언제 가치 있는가"를 정직하게 답한다: 완벽 신호엔 휴리스틱으로 충분하고, *불완전·시간상관 워크로드*에서 RL이 강건성으로 우위를 가진다.** 이는 두 선행연구가 가정(완벽 모니터링)·관찰(MA>RL)·전망(classification feature)으로 남긴 빈틈을 정확히 메운다.

---

## 6. 관련연구 절 배치 가이드 (중간보고용)
- **DRS** → "RL+k8s pod-to-node MDP의 대표"로 인용, 우리 MDP/테스트베드 정당화. 차별점: *균형(spread) vs 에너지(consolidation)*, *순간상태 vs 시간상관*.
- **RLKube** → "RL+에너지+DDQN+plugin"으로 인용, 우리 에너지목적·알고리즘·M4 배포 정당화. 차별점: *약한 baseline vs 강한 휴리스틱 비교*, *완벽신호 가정 vs 강건성*, 그리고 그들의 "MA>RL" 결과·"classification feature" 전망을 우리 결과로 연결.
