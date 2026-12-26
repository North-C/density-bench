"""Run after analyze.py with uv run --no-project --with matplotlib python plot.py."""
import csv
import math
import statistics as stats
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
with (ROOT / "runs.csv").open(encoding="utf-8", newline="") as f:
    rows = list(csv.DictReader(f))

projects = {"jdbc": "JDBC #1838", "refine": "OpenRefine #6161"}
included = sorted({r["policy"] for r in rows})
if included != ["quota"] or {r["case"] for r in rows} != set(projects):
    raise ValueError("需要两个项目仅用 cgroup 配额的合格记录")
metrics = {"command_s": "内部命令累计", "external_s": "外部回放", "maven_s": "Maven", "other_s": "其余步骤"}
arms = [
    ("native", "裸机", "#0072B2", "", "o"),
    ("container", "普通容器", "#009E73", "..", "^"),
    ("sandbox", "单沙箱", "#D55E00", "//", "s"),
]
samples, titles = {}, {}
for case, project in projects.items():
    project_rows = [r for r in rows if r["case"] == case]
    (revision, count, _, _), = {(r["head"], r["steps"], r["patch_sha256"], r["artifact_sha256"])
                                for r in project_rows}
    titles[case] = f"{project}    ·    {count} 步    ·    源码提交 {revision[:7]}"
    for policy in included:
        for env, *_ in arms:
            runs = sorted((r for r in project_rows if r["policy"] == policy and r["environment"] == env),
                          key=lambda r: int(r["rep"]))
            if ([int(r["rep"]) for r in runs] != list(range(7))
                    or [r["phase"] for r in runs] != ["warmup"] + ["measure"] * 6
                    or any(r["valid"] != "True" or r["storage"] != "tmpfs" for r in runs)):
                raise ValueError(f"{policy}/{case}/{env} 需要 1 次合格预热和 6 次合格正式回放")
            for metric in metrics:
                values = [float(r[metric]) for r in runs[1:]]
                if not all(math.isfinite(v) and v > 0 for v in values):
                    raise ValueError(f"{policy}/{case}/{env} 的 {metric} 耗时无效")
                samples[case, metric, policy, env] = values

plt.rcParams.update({
    "font.family": ["PingFang SC", "DejaVu Sans"],
    "text.color": "#15354b", "axes.labelcolor": "#37556a",
    "font.size": 11, "axes.unicode_minus": False,
})
nrows = 2
height = 10.8
fig, axes = plt.subplots(nrows, 2, figsize=(15.6, height))
fig.subplots_adjust(left=.072, right=.978, bottom=1.94 / height, top=1 - 2.26 / height,
                    wspace=.185, hspace=.64)
changes = {"container": [], "sandbox": []}
for col, case in enumerate(projects):
    names = dict(metrics)
    names["maven_s"], names["other_s"] = (("Maven 第 34 步", "其余 55 步") if case == "jdbc"
                                           else ("Maven 第 41、42 步", "其余 47 步"))
    panels = [("整条轨迹的两种计时方式", [("command_s", "quota", names["command_s"]),
                                           ("external_s", "quota", names["external_s"])]),
              ("内部命令累计的分项耗时", [("maven_s", "quota", names["maven_s"]),
                                           ("other_s", "quota", names["other_s"])])]
    for row, (heading, panel) in enumerate(panels):
        ax = axes[row, col]
        ceiling, ticks = 0, []
        for i, (metric, policy, name) in enumerate(panel):
            medians = {}
            for j, (env, desc, color, hatch, marker) in enumerate(arms):
                values = samples[case, metric, policy, env]
                median = medians[env] = stats.median(values)
                sd = stats.stdev(values)
                x = i + (j - 1) * .285
                ax.bar(x, median, width=.26, color=color, edgecolor="white", hatch=hatch,
                       label=desc if i == 0 and row == col == 0 else None, yerr=sd, capsize=3,
                       error_kw=dict(lw=1.2, ecolor="#152f41"))
                ax.scatter([x + dx for dx in (-.102, -.063, -.025, .025, .063, .102)], values,
                           marker=marker, s=18, facecolor="white", edgecolor="#15354b", lw=.85, zorder=4)
                top = max(max(values), median + sd)
                ceiling = max(ceiling, top)
                ax.annotate(f"{median:.3f}\n± {sd:.3f}", (x, top), xytext=(0, 5), textcoords="offset points",
                            ha="center", va="bottom", weight=600, size=9.6)
            pct = {env: 100 * (medians[env] / medians["native"] - 1) for env in changes}
            extra = 100 * (medians["sandbox"] / medians["container"] - 1)
            ticks.append(f"{name}\n相对裸机    容器 {pct['container']:+.2f}%    沙箱 {pct['sandbox']:+.2f}%"
                         f"\n沙箱相对容器 {extra:+.2f}%")
            if metric == "command_s":
                for env in changes:
                    changes[env].append(pct[env])
        ax.set_title(heading, size=11.4, pad=9, color="#365870")
        ax.set(xlim=(-.49, 1.49), ylim=(0, ceiling * 1.35), ylabel="每次回放耗时（秒）")
        ax.set_xticks(range(2), ticks, linespacing=1.45)
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#d9e5eb", lw=.85)
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.tick_params(length=0, pad=7, colors="#365870", labelsize=10)
    bounds = axes[0, col].get_position()
    fig.text((bounds.x0 + bounds.x1) / 2, 1 - 1.72 / height, titles[case], ha="center", size=13.3, weight=600)


