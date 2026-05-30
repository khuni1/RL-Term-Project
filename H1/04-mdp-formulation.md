# H1 — MDP 정식화 (Consolidation Scheduling)

> 가설 [01](./01-hypothesis.md) · 설계 [02](./02-experiment-design.md) · 전력모델 [code/config/cluster.yaml](./code/config/cluster.yaml)
> 목적: RL이 **실측 사용량·시간 동특성·QoS**를 고려해 정적 빈 패킹보다 적은 node-hours로 통합하는가(H1-b)를 학습/평가할 수 있는 의사결정 문제로 정식화.

---

## 1. 문제 프레이밍

- **온라인 스케줄링:** Pod가 시간에 따라 도착. 에이전트는 **Pod 하나가 스케줄 큐 head에 올 때마다** 배치 노드를 1회 결정.
- **이벤트 구동 Semi-MDP:** 의사결정 시점 간 시간 간격 Δt는 가변(다음 Pod 도착 또는 Pod 완료 이벤트까지). 보상은 그 구간 동안 누적된 에너지/위반으로 정의 → **Semi-MDP(SMDP)**.
- **노드 전력 상태는 환경이 관리:** running Pod ≥1 인 노드는 active, 0인 노드가 `T_idle`초 지속되면 **suspend(전력항 0)**. 에이전트는 *배치만* 결정하고, consolidation은 "적은 노드에 몰아 나머지를 비움"의 결과로 창발.

기호:
- 스케줄 대상 노드 집합 `V = {v_1,…,v_N}` (본 환경 N=2: worker01, worker02). 노드 용량 `C^cpu, C^mem`.
- 도착 Pod 시퀀스 `p_1, p_2, …` (trace). 결정 단계 `k`에서 배치 대상 Pod `p_k`.

---

## 2. 상태 공간 (State) `s_k`

두 블록: **노드 상태(노드별)** + **들어온 Pod 특징** (+ 선택적 컨텍스트). 모두 [0,1] 정규화.

### 2.1 노드별 특징 (각 `v_i`, i=1..N)
| 기호 | 의미 | 정규화 | H1 역할 |
|---|---|---|---|
| `alloc^cpu_i` | request 기준 CPU 할당률 | Σreq_cpu / C^cpu | 정적 팩킹(MostAllocated)이 보는 값 |
| `util^cpu_i` | **실측 CPU 사용률** | actual / C^cpu | **H1-b(i): 실측 기준 통합의 핵심** |
| `alloc^mem_i` | request 기준 MEM 할당률 | Σreq_mem / C^mem | |
| `util^mem_i` | 실측 MEM 사용률 | actual / C^mem | OOM 위험 인지 |
| `npod_i` | 배치된 Pod 수 | npod / POD_CAP | |
| `active_i` | 전원 on(1)/suspend(0) | {0,1} | 노드 on/off 비용 인지 |
| `peak_i` (선택) | 최근 window 내 최대 util | [0,1] | **H1-b(ii): 동시 피크 회피** |

### 2.2 들어온 Pod `p_k` 특징
| 기호 | 의미 | 정규화 |
|---|---|---|
| `req^cpu_k` | CPU request | / C^cpu |
| `req^mem_k` | MEM request | / C^mem |
| `û^cpu_k` | **예상 실측 CPU 사용량** (request와 분리) | / C^cpu |
| `life_k` (선택) | 예상 수명(short job/long service) | / horizon |

> `û_k`는 request와 의도적으로 다르게 둔다(과대/과소 프로비저닝 모사). 예측 모델이 없으면 `û_k = req_k`로 두되, **H1-b(i)** 검증 시에는 실제 사용 프로파일을 부여.

### 2.3 (선택) 전역 컨텍스트
- 최근 도착률 `λ̂`, 큐 길이 `q`.

