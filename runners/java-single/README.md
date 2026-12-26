# Java 单实例回放执行器

用同一套脚本串行回放 JDBC #1838 和 OpenRefine #6161。每个项目分别在裸机、Docker runc 容器和 CubeSandbox 单沙箱中执行。每个实例用 4 GiB 内存，每 100 毫秒最多用 200 毫秒 CPU 时间。沿用父级允许的所有 CPU 和内存节点。每步内部时间由静态计时器用单调时钟测量，关闭模拟等待。

此目录供已准备好的 Linux 测试机使用。[历史数据集](../../datasets/arm-a-java-quota-20261225/HOWTO.md)里的执行器保持冻结，复算历史结果仍按数据集说明操作。

## 开跑前

脚本需要宿主 cgroup v1、384 个在线逻辑 CPU、ARM 机型 A 的 4 个或 x86 机型 B 的 8 个内存节点、Docker、CubeSandbox 本机服务及命令行工具、Python 3.11 和 CubeSandbox Python SDK 0.7.3。需获得独占时段及创建临时控制组的权限。只在受信任、隔离的测试机以 root 运行。继承的 CPU 配额已符合要求时，脚本只核验并记录“平台设置”。平台不限额时，脚本将该实例的整个虚拟机进程移入专用临时子组，记录“脚本设置”，核实每条线程后再回放。实例销毁时撤销子组。客体根据实际挂载的 cgroup v1 或 v2 控制器核验 CPU 和内存限制，缺项即停止。

仓库不提供完整运行环境。按以下清单另外准备输入。

- 在 `perf-results/native55/` 下放置已校准的 `suite/traces/`、`prep/configured/`、`bases/` 和互斥锁文件 `series.lock`、`fleet.lock`。ARM 机型 A 的参考取自冻结数据集，x86 机型 B 的已审核参考需另放在 `perf-results/native55/x86-b/reference/`。文件名使用轨迹标识加 `.json`。检查器按架构校验参考摘要。
- `JAVA_SETTINGS_BASE` 指向有 `images.csv` 和两份原始 `.replay.json` 的输入目录，镜像与沙箱模板必须已在本机准备好。`CUBE_VERSION_FILE` 指向本机发行版本文件，首行记录版本。先核实目标机身份，用 [env_snapshot.py](../../experiment-checks/env_snapshot.py) 保存本机核准的环境快照为此目录的 `preflight.json`。所有设置须有证据。
- 在此目录运行 `gcc -O2 -static -o meter meter.c`。运行时会在本目录产生原始日志和命令输出，只在本地保留。

## 三阶段执行

在本目录运行。先对两个项目执行第一行的准备检查，再对两个项目执行试跑与工作量检查。示例使用 JDBC，OpenRefine 将命令中的 `jdbc` 换成 `refine`。所有项目均通过前两阶段且人工核实构建输出后才执行正式阶段。每次都用新目录，任何一步失败立即停止。

```sh
python3 -B run.py check jdbc check-jdbc

python3 -B run.py trial jdbc trial-jdbc --preflight check-jdbc
python3 -B ../../experiment-checks/check_replay.py trial-jdbc/*-0

python3 -B run.py measure jdbc measure-jdbc --preflight check-jdbc
python3 -B ../../experiment-checks/check_replay.py measure-jdbc/*-[0-6]
```

每批开始和结束都核对快照。需监控已有 QEMU 进程时，给各次 `run.py` 加 `--qemu PID START_TICKS`，参数来自该进程的进程号和内核启动时间计数。连续三个一秒区间超过一个 CPU 时停止。客体挂钟与宿主的时差在回放前后各采一次，变化超过往返测量误差加 50 毫秒，或逐步挂钟与单调时钟的差值波动超过 50 毫秒，均判无效。只统计正式阶段序号 1 至 6 的合格回放，序号 0 是预热。
