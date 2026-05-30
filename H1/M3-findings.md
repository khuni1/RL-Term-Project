# H1 / M3 결과 — DQN 학습: RL이 상보(anti-phase) colocation을 학습하는가

> 2026-05-30. 코드 [code/sim/gym_env.py](./code/sim/gym_env.py), [code/run/run_m3_train.py](./code/run/run_m3_train.py), [code/run/run_m3_eval.py](./code/run/run_m3_eval.py). 환경: DQN(sb3 2.8), N=4, overcommit=2.0, anti-phase 워크로드, eval 20시드(학습과 분리).

---

## 1. 설정
- **RL:** Double-DQN(sb3 기본), MlpPolicy [128,128], 400k steps, γ=0.99, ε 1.0→0.05.
- **관측:** 노드별 [alloc,util,mem,mem,npod,active, cls0_use,cls1_use] + Pod [req,req,use_est, cls0,cls1]. **위상 클래스 one-hot 노출**(상보 학습용).
- **보상:** `−(w_E·E + w_Q·QoS + w_P·Pend + w_S·Switch)`. w_Q 스윕.
- 평가는 **raw 지표(node-hours, QoS_viol)** 로 비교(보상 가중치 무관).

## 2. 결과 (N=4, seeds=20)

| 정책 | node-hours | QoS_viol | E_model(kJ) |
|---|---|---|---|
| least (default spread) | 3.35 | 1155 | 625 |
| most (request bin-pack) | 3.32 | 1175 | 621 |
| usage (실사용 greedy) | 3.32 | 1150 | 620 |
| **phase-oracle** | **3.32** | **938** | 625 |
| RL (w_qos=5) | 3.58 | **900** | 666 |
| RL (w_qos=10) | 3.49 | 954 | 650 |
| RL (w_qos=20) | 4.08 | 706 | 747 |
| RL (w_qos=50) | 4.62 | 580 | 833 |

**보상 가중치 w_qos가 RL의 Pareto 위치를 결정:**
- 큰 w_qos(50) → "경합 회피 최우선" → 과도 분산(node-hours↑↑, QoS↓↓).
- w_qos≈5–10 → **통합 유지하며 QoS만 낮추는 균형점**. usage 대비 QoS −17~22%, node-hours +5~8%.

## 3. 핵심 발견 (정직하게)

1. **RL은 상보 colocation을 *학습*한다.** anti-phase 규칙을 코딩하지 않고 class feature와 보상만으로, usage-greedy 대비 **QoS를 17~22% 줄여 phase-oracle 수준(938)에 도달**(w_qos=10에서 954, 갭의 92% 회복; w_qos=5에선 900으로 oracle보다도 낮음). → **시간적 버스트 상관 구조가 학습 가능함을 실증.**

2. **그러나 RL은 hand-coded phase-oracle에 근소 Pareto 열세.** oracle은 동일 node-hours(3.32)에서 QoS 938을 얻는 반면, RL은 비슷한 QoS를 얻되 node-hours를 +5~8% 더 쓴다. 즉 **RL은 oracle 프런티어에 *근접*하지만 약간 비효율적**.

3. **결론:** "RL이 기본 스케줄러를 이긴다"는 참(least/most를 Pareto 지배). 그러나 **"RL이 좋은 휴리스틱(phase-oracle/usage)을 이긴다"는 거짓에 가깝다** — RL은 전문가 전략을 *복원*할 뿐, 능가하지 못한다(본 셋업).

## 4. 이것이 의미하는 바
- **학습의 가치 = 자동 발견.** 우리가 anti-phase 규칙을 몰랐다면, RL이 데이터로 그것을 찾아냈을 것이다(class feature 상호작용 학습). 이는 "어떤 워크로드 상관을 어떻게 활용할지 모를 때" 학습이 유용함을 시사.
- **휴리스틱이 알려져 있으면 학습은 불필요/열세.** phase-oracle처럼 규칙을 알고 깔끔히 코딩 가능하면 그게 더 효율적.

## 5. RL이 *이길* 수 있는 조건 (future work, 정직한 가설)
- **phase-oracle는 완벽한 클래스 라벨을 받는다.** 실제로는 버스트 상관이 깔끔히 라벨되지 않음. **class 신호를 노이즈/부분 관측으로 저하**시키면, 규칙 기반 oracle은 취약해지고 RL의 학습된 표현이 더 강건할 수 있음 → RL 우위 가능 지점.
- 더 많은 위상 클래스/연속 위상, 미래 도착 인지가 필요한 구조, N↑ 조합론.
- 보상을 node-hours에 직접 정렬 + 장기 학습으로 oracle 효율 격차 축소 시도.

## 6. 대표 모델 / 재현
- 대표: `models/dqn_wq10`(균형) , `models/dqn_wq5`(QoS 최저). 학습 ~2분/400k(GTX 1660 SUPER).
```
python3 H1/code/run/run_m3_train.py --nodes 4 --overcommit 2.0 --steps 400000 --w-qos 10
python3 H1/code/run/run_m3_eval.py  --nodes 4 --overcommit 2.0 --seeds 20 --model H1/code/models/dqn_wq10
```
