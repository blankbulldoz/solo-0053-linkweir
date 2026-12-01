# Linkweir 物理风险组批量演练 · 交付索引

本目录由 `python3 -m linkweir.drill all` 生成，包含两套可独立复查的演练：

## 鹭峡场景（ridge 与 shared-port 共含 ne）

- 报告：[`strait/STRAIT_DRILL_REPORT.md`](strait/STRAIT_DRILL_REPORT.md)
- 清单：`strait/strait-manifest.json`；证据台账：`strait/evidence-ledger.csv` / `.json`
- 每组逐段证据：`strait/groups/<mode>__<group>.json`（11 份，均可 `verify`）
- 硬性检查：28/28 通过

核心结论（三种约束）：
- `solo/ridge`：`silver-relay` 第 15 分钟首先掉线且无替代（北坪所有出向线 ns/ne 同属 ridge）；gold-pulse、bulk-mirror、shore-sync 改走 fm/mi/ie/ei 与 fm/me 等南线。
- `solo/shared-port`：`east-return` 第 34 分钟首先掉线且无替代（东堤→北坪仅剩 en，同组退出）。
- `extra`（ei 第 60 分钟半程退出）：ridge 情景下 `gold-pulse` 在第 60 分钟新增掉线（ei 与经 sl/li 的外汊入口同时失效）；shared-port 情景组归因掉线仍只有 east-return。
- `plan`（原定三作业仍在）：shared-port 叠加 wo-spire 关 se、wo-coast 限 ei 后，silver-relay 在 65–78 段因 gold 改占 ns/sl/li 而容量阻断（限额 sl、li），78 分钟后由 ns→sl→li 承接恢复。

## 40+ 风险组复用与取消演示

- 报告：[`scale/SCALE_REUSE_REPORT.md`](scale/SCALE_REUSE_REPORT.md)
- 清单：`scale/scale-manifest.json`；台账：`scale/scale-evidence-ledger.csv`
- 49 个大多不相交风险组；检查 109/109 通过
- 复用：拓扑/时轴/模式对照各只算一次；切片重放 1372 → 700 次。
- 取消 seg-20：48 组已交付且全部复算通过，被取消组无半成品；补跑后 49/49 齐全。
- 整批取消：前 4 组安全交付，其余列入 pending。

## 独立复查任意一组

```sh
python3 -m linkweir.drill verify strait/groups/solo__ridge.json
python3 -m linkweir.drill verify scale/groups/seg-20.json
python3 -m linkweir --check=drill
```
