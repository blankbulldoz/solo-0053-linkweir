# 40+ 不相交风险组 · 复用收益与中途取消安全交付演练

## 1. 夹具

- 拓扑：`四十余风险组链网(45段)`，46 站点、93 条有向线路、51 项需求。
- 登记风险组 **49** 个：`seg-00..seg-44` 共 45 个互斥单线段组（主体两两不相交）；`alt-ring` 聚合 45 条平行绕行线；`cross-alpha/beta/gamma` 各含一条跨接捷径并与一个 seg 组共享主干（少量重叠）。
- 需求：6 条 s00→s45 金级长途流 + 45 条逐段本地流；本地流窗口按 9 个时刻错开，每个组演练产生 14 个时间切片，使取消发生在组内切片边界。

## 2. 哪些工作被复用，减少了等待

| 工作项 | 朴素逐组做法 | 批量复用做法 |
| --- | --- | --- |
| 拓扑图 / 风险组映射 | 每组重建一次（49 次） | 整批构造 1 次 |
| 规范化快照与内容摘要 | 每组重复 | 请求解析时一次 |
| 事件时轴 | 每组重算 | 每种约束模式 1 条轴（solo 仅 1 条） |
| 无组对照重放 | 每组都重放双侧（49 次对照） | 每模式 1 次对照，同模式所有组共享 |
| 组退出逐段重放 | 49 组 × 14 片 | 同样 49 × 14（不可复用的核心计算） |
| 证据发布 | 每组自行落盘 | 每组算完立即原子发布，内容寻址去重 |

| 指标 | 朴素（每组双侧全算+封存） | 复用批量 |
| --- | --- | --- |
| 墙钟耗时 (ms，本机实测) | 1213.97 | 1105.37 |
| 切片重放次数（确定性） | 1372 | 700 |
| 拓扑构造次数 | 49 | 1 |
| 对照重放次数 | 49 | 1 |

确定性收益：切片重放从 1372 次降到 700 次（减少约 49%）；墙钟随机器负载波动，以 `scale-manifest.json` 中实测为准。此外各组结果相互独立、规格内容寻址，可把组级任务分发到多进程/多机，或按证据 ID 跳过已完成组——本次的“补跑一组”就是这种续跑。

## 3. 中途取消一个组：仍可安全交付什么

演练在 `seg-20` 的第 3 个切片边界（共 14 片）发出单组取消。批量调度把该组标记为 `cancelled` 并继续其余组：

| 环节 | 结果 |
| --- | --- |
| 取消批次状态 | completed_with_cancelled_groups |
| 已完整交付并落盘的组 | 48 / 49 |
| 被取消组 | seg-20（无 JSON 文件、无证据 ID、无哈希） |
| 已交付证据独立复算 | 全部 `verify_artifact` 通过（见检查清单） |
| 补跑被取消组 | completed，1 份，复算一致 |
| 补跑后组证据总数 | 49 / 49，全部可脱离整批逐段复查 |
| 证据台账行数 | 276 |

安全边界：组证据只在整组全部切片计算、归因、哈希完成后才通过原子替换发布；在途取消的组不留下半成品文件；已发布文件内嵌完整快照与规格，用 `python3 -m linkweir.drill verify <file>` 即可独立重算。

## 4. 整批取消的对照演练

在第 5 个组 `seg-00` 开始时请求全局停止：状态 `cancelled`，前 4 个组（alt-ring、cross-alpha、cross-beta、cross-gamma）已交付且复算通过，其余 45 个键列入 `pending`，不产生任何证据文件。

## 5. 检查清单

