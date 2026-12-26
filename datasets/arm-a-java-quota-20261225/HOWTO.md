# ARM 机型 A 单实例回放数据复算

[结果说明](RESULTS.md) · [耗时对照图](comparison.png) · [差额拆解图](decomposition.png)

2026 年 12 月 25 日，供性能工程师在本地复核。数据包包含 JDBC #1838 与 OpenRefine #6161 的逐次、逐步记录和绘图脚本。复算不需要登录测试机。第一条命令只依赖 Python 标准库，第二条使用 Matplotlib，中文字体会影响图的排版。首次获取绘图库可能需要网络。

```bash
python3 -B analyze.py
uv run --no-project --with matplotlib python plot.py
```

## 数据和名称

| 数据字段 | 说明 |
|---|---|
| `policy=quota` | 按 cgroup 限制 CPU 时间，继承宿主允许的 CPU 与内存节点范围 |
| `native` | 裸机，共享宿主内核，在隔离根目录内运行镜像用户态 |
| `container` | 普通容器，由 Docker 使用 runc 运行，共享宿主内核 |
| `sandbox` | 单沙箱，由 CubeSandbox 运行独立的客体内核 |
| `jdbc`、`refine` | 分别为 JDBC 和 OpenRefine |
| `rep` | 0 表示预热，1–6 表示正式回放。每一轮包含三种环境各一次，串行执行 |
| `command_s` | 单次内部命令累计秒数，等于 `maven_s` 与 `other_s` 之和 |
| `java_s`、`short_s` | 将 Maven 之外的步骤分为直接执行 java 或 javac 的步骤和其他步骤 |
| `external_s` | 宿主发出首条命令到收到末条结果的时间，单位为秒，不含实例创建和销毁 |
| `lifecycle_s` | 此外还包括准备、校验、管理查询和清理，不用来衡量命令执行性能 |

## 查阅与复核

- [summary.csv](summary.csv) 按项目比较三种环境。每组只取 6 次正式结果。中位数、样本标准差、最小值和最大值分别对应 `median`、`sd`、`min`、`max`。相对增幅取两组未舍入中位数之比减 1。
- [runs.csv](runs.csv) 和 [steps.csv](steps.csv) 包含 42 次回放及 2,205 个步骤。[pairs.csv](pairs.csv) 使用同项目同轮次的差值。图 2 中每一项是先按轮相减再取均值，便于分项相加。[order_summary.csv](order_summary.csv) 按每轮执行位置分层，每个位置只有 2 个样本。
- [cpu.csv](cpu.csv) 汇总每条正式轨迹的宿主 cgroup 计数增量。`host_cpu_s` 来自 `cpuacct.usage` 增量，`throttled_pct` 按每条轨迹的 `nr_throttled` 增量除以 `nr_periods` 增量乘 100 计算。`throttled_s` 将 `throttled_time` 增量从纳秒换为秒。限流次数与执行周期的比值不能解读为等待时间占比。沙箱侧计的是宿主虚拟机进程组，无法单独分离客体 Java 进程。计数定义见 [Linux 6.6 CPU 带宽控制文档](https://docs.kernel.org/6.6/scheduler/sched-bwc.html)。
- [host.csv](host.csv) 记录回放期间的 CPU 掩码、内存节点、配额、负载和换页计数。[numa.csv](numa.csv) 记录宿主进程的内存策略与节点驻留页。未绑定 CPU 时，节点 0 仅是四个可用节点之一。驻留页数不能直接推算访问流量。
- 原始数据按 `raw/quota/项目/环境-序号` 存放。运行计划与输入摘要见 `plan.json`，校准退出状态及补丁摘要见 `reference.json`。复算包不包含命令输出全文、主机专用模板标识、镜像和依赖。随附执行源文件用于核对测试代码摘要。完整重跑依赖匹配的 ARM 机型 A 的拓扑、离线镜像、回放套件和本机沙箱平台。
