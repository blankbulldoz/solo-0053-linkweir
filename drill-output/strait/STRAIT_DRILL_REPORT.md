# 鹭峡场景 · 物理风险组退出批量演练报告

场景：`examples/strait.json`（鹭峡骨干环，8 站 / 14 有向线路 / 5 需求 / 3 项原定检修）。观察窗 [0,120) 分钟。关键结构：线路 `ne`（北坪→东堤）同时登记在 `ridge` 与 `shared-port` 两个风险组；`ridge` 另含 `ns`、`sl`，`shared-port` 另含 `en`。

## 1. 三种约束的定义

| 约束模式 | 组退出 | 额外半程线路 | 原定检修（11号纤芯切换三作业） |
| --- | --- | --- | --- |
| `solo` 仅演练一个组 | 该组全部成员整窗 cap=0 | 无 | 作业不生效（仅沿用窗口与固定绑定策略） |
| `extra` 同时退掉该时段额外线路 | 同上 | 指定 `ei`（东堤→外汊）在第 60 分钟（窗口中点）起 cap=0 至 120 | 作业不生效 |
| `plan` 原定检修仍在 | 同上 | 无 | `wo-west` fn-a[25,65) cap40、`wo-spire` se[42,78) cap0、`wo-coast` ei[58,85) cap102 全部生效 |

对照侧使用同一时轴与同一环境约束、但不含被演练组；因此“首次掉线”是该组退出的增量归因，每条记录都带需求完整字段（可导回拓扑需求）与证据哈希。

## 2. 每组总览（11 份独立证据）

| 模式 | 风险组 | 成员线路 | 首次掉线数 | 掉线需求 | 恢复承接数 | 无承接需求 | 改道需求数 | 替代线路 | 证据 ID 前 16 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| extra | ridge | ne、ns、sl | 2 | silver-relay、gold-pulse | 0 | gold-pulse、silver-relay | 2 | ei、fm、ie、me、mi | 5849fe4280fbf9d3 |
| extra | shared-port | en、ne | 1 | east-return | 0 | east-return | 0 | — | 3866e85e09d5f786 |
| plan | ridge | ne、ns、sl | 1 | silver-relay | 0 | silver-relay | 3 | ei、fm、ie、me、mi | 27a4d01273858708 |
| plan | shared-port | en、ne | 2 | east-return、silver-relay | 1 | east-return | 2 | fn-a、li、ns、sl | b74f60af2b2b8a55 |
| solo | backbone | ie、se | 1 | shore-sync | 0 | shore-sync | 3 | ei、fm、fn-a、li、me、ne、ns、sl | 242e394124e2cc05 |
| solo | coast | ei、li | 3 | gold-pulse、silver-relay、shore-sync | 0 | gold-pulse、shore-sync、silver-relay | 1 | fn-a、ns、se | 0859d63405707acc |
| solo | marsh-spur | me | 0 | — | 0 | — | 2 | ei、fn-a、ie、mi、ne | 4496a356cc71b918 |
| solo | ridge | ne、ns、sl | 1 | silver-relay | 0 | silver-relay | 3 | ei、fm、ie、me、mi | 1fb635df60fee3dd |
| solo | shared-port | en、ne | 1 | east-return | 0 | east-return | 0 | — | ef2aea06875d06f7 |
| solo | south-bank | fm、im、mi | 0 | — | 0 | — | 2 | ei、fn-a、me、ne | b18314a71062960d |
| solo | west-duct | fn-a、fn-b | 0 | — | 0 | — | 3 | ei、fm、ie、me、mi | 9bee5f6a85f92618 |

## 3. ridge / shared-port 共含 `ne` 的三约束明细
### 3.1 `solo` × `ridge`（证据 `1fb635df60fee3dd`，文件 `groups/solo__ridge.json`）

| 需求 ID | 名称 | 等级 | 速率 | 源→宿 | 时延上限 | 需求区间 | 首次掉线(分) | 原因 | 对照路径 | 承接路径 | 替代线路 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| silver-relay | 区域中继 | silver | 60 Mbps | north→isle | 18 ms | [15,95) | 15 | 无可达线路 | ns → se → ei | 无替代（全程阻断） | — |

