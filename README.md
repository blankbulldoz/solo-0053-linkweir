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
5. 点击顶栏「风险组批量演练」，勾选约束与风险组后运行：每组一份可展开逐段票据的卡片，可独立复算或下载证据。

## 风险组批量演练

一次批量回答“每个已登记物理风险组分别退出后，哪些业务第一次掉线、哪些替代线路承接”。入口有三种等价形态：

```sh
python3 -m linkweir.drill all       # 生成鹭峡三约束核验 + 49 组规模/取消演示到 drill-output/
python3 -m linkweir.drill strait    # 仅鹭峡：7 组 solo 与 ridge/shared-port 的 solo/extra/plan 矩阵
python3 -m linkweir.drill scale     # 45+ 不相交风险组夹具：复用计时、中途取消与补跑
python3 -m linkweir.drill verify drill-output/strait/groups/solo__ridge.json
python3 -m linkweir.drill run --request request.json --out drill-output/custom
```

请求体（HTTP `POST /api/drill/batch` 或 CLI `run`）关键字段：

- `groups`：`"all"` 或已登记风险组 ID 列表；组即拓扑线路 `risks` 标签的并集。
- `modes`：`solo`（仅该组整组退出）、`extra`（再让 `extra.span` 指定的一条线路在观察窗半程——默认中点——退出，区间 `[start,end)`，默认到窗口结束、cap 0）、`plan`（`plan.orders` 原定检修全部继续生效）。三种模式可多选，每个“组 × 模式”产出一份独立证据。
- `window` 缺省时取 `plan.window` 或 `[0,120)`；`plan.bindings` 固定路径在所有模式下仍生效。

每份组证据是内容寻址 JSON（`kind=linkweir-risk-group-drill-artifact/v1`），内嵌完整快照与规格，含：

- `result.impact.first_drops`：相对**同约束对照**（同一时轴、同一环境但不含本组）由“承载→阻断”的首次掉线，带需求完整字段（ID/名称/等级/速率/源宿/时延上限/区间）、首掉分钟、阻断原因、候选与限额边；
- `result.impact.takeovers` / `reroutes`：承接路径、新接入替代线路、逐切片变化与该段线路余量证据；
- `result.segments`：逐段双侧票据、最终线路占用与 changes，可脱离整批逐段复查；
- `result_hash` 与证据 `id`（规范化内容 SHA-256），`verify` 子命令或 `GET /api/drill/runs/<id>/verify` 按档案内输入用当前规约重算比对。

`drill-output/` 下另有 `STRAIT_DRILL_REPORT.md`、`SCALE_REUSE_REPORT.md`、`INDEX.md`、`evidence-ledger.csv/.json`（一行一条首掉/改道证据，可按 `demand_id` 导回需求）与各 `*-manifest.json`（含全部硬性断言结果）。批量编排只构造一次拓扑、每种模式只做一次对照重放并在同模式各组间共享；组结果算完即原子发布，`CancelToken.cancel_group(id)` 可在组内切片边界取消单个组（已完成组照常交付，取消组不留半成品，可单组补跑），`CancelToken.cancel()` 则整批停止并列出 pending。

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
| `POST /api/drill/groups` | 返回拓扑已登记风险组及其成员线路 |
| `POST /api/drill/group` | 单个“组 × 模式”演练并封存组证据 |
| `POST /api/drill/batch` | 批量执行多组 × 多约束，逐组内容寻址发布 |
| `GET /api/drill/runs/<id>` | 读回单组演练证据（可脱离整批复查） |
| `GET /api/drill/runs/<id>/download` | 下载组证据 JSON |
| `GET /api/drill/runs/<id>/verify` | 按证据内快照与规格独立重算比对 |

请求错误返回 400，未找到标识返回 404，证据损坏或规则不兼容返回 409。单份输入限 1 MB。持久化档案以规范化 JSON 内容的 SHA-256 命名，写入使用同卷临时文件及原子硬链接。运行目录需位于支持硬链接的文件系统上。历史回看与复算可在仅保留档案文件时独立运行。

## 构建与验证

```sh
python3 -m compileall -q linkweir
python3 -m linkweir --check all
python3 -m linkweir.drill all
```

可把 `all` 换成 `.project-runtime.json` 列出的任一工作流标识（含新增的 `drill`）。检查使用真实 HTTP 服务、示例输入以及临时目录。默认场景包含 8 个站点、14 条有向线路、5 项需求和 3 项作业，产生 14 段结果、27 个阻断需求分钟与 113 个改道需求分钟。`python3 -m linkweir.drill all` 额外在 `drill-output/` 产出鹭峡三约束矩阵（28 项断言）与 49 个大多不相交风险组的复用/取消演示（109 项断言），任一断言失败以非零码退出。正式测试套件留待后续。
