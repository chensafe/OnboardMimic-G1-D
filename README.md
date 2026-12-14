# OnboardMimic-G1-D

[![离线测试](https://github.com/chensafe/OnboardMimic-G1-D/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/chensafe/OnboardMimic-G1-D/actions/workflows/tests.yml?query=branch%3Amain)

OnboardMimic-G1-D 是面向 Unitree **G1-D 旗舰版 U10 双臂**与 **BrainCo Revo2 触觉版双手**的 Linux 遥操作与示教数据采集工作站。[引用本项目](#引用)

**上游项目** [https://github.com/LambdaHumanoid/OnboardMimic](https://github.com/LambdaHumanoid/OnboardMimic)

> **验证边界：** 已完成软件测试、模拟输入回调测试和 MuJoCo 双臂闭环检查；没有连接 PICO 头显或 G1-D 真机做实机验收。因此这些结果不代表硬件已认证，也不能替代现场风险评估。

## 与上游项目的关系

本项目基于 LambdaHumanoid 的 [OnboardMimic](https://github.com/LambdaHumanoid/OnboardMimic) 独立开发和维护。上游提供面向 G1 的板载部署工具、OM 控制台、PICO 输入接收器和 OnboardMimic Lab 录制与回放功能。

本仓库复用上游控制台、PICO 接收器和 Lab 任务流程，在独立的 [`g1d/`](g1d/) 模块中实现双手柄到 G1-D 双臂和 Revo2 双手的控制映射，并扩展 Lab，支持四路图像采集、示教质量复核和 LeRobot v3.0 导出。G1-D 工作站需单独启动，原 G1 服务、机型选择和 Lab v2.1 数据路径保持不变。

## 适配目标

- **机器人：** Unitree G1-D 旗舰版 U10，双臂；末端为 BrainCo Revo2 触觉版灵巧手。
- **工作站：** Linux x86_64；已回归环境为 Ubuntu 22.04。
- **VR 输入：** PICO 4 Ultra 通过 XRoboToolkit PC Service 使用原装左右手柄。G1-D 模式只接收控制器数据，不需要 Motion Tracker、追踪器序列号或全身标定。软件模拟和 SDK 回调检查不等于 PICO 4 Ultra 与机器人已通过实机联调；仍须按下文只读流程检查接口并现场验收。
- **采集与导出：** OnboardMimic Lab 任务流程；原始多相机数据、质量记录及可选 LeRobot v3.0 导出。

## 仿真快速开始

在仓库根目录使用 Python 3.10 或更高版本：

```bash
python3 -m venv .venv-g1d
source .venv-g1d/bin/activate
python -m pip install . ./g1d
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
python -m g1d_station --config g1d/configs/simulate.json
```

打开 <http://127.0.0.1:8769>。模拟模式使用合成输入和四路测试图，无需连接 PICO 或机器人。请用网页按钮录制，PICO A 键在此模式下不可用。

1. 确认页面显示“模拟设备”，四幅画面都有 `SIM` 标识。点击“对齐双手柄”，再点击“启用跟随”。
2. 在 Lab 填写任务目标，开始录制。等页面显示至少 30 帧后结束录制，点击“标记成功”。
3. 在下方记录列表检查帧数和实际频率。结束试用时先点击“停止跟随”，再在终端按 `Ctrl+C`。

若要测试双臂运动和跟踪误差，请单独运行 [MuJoCo 闭环检查](g1d/README.md#可选的-mujoco-双臂闭环检查)。

## PICO 双手柄与真机准备

当前适配目标为 PICO 4 Ultra 原装双手柄。本模块实现的是 XRoboToolkit 控制器数据接口；软件模拟通过不代表 PICO 4 Ultra 与 G1-D 已完成实机联调。G1-D 的 `preview` 和 `hardware` 配置会为原 PICO 接收器启用 `--controllers-only`，不改变原 G1 的接收方式。PICO 客户端与 Linux 工作站应在同一局域网，并将控制器数据发送到工作站。

- 安装并运行 XRoboToolkit PC Service 的 x86_64 版本；工作站不需要运行给 ARM64 机器人使用的 PICO 容器。
- PICO 4 Ultra 客户端开启 `Controller` 和 `Send`，将 `PICO Motion Tracker` 设为 `None`（本方案只用双手柄，不依赖体感追踪器）。如通过 A 键录制，关闭客户端的 `Switch w/ A Button`。
- 先启动 `preview` 做只读检查，确认左右手柄位姿、扳机、侧握、相机映射和机器人反馈，再由现场人员决定是否进入低速验收。任一手柄数据超过 100 ms 未更新或位姿无效时会取消跟随；恢复后需要重新对齐并手动启用。
- 扳机映射到同侧 Revo2 触觉版的拇指及中、无名、小指；侧握映射到食指。右手柄 A 键录制为显式可选项。当前数据集不读取或保存 Revo2 触觉传感器值（原始记录中的 `tactiles` 为 `null`）。

SDK 锁定版本、构建步骤、配置项和只读检查说明见 [G1-D 工作站详细指南](g1d/README.md)。不要在未核对机器人型号、控制源、急停和现场网络前直接启动硬件跟随。网页“停止跟随”只停止本模块下发目标，不是机器人急停。

## 数据存储

仿真示例默认写入 `~/onboardmimic-data/g1d-simulation`。真机、仿真和原 Lab 使用彼此独立的数据目录；首次运行建议使用空目录并预留至少 2 GiB，视频会增加空间占用。

- `raw/<任务 ID>/episode_0000/`：`data.json` 和 `colors/` 下的四路图像（头左、头右、左腕、右腕）。相机时间是工作站接收时间，不能据此推断曝光同步。
- `quality/<任务 ID>/episode_0000.json`：任务结果、帧数、频率、回退来源及异常。异常中断记录应先在 `pending` 中复核。
- `exports/<批次 ID>/`：批次映射 `mapping.json`、LeRobot v3.0 数据和 `G1_DU10_BrainCo/<任务 ID>/tabletop.yaml`；转换日志保存在 `batches/`。

**只录制时无需安装训练环境。** 批量导出时，请勾选同一任务中已标记成功、无质量异常且每条至少 30 帧的记录。失败样本仍保留原件。导出器会在转换前核对复核记录、原始清单、帧数、会话和模拟来源。[工作站指南](g1d/README.md#数据和训练环境)介绍了动作标签、转换环境和失败排查方法。

## 离线测试

在已安装[离线测试依赖](.github/workflows/tests.yml)的 Linux 环境运行原项目和 Lab 回归。

```bash
PYTHON=python3 bash scripts/test.sh --all
```

在上面的工作站虚拟环境中，从仓库根目录运行 G1-D 专项和 PICO、Lab 相关用例。使用源码路径可以直接测试本地修改。

```bash
export PYTHONPATH="$PWD:$PWD/g1d/src:$PWD/lab/src${PYTHONPATH:+:$PYTHONPATH}"
python -m unittest discover -s g1d/tests -v
python -m unittest discover -s tests/pico -t . -v
python -m unittest -v lab.tests.test_g1d_capture
```

GitHub Actions 在 Python 3.8 和 3.10 上运行原项目与 Lab 回归、浏览器脚本和原生组件测试。Python 3.10 还运行 G1-D 工作站专项，覆盖双手柄、四路图像、连续录制及导出前校验。MuJoCo 和外部训练加载器需要额外模型或依赖，单独在本地验证。

## 引用

如果你在研究中使用了 G1-D 工作站或其采集与导出流程，请引用本版本。可通过 GitHub 的 **Cite this repository** 获取基于 [`CITATION.cff`](CITATION.cff) 生成的 APA 或 BibTeX 引文。

> **Jiahui Chen**, Yiming Jiang, & Yilun Chen. (2026). *OnboardMimic-G1-D: A VR Teleoperation and Demonstration Data Collection Platform for Unitree G1-D* [Computer software]. <https://github.com/chensafe/OnboardMimic-G1-D>

如果你也使用了上游的板载部署工具，请同时引用 [OnboardMimic 原项目](https://github.com/LambdaHumanoid/OnboardMimic/blob/main/CITATION.cff)。使用具体控制器或预训练模型时，请按各自作者的说明引用。

> Yiming Jiang, Yilun Chen, & codex. *OnboardMimic: an onboard S0 platform for humanoid robots* [Computer software]. <https://github.com/LambdaHumanoid/OnboardMimic>

## 项目结构与许可

- `g1d/`：独立 G1-D 工作站模块、配置和专项测试。
- `onboardmimic/inputs/pico/`：PICO 输入接收与 SDK 适配；原有控制入口保留。
- `lab/`：任务记录、质量复核和数据导出。
- `g1d/README.md`：部署、配置、SDK 构建及仿真检查的详细说明。

目标仓库原有的根目录 [`LICENSE`](LICENSE)（Apache-2.0）已保留。导入的 OnboardMimic 双许可证声明另存于 [`licenses/UPSTREAM-ONBOARDMIMIC-LICENSE.txt`](licenses/UPSTREAM-ONBOARDMIMIC-LICENSE.txt) 以避免覆盖；它是保留的上游声明，不应据此推断仓库中每个组件、模型或依赖都采用相同条款。分发时请逐项核对对应许可证和第三方声明。