def span(env):
    values = changes[env]
    return f"{min(values):+.2f}% 至 {max(values):+.2f}%"


fig.text(.035, 1 - .41 / height, "图 1    两项 Java 回放的内部耗时中位数相对裸机的变化"
         f"       普通容器 {span('container')}       单沙箱 {span('sandbox')}", weight=600, size=16)
scope = "不绑核、不限内存节点"
fig.text(.035, 1 - .79 / height, f"ARM 机型 A   /   {scope}   /   每实例配额 2 CPU、4 GiB 内存   /   "
         "tmpfs、离线、无模拟等待   /   每组预热 1 次，正式回放 6 次，三种环境的六种顺序各用一次",
         color="#456174", size=10.5)
fig.legend(loc="center left", bbox_to_anchor=(.025, 1 - 1.15 / height), ncol=3, frameon=False, columnspacing=1.25)
fig.text(.295, 1 - 1.2 / height, "柱顶标注中位数 ± 样本标准差，误差线表示 ±1 个样本标准差，点为各次实测值。"
         "百分比按两组中位数之比计算。", color="#456174", size=10.3)
fig.text(.035, .67 / height, "内部耗时逐步累加命令执行时间。外部回放从宿主发出首条命令计至收完末条结果，"
         "包含调用和传输时间，不含准备和清理。", color="#466277", size=10.3)
fig.text(.035, .31 / height, "各图纵轴刻度独立。Maven 和其余步骤分别取中位数，两者之和未必等于内部耗时中位数。"
         "每组仅 6 次，结果只描述图中配置和轨迹。", color="#466277", size=10.3)
fig.savefig(ROOT / "comparison.png", dpi=155, facecolor="white")
plt.close(fig)