保持承载但改道的业务（替代线路承接）：

| 需求 | 名称 | 原路径 | 承接路径 | 新接入线路 | 逐段变化 |
| --- | --- | --- | --- | --- | --- |
| bulk-mirror | 异地镜像 | fn-a → ns → se | fm → me | fm、me | 5 个切片 |
| gold-pulse | 核心同步 | fn-a → ns → se → ei | fm → mi → ie → ei | fm、mi、ie | 5 个切片 |
| shore-sync | 沿岸同步 | me → ei | mi → ie → ei | mi、ie | 3 个切片 |

逐段结果见证据文件 `groups/solo__ridge.json` 的 `result.segments`（每段含双侧票据、最终线路占用与 changes）；独立复算：`python3 -m linkweir.drill verify drill-output/strait/groups/solo__ridge.json`。

### 3.2 `extra` × `ridge`（证据 `5849fe4280fbf9d3`，文件 `groups/extra__ridge.json`）

| 需求 ID | 名称 | 等级 | 速率 | 源→宿 | 时延上限 | 需求区间 | 首次掉线(分) | 原因 | 对照路径 | 承接路径 | 替代线路 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| silver-relay | 区域中继 | silver | 60 Mbps | north→isle | 18 ms | [15,95) | 15 | 无可达线路 | ns → se → ei | 无替代（全程阻断） | — |
| gold-pulse | 核心同步 | gold | 75 Mbps | ferry→isle | 18 ms | [0,100) | 60 | 无可达线路 | fn-a → ns → sl → li | 无替代（全程阻断） | — |

保持承载但改道的业务（替代线路承接）：

| 需求 | 名称 | 原路径 | 承接路径 | 新接入线路 | 逐段变化 |
| --- | --- | --- | --- | --- | --- |
| bulk-mirror | 异地镜像 | fn-a → ns → se | fm → me | fm、me | 6 个切片 |
| gold-pulse | 核心同步 | fn-a → ns → se → ei | fm → mi → ie → ei | fm、mi、ie | 4 个切片 |

逐段结果见证据文件 `groups/extra__ridge.json` 的 `result.segments`（每段含双侧票据、最终线路占用与 changes）；独立复算：`python3 -m linkweir.drill verify drill-output/strait/groups/extra__ridge.json`。

### 3.3 `plan` × `ridge`（证据 `27a4d01273858708`，文件 `groups/plan__ridge.json`）

| 需求 ID | 名称 | 等级 | 速率 | 源→宿 | 时延上限 | 需求区间 | 首次掉线(分) | 原因 | 对照路径 | 承接路径 | 替代线路 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| silver-relay | 区域中继 | silver | 60 Mbps | north→isle | 18 ms | [15,95) | 15 | 无可达线路 | ns → se → ei | 无替代（全程阻断） | — |

保持承载但改道的业务（替代线路承接）：

| 需求 | 名称 | 原路径 | 承接路径 | 新接入线路 | 逐段变化 |
| --- | --- | --- | --- | --- | --- |
| bulk-mirror | 异地镜像 | fn-a → ns → se | fm → me | fm、me | 7 个切片 |
| gold-pulse | 核心同步 | fn-a → ns → se → ei | fm → mi → ie → ei | fm、mi、ie | 6 个切片 |
| shore-sync | 沿岸同步 | me → ei | mi → ie → ei | mi、ie | 3 个切片 |

逐段结果见证据文件 `groups/plan__ridge.json` 的 `result.segments`（每段含双侧票据、最终线路占用与 changes）；独立复算：`python3 -m linkweir.drill verify drill-output/strait/groups/plan__ridge.json`。

### 3.4 `solo` × `shared-port`（证据 `ef2aea06875d06f7`，文件 `groups/solo__shared-port.json`）

| 需求 ID | 名称 | 等级 | 速率 | 源→宿 | 时延上限 | 需求区间 | 首次掉线(分) | 原因 | 对照路径 | 承接路径 | 替代线路 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| east-return | 回程采样 | silver | 45 Mbps | east→north | 9 ms | [34,104) | 34 | 无可达线路 | en | 无替代（全程阻断） | — |

