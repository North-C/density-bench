# 沙箱并发回放工具

在 CubeSandbox 中同时运行多个沙箱，每个沙箱回放一条编码轨迹，用于 384 个及其他并发数的测试。本目录负责创建模板、生成配置和验收结果，回放由外部项目 [agent_vm_bench](https://github.com/JackWeiw/agent_vm_bench) 的 `bench-core` 执行。

- [CUBESANDBOX.md](CUBESANDBOX.md)：依赖、文件用途和整体流程。
- [操作指南](docs/CUBESANDBOX_DENSITY_GUIDE.md)：从镜像、模板、单条回放到并发测试和清理的完整命令。运行 384 个沙箱时，在第 6 节设置 `N=384`。

## 当前能做什么，不能做什么

- **已有完整运行记录**：在 ARM 机型 A 上完成过 384、768、1,152 和 1,536 个沙箱的回放，每档都有命令超时，不能当作无退化的成绩。历史数据见 [materials 仓库](https://github.com/North-C/materials/tree/main/ai_sandbox/cubesandbox/benchmark/swe-replay-density/results)。
- **不能直接与裸机 384 槽比较**：`bench-core` 不记录管道各段的退出码，也不核对最终补丁，无法证明两边完成了相同的工作。裸机套件会核对这两项。两边的计时起点和 CPU 限制方式也不同。

## 准备依赖

以下内容不在本仓库中，放到本目录下，已被 `.gitignore` 排除。

1. 取得回放驱动。`93f978f` 是历史测试使用的兼容版本，换用其他版本后先重做单条回放。

   ```bash
   cd runners/density-sandbox
   export SUITE_ROOT="$PWD"
   git clone https://github.com/JackWeiw/agent_vm_bench.git agent_vm_bench
   git -C agent_vm_bench checkout --detach 93f978f7ec27d9bc519dca2efdc809ada09acbaa
   ```

2. 从数据提供者取得轨迹，放成 `swerebench-offline-replays-master/verified-135/manifest.csv` 和同级的 `replays/`。
3. 准备适配镜像。可用目标 registry 中已有的镜像，或单独取得的镜像归档，见操作指南第 2 节。

## 离线检查

单元测试模拟 Docker 和平台接口，不创建沙箱，需要先放好上面的 `manifest.csv`：

```bash
python3 -B -m unittest tests.test_build_template
```
