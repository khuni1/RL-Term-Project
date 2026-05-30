# H1 종합 보고서 — RL 기반 에너지 인지 K8s 스케줄링: Consolidation 가설

> 작성 2026-05-30. 본 문서는 H1 연구 전체를 하나의 서사로 종합한다. 세부는 각 마일스톤 문서 참조:
> 가설 [01](./01-hypothesis.md) · 설계 [02](./02-experiment-design.md) · MDP [04](./04-mdp-formulation.md) ·
> 결과 [M0](./M0-findings.md) · [M2](./M2-findings.md) · [M2.5](./M2.5-findings.md) · [M3](./M3-findings.md) · [M3.5](./M3.5-findings.md) · 진행 [PROGRESS](./PROGRESS.md)

---

## 0. 한 문단 요약 (TL;DR)

기본 kube-scheduler가 에너지를 직접 최적화하지 않는다는 점에서 출발해, **RL이 통합(consolidation)으로 에너지를 줄일 수 있는가**를 검증했다. 그 과정에서 (1) **단일 호스트 가상 테스트베드에서는 실측 전력으로 통합 이득을 측정할 수 없음**(물리 한계)을 확인하고 평가 통화를 *모델 기반 에너지 + node-hours*로 피벗했고, (2) **통합 이득의 진짜 레버는 overcommit**이며 request 기반 스케줄링은 그걸 못 살린다는 것, (3) **실사용 기반 휴리스틱 하나가 기본 정책들을 Pareto 지배**한다는 것, (4) **RL(DQN)이 위상(버스트 상관) 정보를 *학습*해 전문가 휴리스틱 수준의 QoS 절감에 도달**하나 *완벽 신호* 하에선 그 휴리스틱을 능가하지 못한다는 것, 그리고 (5) **위상 신호가 불완전해지면(현실적 조건) RL이 규칙 기반 oracle을 명확히 이긴다**(강건성)는 것을 보였다. 최종 결론: **RL은 기본 스케줄러를 이기고, 미지의 상관을 자동 발견하며, 무엇보다 *신호가 불확실할 때 강건하다* — 이것이 잘 만든 휴리스틱 대비 RL의 진짜 가치다.**

---

## 1. 연구 질문과 동기

- 기본 kube-scheduler는 2단계(Filter→Score)로 Pod를 배치하며, 디폴트 Score(`LeastAllocated`)는 **부하 분산**이 목표다. **에너지는 목적함수에 없다.** (배경: [.claude/01-default-k8s-scheduler.md])
- 서버 전력은 idle에서도 peak의 50~60%를 쓰므로, **워크로드를 적은 노드에 통합하고 빈 노드를 끄면** 총 전력이 준다는 것이 통합 가설(H1)의 근거.
- **연구 질문:** RL이 정적 빈 패킹보다 *안전하게* 통합하여 더 적은 에너지(node-hours)를, QoS 위반 없이 달성하는가?

## 2. 환경 / 방법론

- **테스트베드:** 단일 호스트(AMD Ryzen 5 5600) 위 KVM VM 3대 = k8s v1.29 클러스터(master + worker01/02, 각 2 vCPU/4GiB). ([.claude/04-current-environment.md])
- **전력:** 호스트 RAPL(intel-rapl powercap) 실측 가능.
- **2단계 전략(Sim-to-Real):** 시뮬레이터에서 RL 학습 → baseline과 비교.

## 3. 발견의 서사 (M0 → M3)

### M0 — "실측 전력으로는 통합 이득을 못 본다" (방법론 피벗)
부하 하에서 SPREAD(2워커 분산) vs PACK(1워커 집중+1 suspend)을 동일 작업량으로 비교 → **전력차 ≈ −0.8%(노이즈)**.
- 이유(물리): 단일 물리 CPU는 총 작업량만큼 전력을 쓴다(통합은 작업량 보존). 통합이 줄일 수 있는 "노드별 고정 idle 비용"은 **물리적으로 분리된 머신**의 개념인데, 한 박스의 VM들은 그걸 공유한다.
- → **평가 통화 피벗:** 주지표 = **active node-hours(실측)** + **모델 기반 E_model**. (선행 RL 연구의 표준)

