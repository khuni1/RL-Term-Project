# 04. 현재 실험 환경 (Current Environment)

> 수집일: 2026-05-30. 단일 물리 호스트 위에 KVM/QEMU 가상머신 3대로 구성된 Kubernetes 클러스터.

---

## 1. 물리 호스트 (Bare-metal Host)

| 항목 | 값 |
|---|---|
| 호스트명 | `gbhuni-System-Product-Name` |
| OS | Ubuntu 22.04.4 LTS (Jammy) |
| 커널 | 6.8.0-111-generic |
| CPU | **AMD Ryzen 5 5600** 6-Core / 12-Thread (1 socket, 6 core, 2 thread/core) |
| 가상화 | AMD-V (하드웨어 가상화 지원) |
| 메모리 | 31 GiB (사용 ~16Gi, 가용 ~14Gi) |
| 스왑 | 2.0 GiB |
| 전력 측정 | **Intel-RAPL powercap 사용 가능** (`/sys/class/powercap/intel-rapl:0`, domain=`package-0`) — AMD Ryzen이 RAPL 인터페이스를 powercap으로 노출. **패키지 단위 에너지(µJ) 측정 가능** |

> ⚠️ RAPL은 **호스트(물리 CPU 패키지) 전체** 전력만 측정한다. VM/노드/Pod 단위 분해는 RAPL만으로는 불가 → Pod 단위 전력은 별도 추정 모델(Kepler 등) 또는 CPU 사용률 비례 배분이 필요.

## 2. 가상화 계층 (Hypervisor)

| 항목 | 값 |
|---|---|
| 하이퍼바이저 | **KVM / QEMU** (`qemu-system-x86_64`) |
| 관리 | **libvirt** (virsh, 단 현재 사용자 권한으론 목록 조회에 sudo 필요) |
| 가상 네트워크 | libvirt NAT 브리지 **`virbr0` (192.168.100.1/24)** |
| VM 인터페이스 | `vnet0`, `vnet1`, `vnet2` (각 VM ↔ virbr0) |
| 게스트 VM | `k8s-master`, `k8s-worker01`, `k8s-worker02` (각각 별도 qemu 프로세스) |

```
┌──────────────────────────────────────────────────────────┐
│  Host: AMD Ryzen 5 5600 (12 vCPU), 31GiB, Ubuntu 22.04    │
│  RAPL(package-0) → 호스트 전체 전력 측정 가능              │
│                                                            │
│   ┌─ QEMU/KVM ─ virbr0 (192.168.100.0/24) NAT ─┐          │
│   │                                              │          │
│   │  [k8s-master]   [k8s-worker01] [k8s-worker02]│          │
│   │   .100.10        .100.11        .100.12      │          │
│   │   2 vCPU/4GiB    2 vCPU/4GiB    2 vCPU/4GiB  │          │
│   └──────────────────────────────────────────────┘          │
└──────────────────────────────────────────────────────────┘
```

## 3. Kubernetes 클러스터

- **버전:** v1.29.15 (kubeadm 추정), 컨테이너 런타임 **containerd 2.2.1**
- **CNI:** **Cilium** (eBPF 기반 — `cilium-test-*` 네임스페이스 존재)
- **클러스터 나이:** ~148일
- **기본 스케줄러:** `kube-scheduler-k8s-master` (control-plane에 정적 Pod로 1개 실행) → **아직 기본 kube-scheduler만 사용 중**

### 노드 목록

| NAME | ROLE | INTERNAL-IP | VERSION | OS | KERNEL | RUNTIME |
|---|---|---|---|---|---|---|
| **k8s-master** | control-plane | 192.168.100.10 | v1.29.15 | Ubuntu 22.04.5 | 5.15.0-177 | containerd 2.2.1 |
| **k8s-worker01** | worker | 192.168.100.11 | v1.29.15 | Ubuntu 22.04.5 | 5.15.0-176 | containerd 2.2.1 |
| **k8s-worker02** | worker | 192.168.100.12 | v1.29.15 | Ubuntu 22.04.5 | 5.15.0-177 | containerd 2.2.1 |

