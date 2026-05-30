# 01. 기본 Kubernetes 스케줄러(kube-scheduler) 동작 원리

> 출처: Kubernetes 공식 문서
> - [Kubernetes Scheduler](https://kubernetes.io/docs/concepts/scheduling-eviction/kube-scheduler/)
> - [Scheduling Framework](https://kubernetes.io/docs/concepts/scheduling-eviction/scheduling-framework/)
> - [Scheduler Configuration](https://kubernetes.io/docs/reference/scheduling/config/)

---

## 1. 개요

`kube-scheduler`는 Kubernetes 컨트롤 플레인의 핵심 구성요소로, **아직 노드가 할당되지 않은(unscheduled) Pod**를 감시(watch)하다가, 각 Pod를 실행할 **최적의 노드(Node)** 를 찾아 배치(binding)하는 역할을 한다.

- 입력: 스케줄링 대기 중인 Pod (`spec.nodeName`이 비어 있는 Pod)
- 출력: Pod ↔ Node 바인딩 결정 (API Server에 통보)
- 실제 컨테이너 실행은 해당 노드의 **kubelet**이 담당한다. 스케줄러는 "어디서 실행할지"만 결정한다.

스케줄링 결정에서 고려하는 요소:
- 개별/집합적 **리소스 요구량** (CPU, Memory, ephemeral storage 등)
- **하드웨어 / 소프트웨어 / 정책** 제약 (NodeSelector, Taints/Tolerations 등)
- **Affinity / Anti-affinity** (Pod↔Node, Pod↔Pod)
- **데이터 지역성(data locality)**
- **워크로드 간 간섭(inter-workload interference)**
- 노드 가용성 및 용량

---

## 2. 2단계 스케줄링 프로세스

kube-scheduler는 노드를 **2단계 연산**으로 선택한다.

### (1) Filtering (필터링)
- Pod를 실행 **가능한 노드 집합(feasible nodes)** 을 찾는 단계.
- Pod의 요구 조건을 만족하지 못하는 노드를 제거한다.
  - 예: `PodFitsResources` — 노드에 충분한 가용 리소스가 있는지 검사.
- 결과는 적합 노드 리스트. **비어 있을 수도 있음** → 이 경우 Pod는 unschedulable 상태로 대기.

### (2) Scoring (스코어링)
- 필터를 통과한 feasible 노드들에 **점수(score)** 를 매겨 순위를 정한다.
- 활성화된 스코어링 규칙(plugin)에 따라 각 노드에 정수 점수 부여 (정의된 min~max 범위).
- **가장 높은 점수**의 노드를 선택.
- 동점이면 **무작위(random)** 로 하나 선택.

### (3) Binding (바인딩)
- 선택된 노드를 API Server에 통보. 이후 kubelet이 실제로 Pod를 실행.

---

## 3. 스케줄링 프레임워크 (Scheduling Framework)

Kubernetes 1.19부터 스케줄러는 **플러그인 엔진**으로 동작한다. 스케줄링 파이프라인의 각 단계가 **확장 지점(extension point)** 으로 노출되어, 운영자가 플러그인을 교체/추가/대체할 수 있다.

전체 흐름은 **Scheduling Cycle**(노드 선택, 직렬 실행)과 **Binding Cycle**(결정 적용, 동시 실행 가능)으로 나뉜다. 두 사이클이 합쳐 하나의 **scheduling context**를 이룬다.

### 3.1 Scheduling Cycle (직렬 실행)

| 순서 | 확장 지점 | 설명 |
|---|---|---|
| 1 | **PreEnqueue** | Pod가 내부 active queue에 들어가기 전 사전 처리. 모든 플러그인이 `Success`를 반환해야 큐 진입, 아니면 unschedulable 리스트로. |
| 2 | **QueueSort** | 스케줄링 큐 내 Pod 정렬. `Less(Pod1, Pod2)` 함수 제공. **단 하나의 플러그인만** 활성화 가능. |
| 3 | **PreFilter** | 필터링 전 Pod 정보 사전 처리 및 클러스터/Pod 조건 점검. 에러 시 사이클 중단. |
| 4 | **Filter** | 노드 적합성 평가. 노드별로 순서대로 호출, 한 플러그인이 infeasible 판정 시 나머지 스킵. **노드들은 병렬 평가**. |
| 5 | **PostFilter** | **feasible 노드가 하나도 없을 때만** 호출. Pod를 스케줄 가능하게 만드는 시도(예: **preemption/선점**). |
| 6 | **PreScore** | 스코어링 전 사전 작업, Score 플러그인이 공유할 상태 생성. 에러 시 사이클 중단. |
| 7 | **Score** | 필터 통과 노드에 점수 부여. 노드별 호출, 정의된 min/max 범위 내 점수. |
| 8 | **NormalizeScore** | 점수 보정/정규화. 플러그인당 사이클당 1회 호출 (예: 최고점 기준으로 `NodeScoreMax`로 스케일). |

### 3.2 Binding Cycle (동시 실행 가능)

| 순서 | 확장 지점 | 설명 |
|---|---|---|
| 9 | **Reserve** | 바인딩 전, Pod에 리소스가 예약/해제됨을 플러그인에 알림. `Reserve()` 실패 시 사이클 중단, `Unreserve()`는 역순 호출(멱등성 필요). **레이스 컨디션 방지**. |
| 10 | **Permit** | 스케줄링 사이클 끝에서 바인딩을 **승인(Approve) / 거부(Deny) / 대기(Wait, timeout)**. Wait 타임아웃 시 deny로 처리. |
| 11 | **PreBind** | 바인딩 전 필요 작업 수행 (예: 볼륨 프로비저닝/마운트). 에러 시 Pod 거부 후 큐로 반환. |
| 12 | **Bind** | 실제 Pod↔Node 바인딩 수행. 한 플러그인이 처리하면 나머지 스킵. 모든 PreBind 완료 후에만 호출. |
| 13 | **PostBind** | 바인딩 성공 후 정보성/정리 작업. 바인딩 사이클의 끝. |

---

## 4. 기본 스코어링 플러그인 (에너지 관점에서 중요)

기본 스케줄러가 제공하는 주요 Score 플러그인 중, 자원/배치 전략에 직접 영향을 주는 것들:

- **NodeResourcesFit**
  - `LeastAllocated` (기본): 가장 적게 할당된 노드에 높은 점수 → **부하 분산(spreading)** 경향.
  - `MostAllocated`: 가장 많이 할당된 노드에 높은 점수 → **빈 패킹(bin-packing)/통합(consolidation)** 경향. **에너지 효율에 유리할 수 있음**.
  - `RequestedToCapacityRatio`: 리소스별 가중치로 활용률-점수 곡선을 커스텀.
- **NodeResourcesBalancedAllocation**: 노드 내 CPU/Memory 사용 균형을 선호.
- **ImageLocality**: 이미 이미지를 가진 노드 선호 (네트워크/시작 지연 절감).
- **InterPodAffinity / PodTopologySpread / NodeAffinity / TaintToleration**: 배치 제약/선호 반영.

> **핵심 한계점 (RL 동기와 직결):** 기본 스케줄러는 **즉시적(greedy)이고 정적인 가중합** 기반이다. 각 Pod를 도착 순서대로 독립적으로 평가하며, **미래 워크로드/장기적 에너지 비용을 고려하지 않는다.** 가중치는 사람이 수동 튜닝해야 하고, 워크로드 패턴 변화에 적응(adaptation)하지 못한다.

---

## 5. 설정 방식

1. **Scheduling Policies** (레거시): Predicates(필터) + Priorities(스코어) 설정.
2. **Scheduling Profiles** (현재 권장): KubeSchedulerConfiguration으로 단계별 **Plugin** 활성/비활성/가중치 설정. 여러 프로파일을 동시에 운영 가능(`schedulerName`으로 구분).

커스텀 스케줄러 통합 방법:
- 기본 스케줄러를 **out-of-tree 플러그인**으로 확장 (Scheduling Framework 사용 — 권장).
- 별도 **2nd 스케줄러** 배포 후 Pod의 `schedulerName` 지정.
- **Scheduler Extender** (HTTP webhook) — 구식, 오버헤드 큼.

> RL 스케줄러는 보통 **Score 단계의 out-of-tree 플러그인**으로 통합되거나(예: RLKube), 별도 스케줄러로 배포된다.

---

## 6. 요약 다이어그램

```
[Unscheduled Pod]
      |
      v
 PreEnqueue → QueueSort (큐 정렬)
      |
      v
  ┌─────────── Scheduling Cycle (직렬) ───────────┐
  PreFilter → Filter → [feasible nodes] → PostFilter(선점)
      → PreScore → Score → NormalizeScore
      → [최고점 노드 선택]
  └──────────────────────────────────────────────┘
      |
      v
  ┌─────────── Binding Cycle (동시 가능) ──────────┐
  Reserve → Permit → PreBind → Bind → PostBind
  └──────────────────────────────────────────────┘
      |
      v
 [kubelet이 노드에서 Pod 실행]
```
