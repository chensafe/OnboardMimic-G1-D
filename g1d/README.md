# G1-D 双手柄桌面采集工作站

本模块在 Linux 工作站运行，目标硬件为 Unitree G1-D 旗舰版 U10 双臂、BrainCo Revo2 触觉版双手及 PICO 4 Ultra 原装双手柄。只在显式启动时加载，不改变原 G1 的服务、机型选择或 Lab v2.1 数据。默认示例使用模拟输入；实机仍需另行验收。

## 离线试用

在仓库根目录使用 Python 3.10 或更高版本。工作站复用仓库中的 OM 控制台，运行时保留根目录的 `PYTHONPATH`。Lab 和工作站各自安装，原有 Lab 用户无需安装 `g1d`。

```bash
python3 -m venv .venv-g1d
source .venv-g1d/bin/activate
python -m pip install . ./g1d
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
python -m g1d_station --config g1d/configs/simulate.json
```

打开 <http://127.0.0.1:8769>。确认界面显示“模拟设备”，四幅画面有 SIM 标识。依次点击“对齐双手柄”“启用跟随”，在 Lab 填写任务目标后开始数采。录制至少 30 帧后结束，选择“标记成功”或“标记失败并保留”。失败记录也保留原件。模拟模式无需 PICO，A 键按钮不可用。勾选同一任务的成功记录可以批量导出，需先配置下节的转换环境。

在模拟会话中点击“停止跟随”，再在终端按 Ctrl+C 退出。重新使用原部署入口即可回到原控制台，无需移动历史数据。若端口冲突，请复制示例，给 `port`、`lab_port` 选用两个不同的空闲端口。

## 数据和训练环境

模拟配置默认保存到 `~/onboardmimic-data/g1d-simulation`。模拟、真机、原 Lab 分别使用不同目录。第一次使用时选空目录，至少预留 2 GiB。四路 JPEG、批次快照和视频还会占用额外空间。

- `raw/<任务 ID>/episode_0000/` 存放 `manifest.json`、`data.json` 和 `colors/`。`color_0` 至 `color_3` 依次为头左、头右、左腕、右腕。采集目标为每路 640×480、30 Hz。相机时间为工作站接收时间，不能用它推断曝光同步。
- `quality/<任务 ID>/episode_0000.json` 记录任务结果、帧数、实际频率、回退来源和异常。异常中断后先在 `pending` 中复核，避免直接将残缺记录用于训练。
- `exports/<批次 ID>/` 存放编号映射 `mapping.json`、LeRobot v3.0 数据和桌面任务配置 `G1_DU10_BrainCo/<任务 ID>/tabletop.yaml`。转换日志在 `batches/`。每次导出新建批次，失败后保留原记录和旧批次。

### 如何读一帧示教

`data.json` 的 `info` 记录图像规格和来源，`text` 保存任务描述，`data` 按帧排列。每帧的 `colors` 指向相对路径，`states` 和 `actions` 各自包含供转换器读取的 `unifolm` 字段。

| 字段 | 含义 |
|---|---|
| `states` | 双臂关节反馈、双手各 6 路反馈和本体状态。模拟模式使用合成值。 |
| `actions` | 双臂逆解和手柄映射得到的目标。训练使用限速前的末端位姿和手指目标。 |
| `dispatched` | 硬件模式下记录该帧对应的限速后指令、序号和发送时间。判断机器人实际到达的位置还要查看反馈。模拟模式为 `null`。 |
| `tactiles` | 当前为 `null`，尚未采集 Revo2 触觉传感器数据。 |

### 批量导出与排查

把 [preview.json](configs/preview.json) 中的 `export` 对象复制到自己的模拟配置里，保持 `mode` 为 `simulate`。`python` 指向安装好 UnifoLM-WLA、LeRobot v3 数据支持、PyTorch 及视频解码依赖的独立 Python 解释器。`training` 指向含 `extensions/data/xr_to_lerobot.py` 的 UnifoLM-WLA 目录，`xr` 指向含 `g1d_unifolm_example/` 和 `assets/g1/` 的适配版 xr-teleoperate 目录。无需启动旧遥操程序。未配置 `export` 时仍可录制。

每批仅选择同一任务下 `status` 为 `success`、`issues` 为空且每条至少 30 帧的记录。可在模拟模式连续录三条，把第二条标记为失败，导出第一条和第三条。在新任务中，`mapping.json` 的 `indices` 应为 `[0, 2]`，`frames` 应与两条质量记录中的 `counts.frames` 一致。

若批次停在 `snapshot` 阶段并显示 `failed`，先看 `batches/<批次 ID>.json` 的 `error`。工作站会核对原始清单与质量记录，并检查帧数、会话、模拟来源和四路图像。发现差异时请保留原件，核对备份或重新采集。进入转换阶段后，外部工具的输出写入同名 `.log` 文件。

发布前会解码四路视频，检查字段、统计、索引和帧数，并用训练加载器读取 60 维状态和 30×54 动作窗口。训练使用头左及双腕，仅监督双臂和双手。底盘和升降若使用里程计或实测高度回退，会保留来源标记。移动导出目录后需更新 `tabletop.yaml` 内的绝对路径。

## PICO 双手柄

当前适配目标为 PICO 4 Ultra 原装双手柄，通过 XRoboToolkit 发送控制器位姿和按键数据。本模块的软件模拟与 SDK 回调测试不代表 PICO 4 Ultra、G1-D U10 和 Revo2 触觉版已完成实机联调。