### M1 — 전력 모델 캘리브레이션
호스트 부하 sweep: `P_host(k) = 43.64 + 8.32·k`, **R²=0.994** → 선형 전력 모델 형태 검증. dynamic slope **8.32 W/vCPU**, host idle **43.6 W**. → `P(u)=P_idle+(P_max−P_idle)·u` 프리셋으로 사용.

### M2 — 시뮬레이터 검증 + "overcommit이 핵심 레버"
- request 기준 admission(overcommit=1)에서는 **packing 정책이 node-hours를 못 줄인다**(실사용이 낮아도 request에 묶임).
- overcommit↑일수록 통합 절감↑이지만, 정적 `MostAllocated`는 request만 보고 overcommit → **QoS 폭증**(oc=2.0에서 절감 18% / QoS 10×, oc=3.0에서 36% / QoS 25×).
- → RL 표적 명확화: **실사용/피크를 보고 *안전하게* overcommit하여 Pareto 개선.**

### M2.5 — "실사용 휴리스틱이 이미 기본 정책을 지배한다"
RL이 넘어야 할 진짜 상대 = **usage-aware greedy**. peak 기반 QoS·노이즈 추정 하에서:
- **usage-greedy가 least/most를 두 축(node-hours↓, QoS↓) 모두에서 지배.**
- → "RL로 에너지 절감"이라는 헤드라인이 약함을 데이터로 확인. RL의 한계기여를 정직하게 봐야 함.

### M2.5+ — "RL이 필요하려면 시간적 상관이 필요하고, 그건 scale에 의존"
시나리오4(anti-phase 상보 통합) 주입: 같은 위상=피크 동시(경합), anti-phase=피크 안 겹침(안전). usage-greedy는 평균만 봐서 구분 못 함. 위상 인지 oracle이 동일 통합도에서 QoS를 줄이는가?
- **갭은 노드 수 의존:** N=2 +9.8%(작음), **N=4 +17.3%, N=6 +18.9%**.
- → **N≥4 시뮬레이션**에서 RL이 학습할 표적 존재. 실제 2-노드 클러스터에선 자유도 부족으로 갭 작음.

### M3 — RL(DQN) 학습 결과
N=4, anti-phase, class one-hot 노출. 20 시드 평가(raw 지표):

| 정책 | node-hours | QoS_viol |
|---|---|---|
| least / most / usage | 3.32~3.35 | 1150~1175 |
| **phase-oracle (규칙 코딩)** | **3.32** | **938** |
| **RL (w_qos=10)** | 3.49 | 954 |
| RL (w_qos=5) | 3.58 | 900 |

- **RL은 anti-phase colocation을 *학습*** → usage 대비 QoS −17~22%, **phase-oracle 수준 도달**(갭 92~118% 회복). 규칙을 알려주지 않았다.
- **단 node-hours +5~8% 페널티** → hand-coded oracle에 근소 Pareto 열세.
- 보상 가중치 `w_qos`가 RL의 Pareto 위치를 좌우(과도하면 분산 코너로 수렴).

### M3.5 — "RL이 이기는 지점: 불완전 위상 신호 하 강건성"
phase-oracle는 **완벽한 클래스 라벨**을 받는다는 가정에 기댄다. 관측 라벨에 노이즈 P를 주되 dynamics(진짜 위상)는 불변으로 두고, RL을 각 노이즈에서 학습해 비교:

| label noise P | usage | oracle(rule) | RL(learned) |
|---|---|---|---|
| 0.0 (완벽) | 1153 | **930** | 941 |
| 0.2 | 1153 | 1002 | **907** |
| 0.4 | 1153 | 1051 | **964** |
| 0.6 | 1153 | 1108 | **1086** |

