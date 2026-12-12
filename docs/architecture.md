# 架构

## 一句话

```
.rpp / REAPER  ──读──▶  Project 模型 ──▶  分析（带 source 标签）
                              │                  │
                              ▼                  ▼
                        编辑原语 ops ──▶ preview（克隆上算）──▶ 模型决定 ──▶ commit ──▶ 写回 .rpp / REAPER
```

## 分层与理由

| 层 | 位置 | 为什么单独一层 |
|---|---|---|
| 结构解析 | `core/rpp.py` | 一次行分割 + chunk 树；**行号索引**而不是每行 dataclass。4.5 MB 工程 59 ms。 |
| MIDI | `core/midi.py` | REAPER 的 `E` 事件流与标准 MIDI 文件两种来源；音符配对（LIFO）、未闭合音符兜底、`.mid` 写出。 |
| 装载 | `core/load.py` | 唯一知道 REAPER 标签名的地方；往上只暴露 `Project/Track/Part/Note`。 |
| REAPER 原生元数据 | `core/reaper_meta.py` | `<KEYSIG`、`MARKER`（区域）。它是"REAPER 有的就从中读"这条规则的落点。 |
| 理论 | `theory/*` | 纯函数，不碰 IO、不碰 REAPER，可离线单测。 |
| 分析 | `analysis/engine.py` | 唯一的编排点；**每一阶段都计时**并随结果返回，速度是可验证的产品指标。 |
| 诊断 | `critic/rules.py` | 输出"证据 + 位置 + 可执行 ops"。可执行 ops 只是候选。 |
| 编辑 | `critic/ops.py` | 十来个原语，作用在克隆上；`apply_ops` 对未知 op 直接报错，不会静默跳过。 |
| 度量 | `critic/verify.py` | 一小组"任何风格下都算错"的指标（音区掩蔽、空洞、和声停滞、不解决结尾）。审美类指标**故意不计入 penalty**。 |
| 反馈 | `critic/feedback.py` | `preview`（克隆上算，不落地）/ `commit`（落地）/ `suggest`（规则引擎的读法，作为选项）。 |
| 实时桥 | `reaper/*` | Lua 端只有 defer 循环和 API 调用；Python 端负责批量、超时、重试、快照。 |
| 工具面 | `mcp/server.py` | 薄壳：参数清洗 + 会话 + 把异常转成 JSON。不含音乐决策。 |

## 三个关键决定

### 1. 为什么分析结果带 `source`

同一个问题（"这是什么调式"）有两个来源：REAPER 存的，和算出来的。混在一起会
产生一种很坏的失败：推断错了，但看起来像事实。所以 `KeyEstimate.source` 只有
`reaper` / `inferred` 两种，且 `resolve_key()` 的优先序写死：

```
.rpp 的 <KEYSIG（非默认）  >  显式传入（实时 MIDI 编辑器 scale）  >  轮廓推断
```

### 2. 为什么 preview 要在克隆上算

`preview_edits` 必须能回答"改完会怎样"而不产生副作用。实现是 `clone_project()`
深拷贝音符 → `apply_ops()` → 完整重算分析 → 对比指标。代价是一次分析的时间
（1 万音符约 115 ms），换来的是模型可以在**改之前**看到：
指标会怎么变、penalty 升还是降、有没有引入新的音区掩蔽。

### 3. 为什么 penalty 故意很窄

如果 penalty 包含"量化漂移"或"力度方差"，任何优化器都会把演奏量化成网格、
把动态抹平——那是 taste 被写成了目标函数。所以 penalty 只留：

| 指标 | 为什么它在 |
|---|---|
| `major_collisions` | 两个声部抢同一个八度，任何风格下都是掩蔽 |
| `holes` | 段落中间空掉的小节，通常是漏了或复制短了 |
| `stasis_bars` | 和声长时间不动（>4 小节开始计分） |
| `density_imbalance` | 每小节密度极端不均 |
| `weak_closure` | 有功能和声却从不落到主音（且只在 harmonic_rhythm ≥ 0.1 时计分） |
| `parallel_perfects` | **只在** classical/jazz/cinematic/rnb/国风 等在意对位的风格里计分 |

量化漂移、力度方差、swing 都**只是诊断**，不是分数。

## 数据流细节

### 读一条 `.rpp`

1. `RppDoc.load` 一次 `split('\n')`，遍历行建 chunk 树（记录 `start/end/body`）。
2. `body` 保留"行号或子 chunk"的**顺序**——FXCHAIN 的 `BYPASS` 在它修饰的插件**之前**，
   ITEM 的 `TAKE` 标记划分 take，都靠这个顺序。
3. `Chunk._index()` 惰性建"关键字 → 首个行号"字典。之前每个 `tokens('POSITION')`
   都重扫全 chunk，46 个 item 的工程要 20 万次比较。
4. MIDI 源块用正则批量取 `E` 行（`findall`，避免 Match 对象开销），直接配对成音符，
   不构造事件对象。

### 写回 `.rpp`

只替换"该轨每个 item 的 MIDI 源里的 `E` 行"，其余字节原样保留：插件 blob、包络、
ReaImGui 状态都不碰。写之前把 note 的绝对 beat 减去 item 起点，回到 take 的时间轴。

验证方式不是"自己读回来一致"，而是 `scripts/reaper_roundtrip.py`：让 **REAPER** 打开
我们写的工程，逐个音符比对（44/44 通过）。

### 实时桥

```
Python                                    REAPER (Lua, defer 循环)
  write req.json {id, ops[]}   ──────▶   每 tick 读前 256 字节拿 id
  poll res_<id>.tsv            ◀──────   新 id → 整份读取 → 执行 → 写 res_<id>.tsv
  read status.tsv (心跳)       ◀──────   每 0.25 s 重写
```

一次请求可以带任意多个 op（一个 undo 块一个 op），所以"改 8 条轨"是**一次**往返。

## 测试策略

- 结构/格式：`test_rpp.py` `test_midi.py`（含同 tick 音符关优先、同音重叠 LIFO、未闭合音符）
- 音乐正确性：`test_theory.py`（C 大调 / a 小调 / 五声、C-F-G-C、Am-F-G-Am、Dm7-G7-Cmaj7、借用和弦、swing）
- 端到端：`test_analysis.py`（每个 fixture 种一个明确的毛病，断言被诊断到）
- 编辑语义：`test_analysis.py::test_preview_does_not_mutate` 等（preview 不落地、方向正确、变坏时给警告）
- 写回：`test_writer.py`（新建→读回逐音符一致、patch 后非 MIDI 结构不变）
- 协议：`test_bridge.py`（假 REAPER 线程：批量一次往返、超时、错误响应、陈旧心跳）
- 真实 REAPER：`scripts/live_smoke.py`、`scripts/reaper_roundtrip.py`（不进 pytest，因为需要 GUI 应用）