### 2.4 관측 벡터
```
o_k = [ {alloc^cpu_i, util^cpu_i, alloc^mem_i, util^mem_i, npod_i, active_i, peak_i}_{i=1..N},
        req^cpu_k, req^mem_k, û^cpu_k, life_k,
        (λ̂, q) ]
```
- 차원(본 환경, peak/life/context 포함): `N·7 + 4 + 2 = 2·7+6 = 20`.
- 최소 구성(peak/life/context 제외): `N·6 + 3 = 15`.

> **확장성 노트:** N에 선형인 고정 벡터는 노드 수가 늘면 차원이 커지고 순서 의존이 생긴다. 향후 **노드별 점수 회귀(Score-plugin 스타일)** = 각 노드 특징을 같은 네트워크에 통과시켜 점수화하면 N에 불변. H1(N=2)에선 고정 벡터로 충분.

---

## 3. 행동 공간 (Action) `a_k`

- **이산 선택:** `a_k ∈ {1,…,N}` — Pod `p_k`를 배치할 노드 index. (본 환경 |A|=2)
- **(선택) 보류 행동 `a=0`:** "지금 배치 안 하고 대기"(non-myopic). H1 1차에선 제외, 확장으로 둠.

### 3.1 행동 마스킹 (= kube-scheduler Filter 미러)
- request 기준 **수용 불가** 노드(잔여 alloc < req)는 마스킹 → 선택 불가.
- 모든 노드가 마스킹되면 Pod는 **pending** 상태로 큐 유지(§5 pending penalty).

### 3.2 전원 결합
- 비활성(`active_i=0`) 노드를 선택하면 **resume**(전원 on) 후 배치. resume은 에너지·지연 비용 수반(§4).
- 노드가 비면(`npod_i=0`) `T_idle` 후 자동 suspend(환경 규칙).

---

## 4. 보상 (Reward) `r_k`

결정 `k` 직후부터 다음 결정까지의 구간 `Δt_k` 동안:

```
r_k = -( w_E · ΔE_k  +  w_Q · QoS_k  +  w_P · Pend_k  +  w_S · Switch_k )  +  w_C · Done_k
```

### 4.1 에너지 항 `ΔE_k` (전력 모델, Joule)
```
ΔE_k = ∫_{Δt_k} Σ_{i} P_i(u_i(t))·active_i(t) dt ,   P_i(u)=P_idle+(P_max−P_idle)·u
```
- 캘리브레이션값(host_grounded): `P_idle=43.64W, P_max=60.28W` (per node). generic/low_power 프리셋으로 민감도.
- 통제 가능한 부분 ≈ **active 노드 수 × P_idle × Δt** (dynamic은 작업량에 고정) → 에너지 최소화 ≈ **node-hours 최소화**. 주지표와 정합.

### 4.2 QoS 위반 `QoS_k`
구간 내 노드별 과사용 페널티(통합의 부작용):
```
QoS_k = Σ_i [ relu(util^cpu_i − θ_cpu)  +  β·relu(util^mem_i − θ_mem) ]·Δt
```
- `θ_cpu`(예 0.9), `θ_mem`(예 0.85) 초과분에 비례. mem 초과는 OOM 위험이라 가중 `β`↑.
- (선택) CPU throttling/실측 지연을 직접 대입 가능.

### 4.3 Pending `Pend_k`
- 마스킹/만석으로 배치 못 한 Pod가 대기한 시간에 비례 페널티: `Pend_k = q_pending·Δt`.

### 4.4 스위칭 `Switch_k`
- suspend↔resume 전환 1회당 고정 페널티(잦은 토글 억제, resume 지연·에너지 모사).

### 4.5 완료 보너스 `Done_k`
- 구간 내 정상 완료 Pod 수(선택, 처리량 유도).

