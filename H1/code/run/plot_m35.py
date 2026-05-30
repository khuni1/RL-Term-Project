#!/usr/bin/env python3
"""M3.5 강건성 곡선 그림 생성 (라벨 노이즈 vs QoS).

run_m3_eval 매칭 노이즈 결과(seeds=25, N=4)를 시각화.
"""
import os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

noise = [0.0, 0.2, 0.4, 0.6]
usage = [1152.9, 1152.9, 1152.9, 1152.9]      # 클래스 미사용(상수 floor)
oracle = [930.3, 1001.7, 1051.4, 1107.8]       # 규칙: 라벨 맹신 → 노이즈에 취약
rl = [941.2, 907.3, 963.7, 1086.5]             # 학습: 노이즈 하 강건

fig, ax = plt.subplots(figsize=(6.2, 4.3))
ax.plot(noise, usage, "k--", label="usage-greedy (no class info)", linewidth=1.5)
ax.plot(noise, oracle, "o-", color="#d1495b", label="phase-oracle (rule, trusts label)", linewidth=2)
ax.plot(noise, rl, "s-", color="#2e7d8c", label="RL (learned, trained@noise)", linewidth=2)
ax.axvline(0.1, color="gray", ls=":", alpha=0.5)
ax.annotate("crossover\n(rule→learning)", xy=(0.12, 970), fontsize=8, color="gray")
ax.set_xlabel("phase-label noise (P observed class wrong)")
ax.set_ylabel("QoS violation (lower = better)")
ax.set_title("M3.5 robustness: RL vs rule-based oracle under imperfect phase signal\n"
             "(N=4, overcommit=2.0, seeds=25)")
ax.legend(fontsize=8, loc="upper left")
ax.grid(alpha=0.3)
fig.tight_layout()
out = os.path.join(os.path.dirname(__file__), "..", "data", "m35_robustness.png")
fig.savefig(out, dpi=130)
print("saved", os.path.abspath(out))
