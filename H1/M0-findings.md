# H1 / M0 측정 결과 및 방법론 함의 (Findings)

> 측정일 2026-05-30. 스크립트: [code/run/run_m0_poc.py](./code/run/run_m0_poc.py), [code/run/run_m0b_load.py](./code/run/run_m0b_load.py)

---

## 1. 측정 요약

### M0 (idle suspend)
| | package-0 |
|---|---|
| baseline (w2 running) | 42.97 W |
| w2 suspended | 41.92 W |
| 절감 | +1.05 W (+2.4%), 노이즈 수준 |

### M0-B (부하 하, 동일 작업량 2 vCPU-burn)
| 페이즈 | package-0 |
|---|---|
| baseline_idle | 44.0 W |
| SPREAD (w1=1 + w2=1) | 61.9 W |
| PACK_idle (w1=2, w2 idle) | 62.4 W |
| PACK_suspend (w1=2, w2 suspend) | 62.4 W |

- **H1 순효과 (SPREAD − PACK_suspend): −0.5 W (−0.8%)** — 부호 반대, 노이즈.
- 순수 suspend 효과: −0.06 W (≈0).
- 부하 1 vCPU당 dynamic ≈ +9 W (44→62W, 2 vCPU).

---

## 2. 핵심 결론

> **단일 물리 CPU 위 3-VM 테스트베드에서는 consolidation의 에너지 절감을 호스트 RAPL로 실측할 수 없다. 절감이 물리적으로 ≈0이기 때문이다.**

### 이유 (물리)
1. **Dynamic power는 총 작업량에 비례.** 같은 일을 1 VM에 몰든 2 VM에 나누든 같은 실리콘이 같은 일을 함 → consolidation은 작업량을 보존하므로 dynamic power 불변.
2. **Consolidation이 줄일 수 있는 건 "노드별 고정 idle 비용"뿐.** 그런데 서버 idle-power 문헌의 "idle 50~60%"는 **물리적으로 분리된 머신**(개별 PSU·팬·메모리·idle 실리콘)을 전제. **한 박스 안 VM들은 이 고정 비용을 공유** → suspend해도 반납할 물리 고정 비용이 거의 없음(측정 0.06W).

즉 H1을 동기화한 에너지 모델(per-server fixed idle cost)이 본 환경에 **존재하지 않음**. 셋업 버그가 아니라 구조적 한계.

### 일반화된 함의
- "물리 머신을 끄거나 idle 시켜 절감"을 전제하는 모든 가설(H1 consolidation 등)은 **단일 호스트 테스트베드의 wall-power 실측으로 검증 불가**.
- 동질 노드 + 공유 CPU라 H3(이기종 perf/Watt)도 실측 불가.

---

## 3. 방법론 피벗 (권장)

선행 RL 스케줄링 논문 대다수도 실제로 **물리 멀티서버 wall-power를 재지 않고**, 노드별 전력 모델로 에너지를 **산정(model-based)** 한다. 우리도 동일하게 간다.

### (A) 테스트베드의 역할 = 기능/행동 검증 + node-hours
- 커스텀 스케줄러가 Pod를 의도대로 배치/통합하는지(functional).
- **active node-hours = Σ(켜진 노드 × 시간)** 를 1차 측정 지표로. 이는 실 멀티서버 배포에서 에너지로 직결되는 깨끗한 proxy.
- 노드별 CPU 활용률(metrics-server)도 실측 → 전력 모델 입력.

### (B) 에너지 = 전력 모델로 산정 (멀티서버 가정)
표준 선형 모델:
```
P_node(u) = P_idle + (P_max − P_idle) · u        # u = CPU 활용률 [0,1]
E_total   = Σ_nodes ∫ P_node(u_n(t)) · active_n(t) dt
```
- `P_idle, P_max`는 문헌값 또는 실측 캘리브레이션(예: 본 호스트 측정으로 dynamic slope ≈9W/vCPU 확보, idle floor는 서버 사양 가정값 대입).
- 노드를 끄면 그 노드 항이 0 → consolidation 이득이 모델 안에서 발생.
- 시뮬레이터([sim/](./code/sim/))와 실 클러스터 평가가 **같은 전력 모델**을 공유.

### (C) 결론 보고 범위
- 에너지 절감은 **"전력 모델 기준 추정치"** 로 명시 보고 (실측 wall-power 아님).
- 실측으로 보이는 것: 스케줄링 행동, node-hours, QoS(지연/throttle/pending), 활용률.
- 외적 타당성 한계(소규모·동질·단일호스트)를 명시.

---

## 4. 그래서 H1을 어떻게 살릴 것인가

H1의 연구 질문 자체(= **RL이 정적 빈 패킹보다 더 안전하게/공격적으로 통합하여 node-hours를 더 줄이는가**)는 여전히 유효하고 의미 있다. 단 **평가 통화(currency)를 "실측 W" → "node-hours + 모델 기반 에너지"** 로 바꾼다.

- 1차 지표: **active node-hours**, SLA 위반율.
- 2차 지표: 전력 모델 산정 E_total, EDP.
- baseline 비교 `{LeastAllocated, MostAllocated, RL}`는 그대로.

→ [02-experiment-design.md](./02-experiment-design.md)의 종속변수에서 "RAPL E_total(주)"을 "node-hours(주) + 모델 기반 E_total(보조)"로 갱신 필요.

---

## 5. 재현/실행 메모
- 실행: `echo PW | sudo -S env KUBECONFIG=/home/gbhuni/.kube/config python3 H1/code/run/run_m0b_load.py`
- RAPL energy_uj는 root 전용, virsh도 root → sudo 필수. kubectl은 KUBECONFIG 지정.
- cpu-burner: busybox(노드 캐시) sh busy-loop, CPU limit 없음.
- 안전: suspend 구간 < ~40s(node NotReady 회피). 스크립트가 종료 시 resume + pod 정리 보장.
- 측정 후 클러스터 정상(전 노드 Ready, 잔여 pod 없음) 확인됨.