→ **P≈0.1에서 교차.** 완벽 라벨이면 규칙이 약간 낫지만, **조금이라도 불완전해지면 RL이 oracle을 명확히 이긴다**(QoS −8~9%). oracle은 틀린 라벨을 맹신해 no-info floor(1153)로 수렴, RL은 강건. 그림 [code/data/m35_robustness.png](./code/data/m35_robustness.png). 상세 [M3.5](./M3.5-findings.md).

## 4. 종합 결론

| 상황 | 최선 정책 |
|---|---|
| request만 봄 (overcommit 없음) | 정책 무관(packing 무의미) |
| 실사용 평균만 봄 | usage-greedy (least/most 지배) |
| 완벽한 위상 라벨 | phase-oracle (규칙) — RL은 복원만 |
| **불완전 위상 라벨 (현실)** | **RL (학습) — 강건성으로 우위** |

1. **기본 스케줄러는 진다.** least/most(request 기반)는 overcommit 하에서 usage/phase/RL 모두에게 Pareto 열세.
2. **핵심 통찰은 "RL"이 아니라 "usage-aware + phase-aware consolidation"이다.**
3. **RL의 고유 가치 = (a) 자동 발견 + (b) 불확실성 강건성.** 상관 구조를 모를 때 학습으로 찾아내고, 신호가 불완전할 때 규칙보다 강건하다.
4. **완벽 신호 하에선 잘 만든 규칙이 RL과 같거나 낫다.** 학습의 우위는 *불확실성*에서 나온다.

> 정직한 한 줄: **"RL은 기본 스케줄러를 이기고, 미지의 상관을 자동 발견하며, 신호가 불완전할 때 규칙 기반 휴리스틱보다 강건하다 — 이것이 RL의 진짜 가치다."**

## 5. 한계 (Threats to Validity)

- **에너지는 측정값이 아니라 모델 산정값.** 단일 호스트 wall-power로는 검출 불가(M0). 절감률은 가정한 `P_idle`의 산물.
- **규모/일반화:** 핵심 RL 효과는 N≥4 *시뮬레이션*에서만. 실제 테스트베드는 N=2라 입증 불가(→ M4에서 VM 증설로 N확장 예정).
- **anti-phase는 설계된 구조.** 상보 colocation은 실 데이터센터 기법이라 억지는 아니나, RL을 필요하게 만든 시나리오임을 명시.
- **phase-oracle는 완벽한 클래스 라벨**을 받음 — 현실의 불완전 라벨에선 oracle이 취약할 수 있음(§6).
- **워크로드는 trace-grounded 합성**(실 trace 풀 다운로드 비현실적). 분포는 문헌 기반.

## 6. 향후 (RL이 *이길* 수 있는 지점, 정직한 가설)

- **불완전 신호 하 강건성:** phase-oracle의 클래스 라벨을 노이즈/부분관측으로 저하시키면, 규칙은 취약해지고 RL의 학습된 표현이 더 강건할 수 있음 → **RL 우위 후보 1순위**. (M3.5)
- **실 클러스터 검증(M4):** 호스트에 KVM VM 신규 생성→클러스터 join으로 N≥4 확장, 커스텀 스케줄러 배포, 기능·node-hours 실측.
- 연속/다중 위상, 미래 도착 인지가 필요한 구조, 보상의 node-hours 직접 정렬 + 장기 학습.

## 7. 산출물 (재현)
- 시뮬레이터·전력모델·baseline·RL: [code/](./code/) ([code/README.md](./code/README.md))
- 학습: `run/run_m3_train.py`, 평가: `run/run_m3_eval.py`, 대표 모델 `models/dqn_wq{5,10}`.
- 전력 캘리브레이션: `run/run_m1_calibrate.py` → `data/calibration.json`, `config/cluster.yaml`.
- 환경: pyenv `rl_termproject`(3.10.14), torch cu124, GPU GTX 1660 SUPER.