逐段结果见证据文件 `groups/solo__shared-port.json` 的 `result.segments`（每段含双侧票据、最终线路占用与 changes）；独立复算：`python3 -m linkweir.drill verify drill-output/strait/groups/solo__shared-port.json`。

### 3.5 `extra` × `shared-port`（证据 `3866e85e09d5f786`，文件 `groups/extra__shared-port.json`）

| 需求 ID | 名称 | 等级 | 速率 | 源→宿 | 时延上限 | 需求区间 | 首次掉线(分) | 原因 | 对照路径 | 承接路径 | 替代线路 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| east-return | 回程采样 | silver | 45 Mbps | east→north | 9 ms | [34,104) | 34 | 无可达线路 | en | 无替代（全程阻断） | — |

逐段结果见证据文件 `groups/extra__shared-port.json` 的 `result.segments`（每段含双侧票据、最终线路占用与 changes）；独立复算：`python3 -m linkweir.drill verify drill-output/strait/groups/extra__shared-port.json`。

### 3.6 `plan` × `shared-port`（证据 `b74f60af2b2b8a55`，文件 `groups/plan__shared-port.json`）

| 需求 ID | 名称 | 等级 | 速率 | 源→宿 | 时延上限 | 需求区间 | 首次掉线(分) | 原因 | 对照路径 | 承接路径 | 替代线路 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| east-return | 回程采样 | silver | 45 Mbps | east→north | 9 ms | [34,104) | 34 | 无可达线路 | en | 无替代（全程阻断） | — |
| silver-relay | 区域中继 | silver | 60 Mbps | north→isle | 18 ms | [15,95) | 65 | 剩余容量不足 | ns → sl → li | ns → sl → li | ns、sl、li |

保持承载但改道的业务（替代线路承接）：

| 需求 | 名称 | 原路径 | 承接路径 | 新接入线路 | 逐段变化 |
| --- | --- | --- | --- | --- | --- |
| gold-pulse | 核心同步 | fn-a → ne → ei | fn-a → ns → sl → li | ns、sl、li | 1 个切片 |
| silver-relay | 区域中继 | ne → ei | ns → sl → li | ns、sl、li | 2 个切片 |

逐段结果见证据文件 `groups/plan__shared-port.json` 的 `result.segments`（每段含双侧票据、最终线路占用与 changes）；独立复算：`python3 -m linkweir.drill verify drill-output/strait/groups/plan__shared-port.json`。

## 4. 其余五个已登记风险组（solo）结论

- **backbone**（成员 ie、se）：首次掉线 1 项（shore-sync）；无承接：shore-sync；改道：bulk-mirror、gold-pulse、silver-relay；替代线路：ei、fm、fn-a、li、me、ne、ns、sl。证据 `solo__backbone.json`。
- **coast**（成员 ei、li）：首次掉线 3 项（gold-pulse、silver-relay、shore-sync）；无承接：gold-pulse、shore-sync、silver-relay；改道：bulk-mirror；替代线路：fn-a、ns、se。证据 `solo__coast.json`。
- **marsh-spur**（成员 me）：首次掉线 0 项（无）；无承接：无；改道：bulk-mirror、shore-sync；替代线路：ei、fn-a、ie、mi、ne。证据 `solo__marsh-spur.json`。
- **south-bank**（成员 fm、im、mi）：首次掉线 0 项（无）；无承接：无；改道：bulk-mirror、shore-sync；替代线路：ei、fn-a、me、ne。证据 `solo__south-bank.json`。
- **west-duct**（成员 fn-a、fn-b）：首次掉线 0 项（无）；无承接：无；改道：bulk-mirror、gold-pulse、shore-sync；替代线路：ei、fm、ie、me、mi。证据 `solo__west-duct.json`。

## 5. 断言与复查

