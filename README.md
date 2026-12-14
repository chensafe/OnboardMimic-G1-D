# OnboardMimic-G1-D

面向 Unitree **G1-D 旗舰版 U10 双臂**与 **BrainCo Revo2 触觉版双手**的 Linux 桌面遥操作和数据采集模块。它基于 OnboardMimic 增加独立的 `g1d` 工作站，不替换原 G1 服务、机型选择或既有 Lab v2.1 数据路径；G1-D 功能须显式启动，原有入口仍可照常使用。

> **验证边界：** 已完成软件测试、模拟输入回调测试和 MuJoCo 双臂闭环检查；没有连接 PICO 头显或 G1-D 真机做实机验收。因此这些结果不代表硬件已认证，也不能替代现场风险评估。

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

打开 <http://127.0.0.1:8769>。确认页面显示“模拟设备”且四路画面带有 `SIM` 标识，再按页面流程对齐手柄、启用模拟跟随并录制。仿真无需连接 PICO 或机器人；**模拟模式不接受 PICO A 键**。停止时先在页面停止跟随，再在终端按 `Ctrl+C`。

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

数据采集可独立于训练转换运行。导出需另外配置兼容的 UnifoLM-WLA、LeRobot v3、PyTorch、视频解码依赖及适配版 `xr-teleoperate`；完整路径和验证项见[详细指南](g1d/README.md)。失败样本会保留并标注，不应未经复核直接用于训练。

## 离线测试

在项目原测试环境运行完整回归：

```bash
PYTHON=python3 bash scripts/test.sh --all
```

G1-D 工作站环境的专项测试：

```bash
python -m unittest discover -s g1d/tests -v
python -m unittest -v tests.pico.test_controller_pose lab.tests.test_g1d_capture
```

最近一次 Ubuntu 22.04 x86_64 软件回归中，项目测试 **711 项通过**；OML 一致性检查、G1-D 专项 10 项、锁定版本 XRoboToolkit SDK 的模拟手柄回调检查及 MuJoCo 双臂闭环检查通过。SDK 回调与 MuJoCo 使用模拟数据，不是实机测试；MuJoCo 的参考手部模型也不等同于 BrainCo 手部动力学。

## 项目结构与许可

- `g1d/`：独立 G1-D 工作站模块、配置和专项测试。
- `onboardmimic/inputs/pico/`：PICO 输入接收与 SDK 适配；原有控制入口保留。
- `lab/`：任务记录、质量复核和数据导出。
- `g1d/README.md`：部署、配置、SDK 构建及仿真检查的详细说明。

目标仓库原有的根目录 [`LICENSE`](LICENSE)（Apache-2.0）已保留。导入的 OnboardMimic 双许可证声明另存于 [`licenses/UPSTREAM-ONBOARDMIMIC-LICENSE.txt`](licenses/UPSTREAM-ONBOARDMIMIC-LICENSE.txt) 以避免覆盖；它是保留的上游声明，不应据此推断仓库中每个组件、模型或依赖都采用相同条款。分发时请逐项核对对应许可证和第三方声明。