# Within a round, differences add exactly. Group medians do not have that property.
def plot_breakdown():
    with (ROOT / "pairs.csv").open(encoding="utf-8", newline="") as f:
        pairs = [r for r in csv.DictReader(f) if r["baseline"] == "native" and r["compared"] == "sandbox"]
    stages = [("maven_s", "Maven"), ("java_s", "其他 Java"), ("short_s", "其余命令"),
              ("command_s", "内部合计"), ("external_minus_internal_s", "计时区间外"),
              ("external_s", "外部合计")]
    fig, axes = plt.subplots(1, 2, figsize=(15.2, 6.35), squeeze=False)
    fig.subplots_adjust(left=.075, right=.98, bottom=.25, top=.69, wspace=.16)
    for col, case in enumerate(projects):
        ceiling, floor = 0, 0
        for line, policy in enumerate(included):
            ax = axes[line, col]
            records = [r for r in pairs if r["case"] == case and r["policy"] == policy]
            if len(records) != 6:
                raise ValueError("每档应有六对裸机、单沙箱回放")
            running = 0
            for x, (field, label) in enumerate(stages):
                values = [1000 * float(r["delta_" + field]) for r in records]
                gap = stats.mean(values)
                total = field in ("command_s", "external_s")
                if total and not math.isclose(running, gap, abs_tol=.00001):
                    raise ValueError("分项之和与总差异不符")
                sd = stats.stdev(values) if total else 0
                bottom = 0 if total else running
                end = bottom + gap
                if x:
                    ax.plot([x - .65, x - .35], [running] * 2, ls=":", lw=1.3, color="#668395")
                color = "#154865" if total else ("#D55E00" if gap > 0 else "#009E73")
                if field == "external_minus_internal_s":
                    color = "#8064A2"
                ax.bar(x, gap, bottom=bottom, color=color, width=.7, edgecolor="white",
                       hatch=None if total else "//" if field == "external_minus_internal_s" else "..",
                       yerr=sd if total else None, capsize=4, error_kw=dict(lw=1.3, ecolor="#132f43"))
                ax.annotate(f"{gap:+.1f}", (x, max(bottom, end + sd)), xytext=(0, 6),
                            textcoords="offset points", ha="center", weight=600, size=10.3)
                running = end
                ceiling = max(ceiling, end + sd, bottom)
                floor = min(floor, end - sd, bottom)
            ax.set_xticks(range(len(stages)), [name for _, name in stages])
            ax.set_ylabel("单沙箱减裸机（毫秒）", size=10.5)
            ax.tick_params(axis="both", length=0, pad=7, labelsize=10, colors="#365870")
            ax.set_axisbelow(True)
            ax.axhline(0, color="#abc2ce", lw=1)
            ax.grid(axis="y", color="#d9e5eb", lw=.8)
            for spine in ax.spines.values():
                spine.set_visible(False)
        axes[0, col].set_ylim(floor * 1.2, ceiling * 1.18)
        b = axes[0, col].get_position()
        fig.text((b.x0 + b.x1) / 2, .79, titles[case], weight=600, ha="center", size=13)
        base_share = sum(samples[case, "maven_s", "quota", "native"]) / sum(samples[case, "command_s", "quota", "native"])
        gap_share = sum(float(r['delta_maven_s']) for r in records) / sum(float(r['delta_command_s']) for r in records)
        fig.text((b.x0+b.x1)/2, .743, f"Maven 占裸机内部耗时 {base_share:.1%}，占内部平均差额 {gap_share:.1%}",
                 ha="center", size=10.6, color="#365870")
    main = all(stats.mean(float(r["delta_maven_s"]) for r in pairs if r["case"] == case and r["policy"] == policy)
               > .5 * stats.mean(float(r["delta_command_s"]) for r in pairs if r["case"] == case and r["policy"] == policy) > 0
               for case in projects for policy in included)
    headline = ("单沙箱相对裸机的额外耗时主要集中在 Maven 步骤" if main
                else "不绑核时单沙箱与裸机回放的分项耗时差异")
    fig.text( .035, .925, "图 2    " + headline, weight=600, size=16)
    fig.text(.035, .862, "ARM 机型 A   /   不绑核、不限内存节点   /   配额 2 CPU、4 GiB   /   tmpfs、离线、无模拟等待   /   "
             "每组预热 1 次，正式 6 轮。每轮用单沙箱时间减去裸机时间，再对六轮差值取均值。", size=10.6, color="#456174")
    fig.text(.035, .117, "正值表示单沙箱更慢。合计按未舍入数据计算，显示值相加可能有尾差。其他 Java 包含直接执行 java、javac 的步骤。"
             "两根合计柱的误差线表示同轮差值的样本标准差。", size=10.6, color="#456174")
    fig.text(.035, .052, "计时区间外 = 沙箱（外部减内部）减去裸机（外部减内部），含下发和回传差异。"
             "左右两列刻度不同。分项取均值便于相加，图 1 取中位数。", size=10.6, color="#456174")
    fig.savefig(ROOT / "decomposition.png", dpi=155, facecolor="white")
    plt.close(fig)

plot_breakdown()