| 检查 | 结果 | 细节 |
| --- | --- | --- |
| 鹭峡矩阵共 11 份组级证据（7 组 solo + ridge/shared-port 的 extra/plan） | 通过 | 实际 ['extra/ridge', 'extra/shared-port', 'plan/ridge', 'plan/shared-port', 'solo/backbone', 'solo/coast', 'solo/marsh-spur', 'solo/ridge', 'solo/shared-port', 'solo/south-bank', 'so…（完整细节见 manifest） |
| 鹭峡 复算 extra/ridge | 通过 | extra__ridge.json 5849fe4280fbf9d3 |
| 鹭峡 复算 extra/shared-port | 通过 | extra__shared-port.json 3866e85e09d5f786 |
| 鹭峡 复算 plan/ridge | 通过 | plan__ridge.json 27a4d01273858708 |
| 鹭峡 复算 plan/shared-port | 通过 | plan__shared-port.json b74f60af2b2b8a55 |
| 鹭峡 复算 solo/backbone | 通过 | solo__backbone.json 242e394124e2cc05 |
| 鹭峡 复算 solo/coast | 通过 | solo__coast.json 0859d63405707acc |
| 鹭峡 复算 solo/marsh-spur | 通过 | solo__marsh-spur.json 4496a356cc71b918 |
| 鹭峡 复算 solo/ridge | 通过 | solo__ridge.json 1fb635df60fee3dd |
| 鹭峡 复算 solo/shared-port | 通过 | solo__shared-port.json ef2aea06875d06f7 |
| 鹭峡 复算 solo/south-bank | 通过 | solo__south-bank.json b18314a71062960d |
| 鹭峡 复算 solo/west-duct | 通过 | solo__west-duct.json 9bee5f6a85f92618 |
| ridge 单组退出：唯一首次掉线是 silver-relay（北坪→外汊） | 通过 | ['silver-relay'] |
| ridge/solo：silver-relay 在其生效首段 [15,34)（第 15 分钟）无可达线路 | 通过 | at=15 reason=unreachable |
| ridge/solo：silver-relay 全窗无替代承接（北坪出向 ns/ne 同属 ridge） | 通过 |  |
| ridge/solo：gold-pulse、bulk-mirror、shore-sync 由南线替代承接并改道 | 通过 | ['bulk-mirror', 'gold-pulse', 'shore-sync'] |
| ridge/solo：替代边台账覆盖 fm/mi/ie/ei/me | 通过 | ['ei', 'fm', 'ie', 'me', 'mi'] |
| shared-port 单组退出：唯一首次掉线是 east-return（东堤→北坪，依赖 en） | 通过 | ['east-return'] |
| shared-port/solo：east-return 第 34 分钟首段即无可达线路 | 通过 | at=34 reason=unreachable |
| shared-port/solo：east-return 无替代承接，且其余需求路径不变 | 通过 | (['east-return'], []) |
| ridge+半程 ei 退出：掉线顺序为 silver-relay@15、gold-pulse@60 | 通过 | ['silver-relay', 'gold-pulse'] |
| ridge+extra：gold-pulse 在半程时刻 60 新增掉线且无承接（ei 与 sl/li 两条外汊入口同时失效） | 通过 | at=60 reason=unreachable |
| ridge+extra：额外线 ei 为 [60,120) cap0，且不属于 ridge 成员（约束不重复） | 通过 | {'span': 'ei', 'start': 60, 'end': 120, 'cap': 0} |
| shared-port+半程 ei 退出：组归因掉线仍只有 east-return@34 | 通过 | ['east-return'] |
| ridge+原定检修：组归因首次掉线仍只有 silver-relay@15 | 通过 | ['silver-relay'] |
| shared-port+原定检修：east-return@34 先掉，silver-relay@65 因容量连锁再掉 | 通过 | ['east-return', 'silver-relay'] |
| shared-port/plan：silver-relay 65–78 段容量阻断，限额边为 sl、li | 通过 | at=65 reason=capacity lim=['sl', 'li'] |
| shared-port/plan：silver-relay 在 78 分钟检修边界后由 ns→sl→li 承接恢复 | 通过 | ['ns', 'sl', 'li'] |

## 6. 复现入口

```sh
python3 -m linkweir.drill strait          # 重新生成本目录全部证据与报告
python3 -m linkweir --check=drill         # 经真实 HTTP 服务校验批量 API
python3 -m linkweir.drill verify drill-output/strait/groups/solo__ridge.json
```

HTTP：`POST /api/drill/batch`（请求体同本演示矩阵）、`POST /api/drill/group`、`GET /api/drill/runs/<id>`、`GET /api/drill/runs/<id>/verify`、`GET /api/drill/runs/<id>/download`。
