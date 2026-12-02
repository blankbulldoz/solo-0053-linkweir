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

### 夜班后台传输编排

`examples/nightshift.json` 是一份自包含的夜班编排输入：夜谷干线 8 站 9 条有向线路、7 项原先在线需求（用固定路径钉住承载）、1 项夹在两个短满档空档之间的主走廊停用检修，以及一条南环备用路线和一条 27 ms 超时延的高容量绕行路线。

```sh
python3 -m linkweir nightshift examples/nightshift.json --objective earliest_finish
python3 -m linkweir nightshift examples/nightshift.json --objective fewest_reconnects \
  --out /tmp/nightshift-report.json
```

编排器先复用检修预演重放，得到“在线业务 + 检修限额”之后的逐分钟、逐有向线路余量，再在事件网格上做动态规划，产出两类互斥排法并互相比较：

- **满档少段** `burst-few-windows-full-rate`：28–46 与 135–152 两个短空档各以 60 Mbps 跑满主用路线，46–135 经备用路线 20 Mbps 跨过 `[75,135)` 维护，最后 152–158 仍走备用路线收尾；第 **158** 分钟完成，4 个连接段，交付 30,000 MB。
- **低速铺开** `spread-more-minutes-low-rate`：全程只用最低档 20 Mbps、单一连接沿备用路线 28–228 连续传输 200 分钟；第 **228** 分钟完成，仅 **1** 个连接段（重开 0 次）。

因此按“较早完成”推荐满档排法，按“较少重开连接”推荐低速排法。只按总空闲量打包的直觉方案会被明确否决：主用路线两个 60 Mbps 空档之间暂停 89 分钟（上限 10）且总量不足；按最大空闲选中的 `d-ws→d-sk→d-kl` 路线端到端 27 ms 超过 18 ms 预算。报告含逐段台账与逐切片在线/夜班合计占用，所有数字均为整数分钟核算，可由 `python3 -m linkweir --check=nightshift` 与 `python3 -m unittest discover -s tests` 复算。浏览器打开 `http://127.0.0.1:8873/night.html` 可查看同一报告的图形对照。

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
| `GET /api/nightshift/example` | 夜班编排示例输入 `examples/nightshift.json` |
| `POST /api/nightshift/plan` | 校验夜班输入并返回两类排法、推荐、否决方案与核算明细 |

请求错误返回 400，未找到标识返回 404，证据损坏或规则不兼容返回 409。单份输入限 1 MB。持久化档案以规范化 JSON 内容的 SHA-256 命名，写入使用同卷临时文件及原子硬链接。运行目录需位于支持硬链接的文件系统上。历史回看与复算可在仅保留档案文件时独立运行。

## 构建与验证

```sh
python3 -m compileall -q linkweir
python3 -m linkweir --check all
python3 -m unittest discover -s tests -v
```

可把 `all` 换成 `.project-runtime.json` 列出的任一工作流标识（含 `nightshift`）。检查使用真实 HTTP 服务、示例输入以及临时目录。默认检修场景包含 8 个站点、14 条有向线路、5 项需求和 3 项作业，产生 14 段结果、27 个阻断需求分钟与 113 个改道需求分钟。夜班场景包含 8 个站点、9 条有向线路、7 项在线需求和 1 项跨空档检修，`nightshift` 检查断言 158/228 分钟两类排法、4 段对 1 段的权衡、89 分钟暂停超限与 27 ms 时延否决等关键结果。正式测试套件以 `tests/test_nightshift.py` 为起点，覆盖场景契约、失败模式、输入校验、HTTP 与 CLI。
