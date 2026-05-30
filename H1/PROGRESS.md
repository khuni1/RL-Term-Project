# H1 진행 상황 (Progress) — Consolidation 가설

> 갱신: 2026-05-30. 가설 1(통합으로 idle 노드 전력 절감)의 설계→구현 추적.

## 문서 맵
- [01-hypothesis.md](./01-hypothesis.md) — 가설(H1-a/b), 환경 제약
- [02-experiment-design.md](./02-experiment-design.md) — 방법론·변수·지표·워크로드
- [03-code-plan.md](./03-code-plan.md) — 코드 구조·마일스톤
- [04-mdp-formulation.md](./04-mdp-formulation.md) — MDP 정식화(state/action/reward)
- [05-problem-definition-and-contribution.md](./05-problem-definition-and-contribution.md) — **선행 2편(DRS/RLKube) 대비 문제정의·기여**
- [REPORT.md](./REPORT.md) — 전체 종합 보고서(읽기 진입점)
- [M0~M3.5 findings] — 마일스톤별 결과
- [code/](./code/) — 구현 ([code/README.md](./code/README.md)) · 참조논문 `../Reference/`

## 마일스톤
| # | 내용 | 상태 |
|---|---|---|
| M0 | 전력 측정 PoC (RAPL + VM suspend) | ✅ 완료 |
| M1 | 전력 모델 캘리브레이션 + 활용률 수집 | ✅ 완료 |
| M2 | 시뮬레이터 + baseline(least/most) | ✅ 완료 ([M2-findings.md](./M2-findings.md)) |
| M3 | RL 학습(DQN) | ✅ 완료 ([M3-findings.md](./M3-findings.md)) |
| M3.5 | 불완전 위상 신호 하 RL 강건성 | ✅ 완료 ([M3.5-findings.md](./M3.5-findings.md)) — **RL 우위 지점 확보** |
| M4 | 실 클러스터 커스텀 스케줄러(+VM 증설 N확장) | ⬜ (계획만, 아래 §M4 계획) |
| M5 | 풀 평가 + 통계 분석 | ⬜ |

## M4 계획 (다음 단계, 기록용)
> 목적: 시뮬 결론(특히 M3 학습·M3.5 강건성)을 **실 클러스터에서 기능·node-hours로 검증**. 단 에너지 절감 정량은 여전히 model-based(단일 호스트 한계).
1. **노드 확장:** 호스트에 KVM VM 2대 신규 생성(worker03/04) → kubeadm join → **N=4 클러스터**. (시뮬의 N≥4 조건을 실물로)
2. **커스텀 스케줄러 배포:** [code/scheduler/](./code/) — python `kubernetes` client로 `schedulerName: rl-sched` Pod watch → `state_builder`(metrics-server/Prometheus) → `policy.infer()`(학습 모델 로드) → `V1Binding`. baseline(least/most/usage/phase)도 동일 인터페이스.
3. **워크로드 주입:** stress-ng/busybox 버스트 Pod로 anti-phase trace 재생(`workload/replay.py`), 또는 microservice-demo + 부하.
4. **측정:** node-hours(VM running 적분) + 노드 util(metrics) → E_model 산정 + 호스트 RAPL 보조. QoS(pending/throttle/p99).
5. **검증 포인트:** (a) 스케줄러가 의도대로 배치/통합하는가(기능), (b) 시뮬에서 본 정책 순위(usage>least/most, RL 강건성)가 실물에서도 재현되는가.
- 리스크: VM이 단일 물리 CPU 공유 → 에너지 실측 한계 그대로(M0). sim-to-real 격차 → 결론은 "기능·행동 재현" 범위로 한정.

