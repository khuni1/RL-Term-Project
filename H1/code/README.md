# H1 code — RL 에너지 인지 스케줄러 (Consolidation 가설)

상위 설계: [../01-hypothesis.md](../01-hypothesis.md) · [../02-experiment-design.md](../02-experiment-design.md) · [../03-code-plan.md](../03-code-plan.md) · [../M0-findings.md](../M0-findings.md)

> **에너지는 model-based 로 산정한다.** 단일 물리 CPU 위 3-VM 환경에서는 wall-power로 consolidation 이득을 검출할 수 없음이 M0에서 확인됨([M0-findings](../M0-findings.md)). 주지표 = **active node-hours(실측)** + **E_model(전력 모델 산정)**.

## 디렉토리
```
powermodel/   전력 측정·모델
  rapl_sampler.py      host RAPL(package/core) 전력 측정 (root 필요)
  vm_power.py          virsh suspend/resume (노드 on/off, root 필요)
  node_model.py        멀티서버 선형 전력 모델 P(u)=P_idle+(P_max-P_idle)*u, 에너지 적분
  metrics_collector.py kubectl top → 노드별 util 시계열 + active → E_model/node-hours
run/
  run_m0_poc.py        [M0] idle suspend의 RAPL 영향
  run_m0b_load.py      [M0] 부하 하 SPREAD vs PACK 비교
  run_m1_calibrate.py  [M1] 부하 sweep → 전력-부하 선형 적합(slope)
config/cluster.yaml    노드 목록 + 전력 모델 프리셋(host_grounded/generic/low_power)
data/                  calibration.json, 측정 시계열 산출물
sim/                   [M2 예정] Gym 시뮬레이터
```

## 사전 요건
- RAPL `energy_uj` 및 `virsh` 는 **root** 필요 → `sudo` 실행. `kubectl` 은 사용자 kubeconfig 사용.
- 부하 생성: busybox(노드 캐시) cpu busy-loop, 네임스페이스 `h1-bench`.
- 안전: VM suspend 구간 < `node_monitor_grace_s`(40s) — NotReady/eviction 회피. 스크립트가 종료 시 resume·pod 정리 보장.

## 재현 (완료된 마일스톤)

### M0 — 전력 측정 PoC (결론: wall-power로 검출 불가)
```bash
echo PW | sudo -S python3 run/run_m0_poc.py --node k8s-worker02 --measure 12 --settle 4 --repeat 2
echo PW | sudo -S env KUBECONFIG=$HOME/.kube/config \
    python3 run/run_m0b_load.py --measure 18 --settle 6 --repeat 2
```
결과: SPREAD vs PACK 전력차 ≈ -0.8%(노이즈). → 방법론 피벗.

### M1 — 전력 모델 캘리브레이션 (완료)
```bash
echo PW | sudo -S env KUBECONFIG=$HOME/.kube/config \
    python3 run/run_m1_calibrate.py --max-cpu 4 --measure 16 --settle 6
```
결과: `P_host(k)=43.64+8.32k`, R²=0.994 → slope **8.32 W/vCPU**, host idle **43.6W**.
→ `config/cluster.yaml`의 `host_grounded` 프리셋(p_idle=43.64, p_max=60.28)에 반영.

활용률 수집 + E_model 산정:
```bash
KUBECONFIG=$HOME/.kube/config python3 -m powermodel.metrics_collector \
    --duration 60 --interval 5 --out data/metrics.csv
```

## 다음 (M2)
`sim/cluster_env.py`(Gym) + `workload_gen.py` + baseline(least/most-allocated) →
시뮬에서 spread vs pack의 node-hours/E_model 차이 재현, 이후 M3(RL 학습).
