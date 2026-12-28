# EwerTrace 技术展示（Showcase）

**简体中文** · [English](README.en.md) · [工具链设计](docs/architecture.md) · [诊断案例](docs/case-study.md)

**面向游戏开发的 Agent 自动化图形诊断框架** · MCP / Python / JSON-RPC / stdio

EwerTrace 用于**跨引擎实时特效迁移与还原验证**。它把反复采集、配对记录和检查缺帧的工作交给 Agent，帮助开发者定位同一段特效在两个渲染环境中表现不同的原因。

例如，迁移后的白色光环单独播放时很稳定，叠加另一层后却忽明忽暗。即使两边使用相同的模型、贴图和动画，坐标系、材质计算、透明排序和动画时序的差异仍可能改变最终画面。要区分这些原因，需要把同一播放时刻的画面、角色姿态与绘制记录对齐。

**[下载离线展示包](https://github.com/Evan-Fantasque/EwerTrace-Showcase/archive/refs/heads/main.zip)** · 解压后用浏览器打开 `index.html`，无需安装 Python 或配置密钥。

[Agent 源码](ewertrace/agent.py) · [MCP 服务端](ewertrace/server.py) · [回放导出](scripts/export_replay.py) · [MIT + NO CLAUDE 许可（MITNC-1.0）](LICENSE)

## 从排查任务到采集证据

在完整的采集环境中，开发者可以这样向 Agent 描述任务。

> 请排查光环迁移后出现的周期性闪烁。固定机位、随机种子和播放时刻，分别记录完整特效、单独的光环和两种透明绘制顺序。找出亮度开始反转的帧，检查此前的姿态与绘制记录。修复后，用相同条件复测。

在这次[白环闪烁排查](docs/case-study.md)中，连续六帧交替匹配两种绘制顺序。仅调整排序后，视角 A 的亮度反转峰值从 8.78 降至 0.26。这个判断依赖逐帧画面对照。EwerTrace 的职责是让排查人员知道哪些记录可以比较、哪些证据还需补采。

| 典型场景 | 要回答的工程问题 |
| --- | --- |
| 特效还原验证 | 同一播放时刻，粒子的位置、尺寸、旋转和存续时间是否一致？ |
| 动画同步验证 | 角色转身或挥动武器时，发射点是否跟随正确的骨骼与挂点？ |
| 渲染差异诊断 | 光环闪烁是否与透明排序有关？粒子接近地面时为何突然被截断？ |
| 自动化回归 | 固定机位与播放条件后，修复前后的偏差缩小了多少？ |
| Agent 自主调研 | 如何区分回执丢失与历史帧不足，决定重试、补采或停止？ |

### 公开版可以复现什么

这份脱敏展示保留了六个 MCP 工具和真实的跨进程通信。操作者指定历史帧数和采集预算，配套 Agent 按确定性策略选择窗口、核对事件记录与 GPU 清单，并决定是否补采。它使用合成录制器，运行时无需大模型。

原始场景、客户端接入和实机记录未公开。上面的排查任务说明完整工作流，视觉指标来自脱敏后的实测汇总。离线页回放其中的采集决策，Python 示例可重新执行这些决策。

## 60 秒看懂项目

解压后打开 `index.html`，右上角可切换中英文。回执丢失时需要重试同一请求，历史帧不足时则需要发起新采集。

1. 打开「回执丢失」，对照第 04、05 步的请求 ID。服务端收到了两次相同的启动请求，只创建了一份采集。
2. 点第 08 步。两次绘制都能对上姿态，历史帧却为零。看第 09 步为什么换了窗口和请求 ID。
3. 切换「自动补采」与「预算用尽」。面对同样的缺口，Agent 在一轮里继续采集，在另一轮里停止。

[![EwerTrace 离线回放，展示 Agent 如何复用请求 ID 取回回执](docs/preview.png)](https://github.com/Evan-Fantasque/EwerTrace-Showcase/archive/refs/heads/main.zip)

离线页展示 8 组运行中选取的 67 次 MCP 工具调用。用左右方向键逐步查看参数和返回字段。页面读取[脱敏后的回放数据](demo/cases.js)，下方的 Python 命令可重新运行 Agent。

## 效率提升在哪里

以前需要逐次选择采集窗口、等待结果、配对两份文件，再判断是否重采。现在一条命令就能跑完这段流程。遇到清单计数冲突、主体错配或录制器占用时，Agent 会停止并报告原因，排查人员可以直接查看失败的那一步。

**以需要触发前 4 帧的任务为例**，两种策略都先做短采集。按档位逐级尝试要依次请求 0、2、4 帧。Agent 从首轮结果得知还差 4 帧，直接跳过无法满足目标的 2 帧档。最终两种策略都取得 4 个历史帧，Agent **少采一次，采集次数减少 33.3%，MCP 工具调用从 15 次降至 11 次，减少 26.7%**。

下表每格依次列出 **采集次数 / 工具调用次数**。三个策略使用相同的合成输入和核验规则。

| 任务 | 逐档尝试 | Agent 按缺口选档 | 直接用最大窗口 |
| --- | ---: | ---: | ---: |
| 正常回放，目标 4 帧 | 3 / 15 | **2 / 11** | 1 / 7 |
| 正常回放，目标 2 帧 | 2 / 11 | 2 / 11 | 1 / 7 |
| 请求历史帧时少收 1 帧，目标 2 帧 | 3 / 15 | 3 / 15 | 1 / 7 |

当目标只有 2 帧时，按缺口选档和逐档尝试的调用次数相同。如果只追求最少调用，直接开最大窗口在三组任务里都只需 7 次工具调用。先做短采集的价值是先验证来源、计数和姿态是否可信，再决定是否扩大窗口。以上比较只统计操作次数，未测量实机耗时、GPU 开销或工时节省。

运行 `python -m scripts.compare_plans` 可复算全部九次采集流程。[对照脚本](scripts/compare_plans.py) · [计数口径](docs/architecture.md#采集效率的计数口径)

## 运行一次，看 Agent 如何决策

在仓库根目录使用 Python 3.12 或更高版本执行

```sh
python -m ewertrace.agent
```

Agent 启动独立的 MCP 服务进程，通过标准输入输出交换 JSON-RPC 消息。演示使用确定性策略和本地合成数据，只依赖 Python 标准库，无需模型密钥、游戏、显卡或网络。也可以[接入其他 MCP 宿主](docs/architecture.md#接入其他-mcp-宿主)。

默认任务要求保留触发前的两个完整帧，最多采集三次。运行时可以观察到以下决策。

| 工具返回的证据 | Agent 的下一步 |
| --- | --- |
| 录制器空闲，有三档采集窗口 | 先选最短的 `probe`，验证目标能否被捕获 |
| 录制器已接受任务，但回执丢失 | 用原请求 ID 和相同参数重试，取回已有回执 |
| 两次绘制均能对上同帧姿态，触发前却只有 0 帧 | 选择能覆盖前两帧的 `context`，发起新采集 |
| 第二轮验证通过，触发前已有 2 帧 | 达到目标，停止采集并输出 `VERIFIED` |

下面摘录默认运行的实际输出。**三次启动调用只产生两份采集**。`replayed=True` 表示服务端返回了第一次请求的回执。

```text
  arm_capture_job    delivery_uncertain           decision=retry with the same request ID
  arm                accepted                     profile=probe  replayed=True
  audit              contiguous_present_serials   prior=0  aligned=2  draws=2
  plan               insufficient_history         need=2  next_minimum=2
  arm                accepted                     profile=context  replayed=False
  audit              contiguous_present_serials   prior=2  aligned=2  draws=2
VERIFIED  goal_met  captures=2
```

## 工具链如何分工

```mermaid
flowchart LR
    A["Agent<br/>目标与采集预算"] -->|"MCP · stdio"| B["工具服务<br/>状态与任务目录"]
    B --> C["回放录制器"]
    C --> D["事件记录与 GPU 清单"]
    D --> E["身份核对与时序分析"]
    E -->|"实测覆盖范围"| A
    A --> F["通过或受阻<br/>保留决策记录"]
```

| 想了解什么 | 从哪里读起 |
| --- | --- |
| **MCP 接口**如何让不同宿主调用同一套工具 | [协议协商与消息处理](ewertrace/protocol.py) · [六个工具的参数定义](ewertrace/server.py) · [JavaScript SDK 互操作测试](scripts/sdk-smoke.mjs) |
| **Agent 自主执行**时如何选择窗口、重试和停止 | [决策策略与预算](ewertrace/agent.py) · [跨进程通信](ewertrace/client.py) |
| **工具链设计**如何让采集结果可独立复核 | [任务目录](ewertrace/catalog.py) · [记录配对](ewertrace/evidence.py) · [时序分析](ewertrace/timing.py) |
| 如何稳定复现异常 | [回放与故障模拟](ewertrace/replay.py) · [回归测试](tests/) |

想把工具交给其他 Agent 使用，可以查看[宿主配置与任务示例](docs/architecture.md#接入其他-mcp-宿主)。

## 改变条件，观察决策

在 `python -m ewertrace.agent` 后追加任意一组参数。

| 参数 | 预期行为 |
| --- | --- |
| `--scenario normal --prior 0` | 无需历史帧，首轮通过 |
| `--scenario recover` | 恢复丢失的回执，核验后扩大采集窗口，默认场景 |
| `--scenario shortfall` | 第二轮只取得一个历史帧，改用第三档窗口 |
| `--scenario shortfall --budget 2` | 同样缺帧，因两次采集预算用尽而停止 |
| `--scenario corrupt` | GPU 绘制计数不一致，停止 |
| `--scenario foreign` | 排除来自其他主体的姿态，覆盖不足时停止 |
| `--scenario stalled` | 连续三次轮询未完成，只取消自己发起的采集 |
| `--scenario busy` | 录制器已被占用，退出并保持其原有状态 |

通过时退出码为 `0`，受阻时为 `2`。`--json` 输出结构化决策记录，方便接入自动化流程。

## 保存记录并离线复核

```sh
python -m ewertrace.agent --scenario recover --save runs/first
```

每次保存都需要一个新目录。将下面的 `<capture-id>` 替换为上一步末尾 `Last capture` 后的 ID。

```sh
python -m ewertrace.audit runs/first <capture-id>
```

服务进程退出后，离线工具仍能读取事件记录与 GPU 清单。对照 `runs/first/run.json` 可以检查 Agent 当时看到的帧数和补采理由。

## 测试与公开范围

```sh
python -m unittest discover -s tests -v
python -m scripts.export_replay
python scripts/check_public.py
```

第一条命令运行回归测试。第二条重新执行 8 组场景并逐项核对离线页数据，第三条检查 Git 暂存区内的文件类型、路径和常见敏感信息。公开版保留了 EwerTrace 的 MCP 会话处理、任务目录和离线分析逻辑，使用合成录制器替代客户端接入层。详见[代码来源与公开范围](docs/architecture.md#代码来源与公开范围)。

## 许可

本展示采用 [MIT + NO CLAUDE 许可（MITNC-1.0）](LICENSE)，标识为 `LicenseRef-MITNC-1.0`。许可仅涵盖 Evan-Fantasque 独立拥有版权且有权按该协议授权的原创部分。第三方内容沿用各自的许可和限制。