G1-D 的 `preview` 和 `hardware` 会自动给原 OM 接收器加上 `--controllers-only`。只读取左右手柄，无需填写追踪器序列号或标定全身。原 G1 的接收方式不变。`simulate` 仍使用合成输入。

1. 在 Linux 工作站安装并启动 [XRoboToolkit PC Service](https://github.com/XR-Robotics/XRoboToolkit-PC-Service/releases) 的 x86_64 版本。仓库的 PICO 容器用于 ARM64 机器人，工作站无需运行它。
2. 在工作站虚拟环境安装带独立手柄时间戳的 Python SDK。若已有适配版，可直接执行下方最后一条命令检查接口。需要重建时，在仓库根目录执行以下命令，需要 Git、C++ 编译器和 Python 开发头文件。

```bash
sdk_dir=$(mktemp -d)
git clone https://github.com/XR-Robotics/XRoboToolkit-PC-Service-Pybind.git "$sdk_dir"
git -C "$sdk_dir" checkout --detach 8941e1dbbf4313fe83846f82984eaa8c992690bf
python onboardmimic/inputs/pico/patch_sdk.py "$sdk_dir/bindings/py_bindings.cpp"
python -m pip install --force-reinstall "$sdk_dir"
python -c 'import xrobotoolkit_sdk as sdk; from onboardmimic.inputs.pico.receiver import SDKReader; SDKReader(sdk, controllers_only=True); print("PICO SDK OK")'
```

3. 在 PICO 4 Ultra 上打开 [XRoboToolkit 客户端](https://github.com/XR-Robotics/XRoboToolkit-Unity-Client)，连接同一局域网下的 **Linux 工作站 IP**。开启 `Controller` 和 `Send`，`PICO Motion Tracker` 选 `None`；方案只使用左右手柄，不需要体感追踪器。若用 Lab 的 A 键录制，请关闭客户端的 `Switch w/ A Button`，避免按键暂停数据发送。
4. 先使用下方只读预览，分别检查左右手柄位姿、扳机和侧握。扳机控制同侧 Revo2 触觉版的拇指和中、无名、小指，侧握控制食指。触觉传感器数据尚未接入采集。任一手柄的数据超过 100 毫秒未更新或位姿无效，工作站会取消跟随。恢复后须重新对齐并手动启用。

## 现场只读检查

复制 [preview.json](configs/preview.json)，核对 `interface`、`pc2`、真机专用 `root` 及 `xr`。在工作站环境安装 `python -m pip install './g1d[robot]'`，另行准备匹配的 Unitree SDK2 Python、CycloneDDS 和 `logging_mp`。

只读模式 `preview` 不允许使能跟随。核对 PC2 双目 1280×480、双腕各 640×480 的 JPEG 流与左右映射，检查 G1-D U10 双臂关节顺序、BrainCo Revo2 触觉版型号与反馈、手柄坐标和方向。现场须验证唯一控制源、独立急停及机器人侧掉线处置，再由现场人员进行低速验收。网页停止跟随仅停止下发目标。录制开关只管理数据，不接管机器人。PICO 右手柄 A 键需显式开启，用于开始和结束录制，结束后仍需复核。

## 离线回归

在 OM 原测试环境执行 `PYTHON=python3 bash scripts/test.sh --all`。在上述工作站环境，从仓库根目录单独执行以下命令。两套测试均不需要接入真机。工作站专项会启动本地模拟服务，测试连续录制和复核，并检查导出前能否拦截截短的记录、错误会话及来源不一致的样本。实际转换与训练加载需另配上面的导出环境。

```bash
export PYTHONPATH="$PWD:$PWD/g1d/src:$PWD/lab/src${PYTHONPATH:+:$PYTHONPATH}"
python -m unittest discover -s g1d/tests -v
python -m unittest discover -s tests/pico -t . -v
python -m unittest -v lab.tests.test_g1d_capture
```

## 可选的 MuJoCo 双臂闭环检查

下面的测试从适配版 xr-teleoperate 读取控制模型，从独立的 G1-D URDF 读取动力学模型。请将两个路径改成本地实际位置。它只使用内存里的模拟输入和输出，无需 DDS、PICO 或显示器。

```bash
python -m pip install './g1d[robot]' 'mujoco>=3.2,<4'
python g1d/tests/mujoco_check.py \
  --xr "$HOME/xr_teleoperate-main" \
  --g1d-urdf "$HOME/urdf/unitree_ros/g1_d_description/g1_d.urdf"
```

脚本锁定双臂以外的关节，保留连杆惯量，按初始双腕位姿补偿两个模型的基座原点差。7 秒内执行 1,750 个控制周期，检查末端位置、姿态、回位误差、指令限速和关节范围。另测反馈滞后、追踪丢失、重新连接及不可达目标。通过条件为这条轨迹的位置误差小于 10 毫米、回位误差小于 2 毫米、姿态误差小于 2 度。仿真时间由求解器推进，不能用于推断工作站实时性能。

脚本用合成双手柄输入，手部只核对 BrainCo 双手共 12 路指令。当前参考 URDF 的手部结构与 BrainCo 不同，未模拟手指接触、物体抓取、碰撞、网络或驱动器延迟。网页的 `simulate` 仍用于独立检查采集和导出流程。