## 핵심 결정 기록 (Decision Log)
1. **[D1] 평가 통화 피벗 (M0 결과):** 단일 물리 CPU 위 3-VM 환경에서 consolidation의 host wall-power 절감 ≈0(작업량 보존 + 공유 고정비용). → **주지표 = active node-hours(실측) + E_model(전력모델 산정)**. 실측 RAPL은 보조. 근거 [M0-findings.md](./M0-findings.md).
2. **[D2] 전력 모델:** 선형 `P(u)=P_idle+(P_max−P_idle)·u`. 호스트 캘리브레이션 `P_host(k)=43.64+8.32k, R²=0.994` → 형태 검증. 프리셋: host_grounded(43.64/60.28), generic_server(100/250), low_power(30/90)로 민감도. ([code/config/cluster.yaml](./code/config/cluster.yaml))
3. **[D3] 에너지 ≈ node-hours:** P_idle이 dynamic 지배 → 보상의 통제 가능부 = active 노드×시간. 보상과 주지표 정합.
4. **[D4] 워크로드 모델 = (a) 합성 분포 채택:** 실 trace 풀 다운로드 비현실적(Alibaba 98GB/Google 41GB~1TB, 소형 subset은 집계 util만). → 실 trace 통계로 grounding한 합성 생성기. (b) 실 trace 스트리밍 샘플링은 후속 확장.
5. **[D5] MDP v1 범위:** 배치 시점 결정만(라이브 마이그레이션·보류 행동 제외), N=2 고정 관측 벡터, Double/Dueling DQN+PER.
6. **[D6] overcommit = 핵심 독립변수 (M2):** request 기준 admission(overcommit=1)에서는 packing 정책이 node-hours 무관. consolidation 이득은 overcommit에서 발생하나, 정적 most는 request만 보고 overcommit→QoS 폭증. **RL 표적 = 실사용/피크 인지로 node-hours–QoS Pareto 개선.** 평가는 단일 스칼라 대신 **Pareto**로.
7. **[D7] 시나리오4(anti-phase)로 RL 표적 확보 + scale 의존 (M2.5+):** 시간가변 버스트+위상 클래스 주입. usage-greedy가 못 보는 상보 colocation을 위상 인지 정책이 잡음. **단 갭은 노드 수 의존**: N=2 +9.8%(작음), N=4 +17.3%, N=6 +18.9%. → **연구를 N≥4 시뮬레이션 중심으로**. ([M2.5-findings.md](./M2.5-findings.md) §7)
8. **[D8] 노드 확장 계획 (2026-05-30):** N 증가는 문제 없음. **순서: (1) 먼저 N≥4 시뮬레이션으로 RL 학습/검증(M3), (2) 이후 실제 호스트에 KVM VM을 신규 생성→클러스터 join 시켜 N 확장**, 실 클러스터에서 기능·node-hours 검증. 시뮬이 1차, 실 클러스터가 2차 확인.
9. **[D9] 환경 (2026-05-30):** pyenv-virtualenv **`rl_termproject` (Python 3.10.14)**, 프로젝트 루트 `.python-version`. torch=CUDA 12.4 빌드. GPU=**GTX 1660 SUPER 6GB**(Turing sm_75), driver 580/CUDA 13.0. nvidia-smi 문제(부팅 시 커널모듈 미로드) 해결: `/etc/modules-load.d/nvidia.conf`로 영구 자동로드.
10. **[D10] M3 결론 (RL 학습):** RL(DQN)이 **class feature만으로 anti-phase 상보 colocation을 학습** → usage-greedy 대비 QoS −17~22%로 **phase-oracle 수준 도달**(갭 92~118% 회복). 단 **완벽 라벨 하에선 node-hours +5~8%로 oracle에 근소 열세**. ([M3-findings.md](./M3-findings.md))
11. **[D11] M3.5 결론 (강건성 = RL 우위 지점):** 위상 라벨에 노이즈 P 주입(dynamics 불변). **P=0이면 oracle 약간 우세(930 vs 941)지만, P≥0.2이면 RL이 oracle을 명확히 역전**(QoS −8~9%): oracle은 틀린 라벨 맹신→no-info floor로 수렴, RL은 강건. **교차점 P≈0.1.** → **RL의 진짜 가치 = 불완전 신호 강건성.** 그림 `code/data/m35_robustness.png`. ([M3.5-findings.md](./M3.5-findings.md))

## 실측/산출 값 (재사용)
- dynamic slope ≈ **8.32 W/vCPU**, host idle ≈ **43.6 W** (AMD 5600, 3VM).
- 노드: worker01/02 각 2 vCPU·~3.9GiB, master는 taint로 스케줄 제외.
- 안전: VM suspend < 40s(NotReady grace). RAPL/virsh는 root, kubectl은 kubeconfig.

## 다음 액션 (M2)
- `sim/workload_gen.py` — (a) 합성 trace 생성기(도착/크기/수명/req↔usage, 버스트).
- `sim/cluster_env.py` — [04 MDP](./04-mdp-formulation.md) 구현(Gymnasium), 보상=전력모델 기반.
- `sim/baselines.py` — LeastAllocated/MostAllocated/Random.
- 검증: 동일 trace에서 `node-hours(C-PACK) < node-hours(C-SPREAD)` 재현(모델 안에서 통합 이득 확인).