| 检查 | 结果 | 细节 |
| --- | --- | --- |
| 夹具含至少 40 个风险组（实际 49） | 通过 | ['alt-ring', 'cross-alpha', 'cross-beta', 'cross-gamma', 'seg-00', 'seg-01', 'seg-02', 'seg-03', 'seg-04', 'seg-05', 'seg-06', 'seg-07', 'seg-08', 'seg-09', 'seg-10', 'seg-11', 'se…（完整细节见 manifest） |
| 45 个 seg-* 主体风险组的成员线路两两不相交 | 通过 | seg 组 45 个；另有 alt-ring 与 3 个 cross 重叠组 |
| 复用批处理只构造 1 次拓扑、每模式只做 1 次对照重放 | 通过 | {'topology_builds': 1, 'topology_ms': 0.032, 'reference_replays': 1, 'reference_ms': {'solo': 4.844}, 'reference_slice_runs': 14, 'group_runs': 49, 'group_slice_runs': 686, 'total_…（完整细节见 manifest） |
| 切片重放计数：朴素 1372 次 vs 复用 700 次（49 组 × 14 片） | 通过 | {'naive_slice_runs': 1372, 'reused_slice_runs': 700} |
| 单组取消后批处理状态为 completed_with_cancelled_groups | 通过 | completed_with_cancelled_groups |
| 恰好 48 个组完整交付，seg-20 标记 cancelled 且无文件 | 通过 | {'items': 48, 'files': 48, 'cancelled': [{'mode': 'solo', 'group': 'seg-20', 'status': 'cancelled', 'reason': '风险组 seg-20 的演练被中途取消', 'cancelled_group': 'seg-20'}]} |
| 取消批次已交付 复算 solo/alt-ring | 通过 | alt-ring.json a5ad222a90e66804 |
| 取消批次已交付 复算 solo/cross-alpha | 通过 | cross-alpha.json c3f1bd18688d2cf7 |
| 取消批次已交付 复算 solo/cross-beta | 通过 | cross-beta.json a32e52a59eb0c62f |
| 取消批次已交付 复算 solo/cross-gamma | 通过 | cross-gamma.json aff8e11d887bfcf8 |
| 取消批次已交付 复算 solo/seg-00 | 通过 | seg-00.json 0e9a43d82436d435 |
| 取消批次已交付 复算 solo/seg-01 | 通过 | seg-01.json e3c18a0f996e52b5 |
| 取消批次已交付 复算 solo/seg-02 | 通过 | seg-02.json 57b9080f5bbb1d1b |
| 取消批次已交付 复算 solo/seg-03 | 通过 | seg-03.json 14b603d77c4b0357 |
| 取消批次已交付 复算 solo/seg-04 | 通过 | seg-04.json bbcb573c53f17b7a |
| 取消批次已交付 复算 solo/seg-05 | 通过 | seg-05.json 89a3b70e26d69e2a |
| 取消批次已交付 复算 solo/seg-06 | 通过 | seg-06.json 12ee356651fe0139 |
| 取消批次已交付 复算 solo/seg-07 | 通过 | seg-07.json 3a1ac169b546c9d9 |
| 取消批次已交付 复算 solo/seg-08 | 通过 | seg-08.json d0c4bd9b5af122d1 |
| 取消批次已交付 复算 solo/seg-09 | 通过 | seg-09.json 22c0aa5b8290c8f4 |
| 取消批次已交付 复算 solo/seg-10 | 通过 | seg-10.json e54e940cb1ae5bdb |
| 取消批次已交付 复算 solo/seg-11 | 通过 | seg-11.json 56497f11caefa5ec |
| 取消批次已交付 复算 solo/seg-12 | 通过 | seg-12.json 135ecd4b13268286 |
| 取消批次已交付 复算 solo/seg-13 | 通过 | seg-13.json 2024dec6295f9c82 |
| 取消批次已交付 复算 solo/seg-14 | 通过 | seg-14.json d05965f127c4c5d1 |
| 取消批次已交付 复算 solo/seg-15 | 通过 | seg-15.json b1abf9be8f0dc5e3 |
| 取消批次已交付 复算 solo/seg-16 | 通过 | seg-16.json 1397bea62369808b |
| 取消批次已交付 复算 solo/seg-17 | 通过 | seg-17.json 191fcef3b2035fce |
| 取消批次已交付 复算 solo/seg-18 | 通过 | seg-18.json 4a1478d80d65ab75 |
| 取消批次已交付 复算 solo/seg-19 | 通过 | seg-19.json 15abc59fc8bf6048 |
| 取消批次已交付 复算 solo/seg-21 | 通过 | seg-21.json 4cd07700cc609b42 |
| 取消批次已交付 复算 solo/seg-22 | 通过 | seg-22.json 88d54c0607e96efe |
| 取消批次已交付 复算 solo/seg-23 | 通过 | seg-23.json f86b7962e4141705 |
| 取消批次已交付 复算 solo/seg-24 | 通过 | seg-24.json 49cb8a03ecfd47e6 |
| 取消批次已交付 复算 solo/seg-25 | 通过 | seg-25.json 4f15960ed8207eb5 |
| 取消批次已交付 复算 solo/seg-26 | 通过 | seg-26.json 7d5296e401f5e4f4 |
| 取消批次已交付 复算 solo/seg-27 | 通过 | seg-27.json a2154a43c0f7ac9d |
| 取消批次已交付 复算 solo/seg-28 | 通过 | seg-28.json ddbcad24d3d35c5e |
| 取消批次已交付 复算 solo/seg-29 | 通过 | seg-29.json ec5aa25b74c4b1cf |
| 取消批次已交付 复算 solo/seg-30 | 通过 | seg-30.json 0a0dfe49d3c6f6c3 |
| 取消批次已交付 复算 solo/seg-31 | 通过 | seg-31.json 1894b0de9ae2eb8f |
| 取消批次已交付 复算 solo/seg-32 | 通过 | seg-32.json b1af2564f7a60f05 |
| 取消批次已交付 复算 solo/seg-33 | 通过 | seg-33.json 86c70b95fad34035 |
| 取消批次已交付 复算 solo/seg-34 | 通过 | seg-34.json 24521e82e21fe558 |
| 取消批次已交付 复算 solo/seg-35 | 通过 | seg-35.json ae675a12410811d8 |
| 取消批次已交付 复算 solo/seg-36 | 通过 | seg-36.json 44f76697f6e03e4b |
| 取消批次已交付 复算 solo/seg-37 | 通过 | seg-37.json 7604aa0b512970ad |
| 取消批次已交付 复算 solo/seg-38 | 通过 | seg-38.json f8645b78a28597c9 |
| 取消批次已交付 复算 solo/seg-39 | 通过 | seg-39.json ab2f1a0c7649a93a |
| 取消批次已交付 复算 solo/seg-40 | 通过 | seg-40.json 99761e4af3660257 |
| 取消批次已交付 复算 solo/seg-41 | 通过 | seg-41.json 71d27f8c6ab4dac0 |
| 取消批次已交付 复算 solo/seg-42 | 通过 | seg-42.json fca7dccba65aa99e |
| 取消批次已交付 复算 solo/seg-43 | 通过 | seg-43.json 8593f8722fc6355a |
| 取消批次已交付 复算 solo/seg-44 | 通过 | seg-44.json c517d89f55b90add |
| 取消组补跑成功并独立复算一致，最终 49 份组证据齐全 | 通过 | {'resume': 'completed', 'target_id': '697ea6f5bdfb870d', 'files': 49} |
| 补跑后全量 复算 solo/alt-ring | 通过 | alt-ring.json a5ad222a90e66804 |
| 补跑后全量 复算 solo/cross-alpha | 通过 | cross-alpha.json c3f1bd18688d2cf7 |
| 补跑后全量 复算 solo/cross-beta | 通过 | cross-beta.json a32e52a59eb0c62f |
| 补跑后全量 复算 solo/cross-gamma | 通过 | cross-gamma.json aff8e11d887bfcf8 |
| 补跑后全量 复算 solo/seg-00 | 通过 | seg-00.json 0e9a43d82436d435 |
| 补跑后全量 复算 solo/seg-01 | 通过 | seg-01.json e3c18a0f996e52b5 |
| 补跑后全量 复算 solo/seg-02 | 通过 | seg-02.json 57b9080f5bbb1d1b |
| 补跑后全量 复算 solo/seg-03 | 通过 | seg-03.json 14b603d77c4b0357 |
| 补跑后全量 复算 solo/seg-04 | 通过 | seg-04.json bbcb573c53f17b7a |
| 补跑后全量 复算 solo/seg-05 | 通过 | seg-05.json 89a3b70e26d69e2a |
| 补跑后全量 复算 solo/seg-06 | 通过 | seg-06.json 12ee356651fe0139 |
| 补跑后全量 复算 solo/seg-07 | 通过 | seg-07.json 3a1ac169b546c9d9 |
| 补跑后全量 复算 solo/seg-08 | 通过 | seg-08.json d0c4bd9b5af122d1 |
| 补跑后全量 复算 solo/seg-09 | 通过 | seg-09.json 22c0aa5b8290c8f4 |
| 补跑后全量 复算 solo/seg-10 | 通过 | seg-10.json e54e940cb1ae5bdb |
| 补跑后全量 复算 solo/seg-11 | 通过 | seg-11.json 56497f11caefa5ec |
| 补跑后全量 复算 solo/seg-12 | 通过 | seg-12.json 135ecd4b13268286 |
| 补跑后全量 复算 solo/seg-13 | 通过 | seg-13.json 2024dec6295f9c82 |
| 补跑后全量 复算 solo/seg-14 | 通过 | seg-14.json d05965f127c4c5d1 |
| 补跑后全量 复算 solo/seg-15 | 通过 | seg-15.json b1abf9be8f0dc5e3 |
| 补跑后全量 复算 solo/seg-16 | 通过 | seg-16.json 1397bea62369808b |
| 补跑后全量 复算 solo/seg-17 | 通过 | seg-17.json 191fcef3b2035fce |
| 补跑后全量 复算 solo/seg-18 | 通过 | seg-18.json 4a1478d80d65ab75 |
| 补跑后全量 复算 solo/seg-19 | 通过 | seg-19.json 15abc59fc8bf6048 |
| 补跑后全量 复算 solo/seg-20 | 通过 | seg-20.json 697ea6f5bdfb870d |
| 补跑后全量 复算 solo/seg-21 | 通过 | seg-21.json 4cd07700cc609b42 |
| 补跑后全量 复算 solo/seg-22 | 通过 | seg-22.json 88d54c0607e96efe |
| 补跑后全量 复算 solo/seg-23 | 通过 | seg-23.json f86b7962e4141705 |
| 补跑后全量 复算 solo/seg-24 | 通过 | seg-24.json 49cb8a03ecfd47e6 |
| 补跑后全量 复算 solo/seg-25 | 通过 | seg-25.json 4f15960ed8207eb5 |
| 补跑后全量 复算 solo/seg-26 | 通过 | seg-26.json 7d5296e401f5e4f4 |
| 补跑后全量 复算 solo/seg-27 | 通过 | seg-27.json a2154a43c0f7ac9d |
| 补跑后全量 复算 solo/seg-28 | 通过 | seg-28.json ddbcad24d3d35c5e |
| 补跑后全量 复算 solo/seg-29 | 通过 | seg-29.json ec5aa25b74c4b1cf |
| 补跑后全量 复算 solo/seg-30 | 通过 | seg-30.json 0a0dfe49d3c6f6c3 |
| 补跑后全量 复算 solo/seg-31 | 通过 | seg-31.json 1894b0de9ae2eb8f |
| 补跑后全量 复算 solo/seg-32 | 通过 | seg-32.json b1af2564f7a60f05 |
| 补跑后全量 复算 solo/seg-33 | 通过 | seg-33.json 86c70b95fad34035 |
| 补跑后全量 复算 solo/seg-34 | 通过 | seg-34.json 24521e82e21fe558 |
| 补跑后全量 复算 solo/seg-35 | 通过 | seg-35.json ae675a12410811d8 |
| 补跑后全量 复算 solo/seg-36 | 通过 | seg-36.json 44f76697f6e03e4b |
| 补跑后全量 复算 solo/seg-37 | 通过 | seg-37.json 7604aa0b512970ad |
| 补跑后全量 复算 solo/seg-38 | 通过 | seg-38.json f8645b78a28597c9 |
| 补跑后全量 复算 solo/seg-39 | 通过 | seg-39.json ab2f1a0c7649a93a |
| 补跑后全量 复算 solo/seg-40 | 通过 | seg-40.json 99761e4af3660257 |
| 补跑后全量 复算 solo/seg-41 | 通过 | seg-41.json 71d27f8c6ab4dac0 |
| 补跑后全量 复算 solo/seg-42 | 通过 | seg-42.json fca7dccba65aa99e |
| 补跑后全量 复算 solo/seg-43 | 通过 | seg-43.json 8593f8722fc6355a |
| 补跑后全量 复算 solo/seg-44 | 通过 | seg-44.json c517d89f55b90add |
| 整批取消：前 4 个无交集组（alt-ring + 3 cross）已安全交付，状态 cancelled | 通过 | {'status': 'cancelled', 'items': 4, 'files': ['alt-ring.json', 'cross-alpha.json', 'cross-beta.json', 'cross-gamma.json'], 'pending': 45} |
| 整批取消已交付 复算 solo/alt-ring | 通过 | alt-ring.json a5ad222a90e66804 |
| 整批取消已交付 复算 solo/cross-alpha | 通过 | cross-alpha.json c3f1bd18688d2cf7 |
| 整批取消已交付 复算 solo/cross-beta | 通过 | cross-beta.json a32e52a59eb0c62f |
| 整批取消已交付 复算 solo/cross-gamma | 通过 | cross-gamma.json aff8e11d887bfcf8 |

## 6. 复现

```sh
python3 -m linkweir.drill scale          # 重跑夹具、计时、取消与补跑
python3 -m linkweir.drill verify drill-output/scale/groups/seg-20.json
```
