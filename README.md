# 堰径 Linkweir

用浏览器预演有向骨干网的检修窗口，核对每段受影响的业务、选路和线路余量，并把结果作为可复算证据交给下一班。

## 运行

需要 Python 3.11 或更高版本。无需安装第三方包或配置外部服务。

```sh
python3 -m linkweir
```

浏览器打开 `http://127.0.0.1:8873`。默认载入合成的鹭峡网络。使用 `--port` 更改端口，使用 `--store` 指向显式的持久化目录。默认目录为 `.linkweir-vault/`。服务仅监听 IPv4 回环地址。

1. 在「观察时轴」选择时间段，在「业务承载」中选择需求并查看逐跳线路。使用「维护前」与「预演」观察同一段的变化。
2. 点击「编辑草案」调整限额与时间，或在 `bindings` 中为一个需求指定连续、无环的线路 ID 序列，点击「运行预演」。固定路径可以在结构检查通过后因实际余量或时延而被阻断。
3. 点击「封存预演」生成带摘要的完整证据。在「证据档案」中回看、下载或复算。回看使用档案内的数据，恢复编辑可以从「拓扑版本」打开当前拓扑。
4. 在「拓扑版本」上传 `examples/strait.json` 中 `snapshot` 对象对应的 JSON 文件。也可打开此前导入的版本或对比该版本与当前拓扑。

## 数据与规则

`examples/strait.json` 给出 `snapshot` 和 `plan` 的完整例子。每条线路仅承载所声明的方向。时刻为观察时轴的整数分钟，使用半开区间，观察期上限为 10,080 分钟。需求上限时延为端到端毫秒，线路和需求的速率均为 Mbps。多个维护同时限额时取最小值。相同优先级的需求按 ID 排序。路径按总时延、跳数、线路 ID 序列排序。当前策略按优先顺序逐项签发，不求整组需求的最大可承载量。线路余量显示当段最终占用，业务详情显示该业务获准时的余量。

`examples/carrier-north.txt` 和 `examples/carrier-east.txt` 是独立的线路交接原始材料，保留供人工核对的方向、CIR 单位、台内别名和待定线路。原始材料没有直接进入默认拓扑计算。

| 入口 | 输入或结果 |
| --- | --- |
| `GET /api/example` | 示例拓扑和草案 |
| `POST /api/topologies` | 提交拓扑对象并返回 ID 和归一化内容 |
| `GET /api/topologies[/<id>]` | 枚举拓扑 ID 或返回指定拓扑 |
| `GET /api/revisions/<left>/<right>` | 站点、线路及需求的版本差异 |
| `POST /api/draft` | 验证并归一化 `{snapshot_id, plan}` |
| `POST /api/rehearse` | 使用同一个请求结构重放观察期 |
| `POST /api/archive` | 重放并封存同一个请求，返回记录与结果摘要 |
| `GET /api/archive[/<id>]` | 枚举档案 ID 或读回完整档案 |
| `GET /api/archive/<id>/download` | 下载归档 JSON |
| `GET /api/archive/<id>/verify` | 按归档输入重算并校验摘要 |
| `GET /api/probes/example` | 合成探针笔记 `examples/probe-notes.json` |
| `POST /api/probes/calibrate` | 校准 `{notes, snapshot?, plan?, refine?}`，返回线路范围、解释、矛盾、上限结论与承载对照 |

请求错误返回 400，未找到标识返回 404，证据损坏或规则不兼容返回 409。单份输入限 1 MB。持久化档案以规范化 JSON 内容的 SHA-256 命名，写入使用同卷临时文件及原子硬链接。运行目录需位于支持硬链接的文件系统上。历史回看与复算可在仅保留档案文件时独立运行。

## 探针笔记离线校准

顶部「探针校准」面板对应一条独立的离线校准工作流，随仓示例为 `examples/probe-notes.json`（0053 场景，分析简报见 `examples/probe-calibration-brief.md`）。值班员录入的每条观测带误差区间，候选路径引用笔记登记的有向线路；`available` 是当天可用线路，`maintenance` 与检修草案同语义——`cap=0` 的时段线路停用，含该线路的候选路径直接排除且永不参与解释，`cap>0` 仅为限流。

`linkweir/engine/probe_calibration.py` 是纯标准库、确定性的区间校准引擎：把每条线路时延视为区间变量，对观测和约束做投影传播到不动点，给出每条待核查线路的声音外包范围与识别状态（宽度 ≤1 ms 记为已识别）；逐条裁定候选解释（可行 / 两套以上可行 / 维护排除 / 区间无解），矛盾观测隔离；小规模笔记枚举路径场景核对联合可行性；再结合当前拓扑需求的时延上限给出支持 / 不能定论 / 不支持结论，并把校准上界取整为时延画像复用逐分钟重放，比较「保留保守区间」与「优先补测某路径（窄带 What-if）」对阻断分钟和现行承载的影响，输出补测杠杆排序。

示例场景强制覆盖任务要点：`fn-a`/`fn-b` 并行对让 `note-g1-a`、`note-g1-b` 各有 `PA=fn-a+ns` 与 `PB=fn-b+ns` 两套解释；北径组与东径组两组观测共享 `ns`（另有 `ns/se/ei` 单跳直测把共享边收窄）；`note-bad-clock` 是与候选路径互相矛盾的观测；`note-g2-d` 在 `se` 停用窗口（作业 `wo-spire`，42–78 分钟，cap=0）内的 `PC` 被维护规则排除。复算数字：标称画像 27 阻断需求分钟，保守上界画像 117；补测回程单跳 `R-EN`（6.0±0.2 ms）后 `en` 收窄至 [5.8, 6.2]，`east-return` 的 70 分钟阻断恢复、全天降至 47；补测 `PA`（7.0±0.2 ms）把 `fn-a` 收窄到约 [2.8, 3.6] 并消除并行歧义，但维护窗内的容量/停用约束不变。

命令行可直接复算简报：

```sh
python3 -m linkweir --probe-brief examples/probe-notes.json        # 输出 Markdown 到 stdout
python3 -m linkweir --probe-brief examples/probe-notes.json --probe-out examples/probe-calibration-brief.md
```

## 构建与验证

```sh
python3 -m compileall -q linkweir
python3 -m linkweir --check all
```

可把 `all` 换成 `.project-runtime.json` 列出的任一工作流标识（含 `probes`）。检查使用真实 HTTP 服务、示例输入以及临时目录。默认场景包含 8 个站点、14 条有向线路、5 项需求和 3 项作业，产生 14 段结果、27 个阻断需求分钟与 113 个改道需求分钟。`probes` 检查覆盖探针笔记的两套解释、矛盾隔离、维护排除、区间识别与补测承载对照。正式测试套件留待后续。