### 4.6 기본 가중치(초기값, 튜닝 대상)
`w_E` 는 ΔE를 노드 1대 idle·Δt로 나눠 정규화. `w_Q ≫ w_E`(위반이 절감을 압도하지 않게), `w_P, w_S`는 중간. → [03 가설4](../.claude/03-hypotheses-rl-energy-improvement.md)의 다목적 가중치 문제와 연결.

---

## 5. 전이 (Transition)

배치 `a_k` 후:
1. 노드 `a_k` 의 alloc(request) 갱신, Pod 실제 사용 프로파일 `û_k(t)` 시작.
2. (필요 시) `a_k` resume.
3. 시뮬 시간을 **다음 이벤트**(다음 도착 or 완료)까지 진행, 각 노드 `util_i(t)` 갱신, `ΔE_k`·`QoS_k` 누적.
4. 완료된 Pod는 자원 반납; 빈 노드는 `T_idle` 후 suspend.
5. 다음 Pod `p_{k+1}` 제시 → `s_{k+1}`.

확률성: 도착 간격·실제 사용 프로파일·수명의 분포(워크로드 생성기)에서 발생.

---

## 6. 에피소드 · 할인 · 목표

- **에피소드:** 고정 horizon의 워크로드 trace 1개(예: 가상 1시간). trace 소진 + 잔여 Pod 완료 시 종료.
- **할인 `γ`:** 에너지는 누적적·장기적 → `γ=0.99`(긴 지평).
- **목표:**
```
max_π  E[ Σ_k γ^k r_k ]   ⟺   min  (에너지/node-hours)  s.t.  QoS 위반 최소
```

---

## 7. Baseline 정책 (동일 형식)

| 정책 | 행동 규칙 (마스킹된 feasible 노드 중) |
|---|---|
| **C-SPREAD** (Least) | `argmax_i (1 − alloc^cpu_i)` — 가장 빈 노드. 분산 → 항상 N개 active |
| **C-PACK** (Most) | `argmax_i alloc^cpu_i` — 가장 찬 노드(**request** 기준). 정적 빈 패킹 |
| **C-RL** | `argmax_a Q_θ(s_k,a)` — 학습 정책. **util·peak·life** 까지 보고 통합 |
| (참고) Random | feasible 중 균등 무작위 |

> 세 정책 모두 동일한 "빈 노드 T_idle 후 suspend" 규칙을 공유 → C-PACK도 절전 이득을 받고, **RL 고유 이득(실측·시간 인지)만 분리**된다(02 설계 §2.1).

---

## 8. 본 테스트베드 구체 인스턴스 (N=2)

- `V={worker01, worker02}`, `C^cpu=2000m`, `C^mem≈3.9GiB`.
- `P_i: P_idle=43.64, P_max=60.28` (host_grounded).
- 행동: `{worker01, worker02}` (|A|=2) + 마스킹.
- 관측 차원: 15(최소)~20(확장).
- `T_idle`: suspend 전 대기(예 30s, <40s grace). `γ=0.99`.
- 알고리즘: **Double/Dueling DQN + PER** (작은 |A|에 적합). 학습은 시뮬레이터(M2), 평가는 시뮬+실클러스터(M4–M5).

---

## 9. 설계 근거 · 단순화 (명시)

- **Semi-MDP/가변 Δt**를 보상 적분으로 처리 → 에너지·위반이 "시간"에 정직하게 비례.
- **에너지 최소화 ≈ node-hours 최소화**(P_idle 지배) → 실측 가능한 주지표와 보상이 정합(M0 피벗과 일관).
- **단순화(1차 제외):** 라이브 마이그레이션(실행 중 재배치) 없음(배치 시점 결정만), 보류 행동 없음, 네트워크/데이터 지역성 미반영, mem은 페널티로만. → 후속 확장.
- **검증 포인트:** baseline 형식이 동일하므로, 같은 trace에서 `node-hours(C-RL) < node-hours(C-PACK) ≤ node-hours(C-SPREAD)` 이고 QoS 위반이 C-PACK 이하면 H1-b 지지.