### 노드 리소스 용량 (동질적/homogeneous)

| NAME | CPU(cap) | MEM(cap) | POD(cap) | CPU(alloc) | MEM(alloc) |
|---|---|---|---|---|---|
| k8s-master | 2 | ~3.8 GiB | 110 | 2 | 3903296Ki |
| k8s-worker01 | 2 | ~3.8 GiB | 110 | 2 | 3903296Ki |
| k8s-worker02 | 2 | ~3.8 GiB | 110 | 2 | 3903304Ki |

> 모든 노드가 **2 vCPU / ~4 GiB로 동일(homogeneous)**, arch=amd64. → [03 문서](./03-hypotheses-rl-energy-improvement.md) **가설 3(이기종 perf/Watt 인지)** 은 이 환경에선 직접 검증 불가. **가설 1(consolidation)** 검증에 적합한 구성.

### 현재 부하 (조사 시점, kubectl top)

| NODE | CPU | CPU% | MEM | MEM% |
|---|---|---|---|---|
| k8s-master | 70m | 3% | 2078Mi | 54% |
| k8s-worker01 | 42m | 2% | 1851Mi | 48% |
| k8s-worker02 | 83m | 4% | 2332Mi | 61% |

> CPU는 거의 idle, 메모리는 절반 정도 사용. → RL 실험 시 **워크로드를 인위적으로 주입**해야 의미 있는 스케줄링 결정 공간이 생김.

### 기존 워크로드 (참고)

`metrics-server`, `kubernetes-dashboard`가 설치되어 있어 **메트릭 수집 기반은 갖춰짐**. 추가로 데모/테스트 워크로드 존재:
- `microservice-demo`: **Google Online Boutique** 추정 마이크로서비스 (frontend, cartservice, checkoutservice, adservice, emailservice, currencyservice 등) — **현실적 다중 Pod 벤치마크**로 활용 가능.
- `cilium-test-1`, `cilium-test-ccnp*`: Cilium 연결성 테스트.
- `k8s-demo`: echo 서버.

---

## 4. 이 환경이 프로젝트에 주는 함의

**가능한 것:**
- 기본 kube-scheduler vs RL 스케줄러 **A/B 비교** (별도 `schedulerName` 또는 Score 플러그인 교체).
- **호스트 RAPL로 클러스터 전체 전력 측정** → consolidation 효과를 물리 전력으로 검증 가능 (가설 1).
- `microservice-demo`로 **현실적 워크로드 트레이스** 확보.
- metrics-server로 노드/Pod CPU·MEM 상태 수집 → RL state 구성.

**제약 / 주의:**
- 노드가 **동질적**이라 perf/Watt 이기종 가설(가설 3)은 검증 불가. (필요 시 VM별 vCPU/주파수 차등으로 인위적 이기종성 부여 고려)
- VM은 **단일 물리 CPU를 공유** → VM 간 전력이 물리적으로 독립되지 않음. "노드를 끈다"는 절전 효과는 **VM 종료 시 호스트 RAPL 감소**로 근사 측정해야 함.
- 노드 3개·각 2 vCPU로 **규모가 작음** → action space는 작아 학습엔 유리하나, 일반화 주장엔 한계.
- RAPL은 호스트 단위 → **Pod 단위 전력은 Kepler 설치 또는 CPU사용률 비례 배분 모델** 필요. (Kepler 미설치 상태)
- libvirt 조작에 **sudo 권한 필요**.

**다음 단계 후보:**
1. Kepler 설치하여 Pod 단위 전력 추정 추가 (선택).
2. 부하 생성기(load generator) 또는 `microservice-demo` 부하 스크립트로 스케줄링 결정 공간 확보.
3. RL 실험용 별도 `schedulerName` 스케줄러 스캐폴딩.
