# Java 单实例回放执行器

用同一套脚本串行回放 JDBC #1838 和 OpenRefine #6161。每个项目分别在裸机、Docker runc 容器和 CubeSandbox 单沙箱中执行。每个实例用 4 GiB 内存，每 100 毫秒最多用 200 毫秒 CPU 时间。沿用父级允许的所有 CPU 和内存节点。每步内部时间由静态计时器用单调时钟测量，关闭模拟等待。

此目录供已准备好的 Linux 测试机使用。[历史数据集](../../datasets/arm-a-java-quota-20261225/HOWTO.md)里的执行器保持冻结，复算历史结果仍按数据集说明操作。

## 开跑前

脚本需要宿主 cgroup v1、384 个在线逻辑 CPU、ARM 机型 A 的 4 个或 x86 机型 B 的 8 个内存节点、Docker、CubeSandbox 本机服务及命令行工具、Python 3.11 和 CubeSandbox Python SDK 0.7.3。需获得独占时段及创建临时控制组的权限。只在受信任、隔离的测试机以 root 运行。继承的 CPU 配额已符合要求时，脚本只核验并记录“平台设置”。平台不限额时，脚本将该实例的整个虚拟机进程移入专用临时子组，记录“脚本设置”，核实每条线程后再回放。实例销毁时撤销子组。客体根据实际挂载的 cgroup v1 或 v2 控制器核验 CPU 和内存限制，缺项即停止。

本机还需 Git、支持静态链接的 GCC 和 GNU 工具。使用可信、路径简单且由操作者控制的完整 Git 工作区。镜像、模板和输入需预先准备好。x86 机型 B 已运行过整理前的执行代码。当前目录和分阶段检查只经过离线验证。ARM 机型 A 尚未用共用执行器做真机验证。

## 输入对应关系

以下路径相对仓库根目录。准备前先按[实验流程](../../docs/workflow.md)固定提交，建卡并完成目标机预检，保存 `$work/preflight.json`。保持相同的 `experiment` 和 `work` 变量。

- [负载配置](../../configs/java-single.json)定义两个项目的轨迹标识、目录、步数、Maven 步骤下限、编译产物和各架构的参考摘要。运行器和验收工具共用这份配置。
- [裸机工作目录](../density-native/README.md)下需有 `suite/traces/<轨迹标识>.json`、`prep/configured/<轨迹标识>.json`、`bases/<轨迹标识>/`。准备完成后，执行器在该工作目录创建或复用 `series.lock` 和 `fleet.lock`，与裸机并发回放互斥。
- ARM 机型 A 使用冻结数据集内的参考。x86 机型 B 另需 `runners/density-native/x86-b/reference/<轨迹标识>.json`，摘要必须与负载配置一致。仓库未提供 x86 机型 B 的完整输入或镜像准备脚本。
- 环境变量 `JAVA_SETTINGS_BASE` 指向本机输入目录，需有两份 `<轨迹标识>.replay.json` 和 `images.csv`。表中 `case` 对应配置的 `image_case`，`image` 为镜像摘要，`template_id` 为本机就绪的沙箱模板。将 `CUBE_VERSION_FILE` 设为平台版本文件的绝对路径，首行应为版本号。两个路径均使用绝对路径。
- 同名的精简轨迹与校准时使用的原始文件摘要不同，不能直接替换。请向数据提供方取得校准用的离线输入，原始文件的 SHA-256 应与 [JDBC 参考](../../datasets/arm-a-java-quota-20261225/raw/quota/jdbc/reference.json)或 [OpenRefine 参考](../../datasets/arm-a-java-quota-20261225/raw/quota/refine/reference.json)中的 `source_sha256` 一致。

### 按架构准备镜像

从仓库根目录运行下面的命令，列出本机对应的两份镜像引用。输出的三列依次为项目、`images.csv` 使用的项目名和带摘要的镜像地址。该命令只读配置，不连接镜像仓库。

```sh
python3 -B - <<'PYTHON'
import json, platform
from pathlib import Path
for case, spec in json.loads(Path("configs/java-single.json").read_text()).items():
    print(case, spec["image_case"], spec["images"][platform.machine()])
PYTHON
```

在获准联网的准备阶段，对每份引用执行 `docker pull "$IMAGE"`，其中 `IMAGE` 为第三列完整地址。离线部署时由输入提供方交付同摘要的镜像。确认本地镜像的 `RepoDigests` 含有对应摘要，使用同一镜像创建 2 vCPU、4 GiB 的沙箱模板，再把 `@` 后的 `sha256:…` 与实际模板 ID 写入 `images.csv`。模板 ID 只在目标平台有效。镜像就绪后仍需要上文列出的裸机工作区和校准输入。

## 按阶段运行

在测试机的仓库根目录执行。先审核代码，核实独占时段和上述输入。在以下各阶段，任一命令失败都应停下。保留失败目录，解决问题后用新实验名重新预检。

**1. 检查空实例。** 编译静态计时器，分别核实三种环境的资源限制、依赖、计时器和工作区。此阶段不执行轨迹。

```sh
gcc -O2 -static -o runners/java-single/meter runners/java-single/meter.c
python3 -B runners/java-single/run.py check jdbc "$experiment"
python3 -B runners/java-single/run.py check refine "$experiment"
```

**2. 试跑。** 两项空实例检查均通过后执行。每个环境回放一次。核对 JDBC 第 34 步构建成功，OpenRefine 第 41、42 步输出正常，确认编译产物、管道状态及补丁与参考一致。

```sh
python3 -B runners/java-single/run.py trial jdbc "$experiment"
python3 -B runners/java-single/run.py trial refine "$experiment"
```

**3. 正式测量。** 两项试跑都通过并完成复核后执行。每个项目各环境预热 1 次，再按三种环境的 6 种顺序各执行 1 轮。

```sh
python3 -B runners/java-single/run.py measure jdbc "$experiment"
python3 -B runners/java-single/run.py measure refine "$experiment"
```

在全部阶段为 `run.py` 追加 `--qemu PID START_TICKS` 可监控已确认的背景虚拟机。连续三个一秒区间占用超过一个 CPU 时停止。在实验目录创建 `STOP` 文件可请求停止。每批前后核对快照。客体挂钟偏移变化超过往返误差加 50 毫秒，或逐步挂钟与单调时钟差值波动超过 50 毫秒，均判无效。

## 复核与汇总

同一实验的各批记录位于 `$work/raw/<阶段>-<项目>/`。每批的 `plan.json` 保存 Git 提交、负载配置、输入摘要和实际参数。运行器会拒绝已跟踪文件有改动的工作区，并在复用前序记录时核对两个项目的版本、环境快照和背景监控参数。进入正式测量前还会复核两项试跑的逐步记录。每阶段对同一项目只写一次。清理与结束检查成功后才写 `verified.json`。

在相同提交下，从仓库根目录执行以下命令。无需连接平台或安装 SDK。异机复算时完整带走该实验目录，包括基线快照。

```sh
python3 -B runners/java-single/analyze.py "$experiment"
```

脚本重查工作量，用逐步记录核对每次命令累计秒数，再按已核实的记录值统计。序号 0 为预热，1 至 6 进入统计。`$work/results/summary.csv` 按项目和环境给出样本数、中位数及样本标准差。比较前仍需审阅实验卡、环境证据和异常记录。
