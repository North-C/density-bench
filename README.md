# 编码轨迹离线回放：实验脚本与 ARM 机型 A 单实例数据

把编码智能体执行过的命令按原顺序重放，比较裸机、普通容器和 CubeSandbox 单沙箱完成相同工作所用的时间。本仓库保存实验脚本和一批可独立复算的数据，供性能工程师核对结论或复用检查方法。

测试机用代称表示：**ARM 机型 A** 为 2 路 ARM64 服务器，共 192 个物理核、384 个逻辑 CPU。

**现有结论**：在同一台 ARM 机型 A 上，不绑核，每实例限 2 CPU、4 GiB，每组正式回放 6 次。命令累计耗时的中位数，JDBC 任务从裸机 9.352 秒增至单沙箱 10.834 秒（+15.84%），OpenRefine 任务从 21.111 秒增至 23.344 秒（+10.58%）。结果只适用于这台机器和这两项任务，差值不等于虚拟化开销。睿频开关、硬件预取器和 RCU（Linux 内核的一种同步机制）在测试当时没有记录。完整说明见[结果](datasets/arm-a-java-quota-20261225/RESULTS.md)。

![同一 CPU 配额下三种环境的耗时](datasets/arm-a-java-quota-20261225/comparison.png)

## 内容

| 目录 | 内容 |
| --- | --- |
| [datasets/arm-a-java-quota-20261225](datasets/arm-a-java-quota-20261225/HOWTO.md) | 42 次回放、2,205 步的逐次与逐步记录，统计和绘图脚本，测量时使用的执行源码 |
| [experiment-checks](experiment-checks/) | 环境采集、开跑前预检、工作量检查三个脚本 |
| [runners/java-single](runners/java-single/README.md) | 两项 Java 任务的单实例执行器，用同一套脚本跑裸机、普通容器和单沙箱 |
| [runners/density-sandbox](runners/density-sandbox/README.md) | 沙箱并发回放的模板脚本、配置生成、验收工具和操作指南 |
| [perf-results/native55](perf-results/native55/README.md) | 55 项轨迹的裸机回放与校验源码，支持 1 至 384 槽，`kp/reference/` 为各项的参考退出码和补丁摘要 |

## 按场景选择测试套

| 场景 | 入口 | 当前状态 |
| --- | --- | --- |
| 单实例，裸机、普通容器或沙箱 | [runners/java-single](runners/java-single/README.md) | x86 机型 B 已真机验证，ARM 机型 A 尚未用这套脚本运行。只覆盖 JDBC 和 OpenRefine，不绑核，每实例限 2 CPU、4 GiB |
| 384 实例，裸机 | [perf-results/native55](perf-results/native55/README.md) | 能完整运行，但还没有通过严格校验的整轮成绩。绑核，准备脚本只支持 ARM64 |
| 384 实例，沙箱 | [runners/density-sandbox](runners/density-sandbox/README.md) | 能完整运行，但有命令超时，且不核对管道退出码和补丁 |

**384 实例的裸机与沙箱目前不能直接比较**：两边的 CPU 限制、计时和校验方式不同，要先统一。

## 复算数据

只需要 Python 3，不需要测试机：

```bash
cd datasets/arm-a-java-quota-20261225
sha256sum -c SHA256SUMS
python3 -B analyze.py
```

`analyze.py` 逐步核对退出码、补丁摘要、CPU 配额和采样，再重新生成全部统计表。重新绘图的命令和字段说明见 [HOWTO.md](datasets/arm-a-java-quota-20261225/HOWTO.md)。

## 记录测试环境

`env_snapshot.py` 只读采集机器身份摘要、内核、睿频开关、频率上下限、RCU、预取器和透明大页等设置，只依赖 Python 3 标准库。每批测试前后各运行一次，有缺项或前后不一致时返回 1，此时不应开跑或采信该批数据：

```bash
python3 -IB experiment-checks/env_snapshot.py --out before.json
# 运行测试
python3 -IB experiment-checks/env_snapshot.py --out after.json --against before.json
```

操作系统读不到的设置（例如部分机型的预取器）要在固件界面查看后，用 `--manual prefetch="Enabled，来源与查看时间"` 补上。

## 未包含的内容

- 55 项轨迹、镜像和离线依赖包没有收录，384 实例的两个入口都要另外准备这些输入。JDBC 和 OpenRefine 的轨迹、镜像和操作步骤见 [java-replay-bench](https://github.com/North-C/java-replay-bench)。
- 命令输出全文、平台日志和机器登录信息没有公开。
- 图表报告和演示文稿见 [materials 仓库的 Java 离线回放材料](https://github.com/North-C/materials/tree/main/ai_sandbox/cubesandbox/perf/reports/java-replay-offline-arm-a-x86-b-20261224)，沙箱并发回放的历史结果见[同仓库的 swe-replay-density](https://github.com/North-C/materials/tree/main/ai_sandbox/cubesandbox/benchmark/swe-replay-density/results)。
