# H1 / M2 결과 — 시뮬레이터 검증 + overcommit이 핵심 레버

> 스크립트 [code/run/run_m2_sim.py](./code/run/run_m2_sim.py) · 시뮬 [code/sim/](./code/sim/) · 2026-05-30

---

## 1. 무엇을 검증했나
- `workload_gen`(합성 trace) + `cluster_env`(이벤트 구동 semi-MDP, 전력모델 보상) + `baselines`(least/most/random)가 end-to-end 동작.
- 동일 trace에서 정책별 **node-hours / E_model / QoS** 비교.

## 2. 핵심 발견: overcommit이 consolidation을 좌우한다

`overcommit` = request 합을 노드 용량의 몇 배까지 허용하는가 (=노드 초과 구독).
med_steady 시나리오, most(PACK) vs least(SPREAD), seeds=5:

| overcommit | most node-hours 절감 | most QoS_viol | least QoS_viol | 해석 |
|---|---|---|---|---|
| **1.0** | ~0% | 0.0 | 0.0 | request에 묶여 **packing 정책 무의미** |
| **1.5** | +7.6% | 0.68 | 0.008 | 절감 시작, QoS 비용 등장 |
| **2.0** | +18.2% | 15.9 | 1.6 | 절감 큼, **most QoS 10× 폭증** |
| **3.0** | +36.3% | 132 | 5.2 | 절감 최대, **most QoS 25× 폭증** |

med_bursty에선 overcommit=2.0에서 most의 QoS(176)가 least(161)보다 **오히려 높고 reward도 나쁨** — 버스트 하 blind packing의 위험.

## 3. 왜 이게 H1-b의 정확한 동기인가

1. **request 기준 admission(overcommit=1)에서는 packing 정책이 node-hours를 못 줄인다.** 실사용(~43%)이 request보다 훨씬 낮아도, 스케줄러는 request에 묶여 둘 다 비슷한 노드 수를 쓴다.
2. **consolidation 이득은 overcommit에서만 나온다** — 낮은 실사용을 믿고 request를 초과 패킹할 때.
3. 그러나 **`MostAllocated`는 request만 보고 overcommit** 하므로, 실사용 버스트가 용량을 넘으면 **QoS가 폭증**한다. 절감과 QoS 위반이 같이 커진다(Pareto 상에서 나쁜 쪽).

→ **RL의 표적(H1-b):** **실사용·피크를 보고** overcommit을 조절하여, **most의 node-hours 절감은 얻되 QoS 폭증은 피하는** = 더 나은 Pareto 점. 구체적으로:
   - 실사용 낮은 Pod는 적극 통합, 피크가 겹칠 Pod는 분산.
   - 성공 기준: **동일 QoS에서 node-hours를 least보다 낮게**, 또는 **동일 node-hours에서 QoS를 most보다 낮게**.

## 4. 실험 설계 함의 (반영함)
- **`overcommit`을 핵심 독립 변수로 승격** (예: {1.0, 1.5, 2.0}). 1.0은 음성 대조(packing 무의미 확인), 2.0 부근이 trade-off가 선명.
- 평가는 **node-hours–QoS Pareto** 로 본다(단일 스칼라보다 Pareto가 정직).
- baseline `most`는 "공격적이지만 위험한 통합"의 상한 역할.

## 5. 부수 확인
- overcommit=1.0에서 node-hours는 **packing이 아니라 offered load(동시 request 수요)** 가 결정. 정책 간 차이 ±2% (노이즈).
- 전력모델·이벤트 적분 sanity OK: E_model이 node-hours와 일관 비례, switch/pending 정상.
- (구현 메모) 초기 `most`가 fit 검사 없이 첫 노드에 직렬화하던 버그 수정 → `action_mask`에 request-fit 반영, most는 fit 가능한 노드 중 alloc 최대 선택(정석 bin-packing).

## 6. 다음 (M3)
- `cluster_env`를 gym 래퍼로 감싸 **DQN(+Double/Dueling/PER)** 학습.
- 학습/평가 overcommit=2.0(med_steady, med_bursty) 중심.
- 목표: RL이 node-hours–QoS Pareto에서 least/most를 지배(dominate)하는지.
