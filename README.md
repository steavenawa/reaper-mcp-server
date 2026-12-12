# ReaMind — 基于 REAPER 的 AI 辅助 MIDI 创作工作站

面向**创作**的全能型 MIDI 工作站：把 REAPER 当作引擎，把音乐理解能力（调式、和声、节奏、曲风、编曲/混音冲突）和**可组合的编辑工具**交给模型，让模型自己看、自己改、自己验证。

本项目 fork 自 [dschuler36/reaper-mcp-server](https://github.com/dschuler36/reaper-mcp-server)（MIT）。上游是一个**只读**的 MCP 服务器：解析 `.rpp`、读磁盘音频做混音分析。ReaMind 保留了它的血统（RPP 结构解析、混音分析的思路），在此之上重写为可读可写的创作工具，并补上了上游没有的三层：**音乐理解层**、**编辑原语层**、**实时 REAPER 桥**。

---

## 两条设计铁律

### 1. REAPER 有的，就从此处读，不重复造

| 事实 | REAPER 怎么存 | ReaMind 怎么做 |
|---|---|---|
| 拍号 / 速度 | `TEMPO` + `TEMPOENVEX`（PT 点） | 直接解析，含速度包络 |
| 区域 / 标记（段落） | 项目级 `MARKER` 行 / `EnumProjectMarkers3` | 优先用区域当段落，**不猜**结构 |
| 轨道文件夹、路由、FX 链 | `ISBUS` / `AUXRECV` / `FXCHAIN` | 照读，FX 名字进特征 |
| 调号（记谱） | **无 API**，只有 `.rpp` 里的 `<KEYSIG` 块 | 读文件；解析结果标 `source: reaper` |
| MIDI 编辑器的音阶（调式） | `MIDIEditor_GetSetting_int(editor,'scale_root'/'scale_type')` | 实时会话优先读它 |
| 段落名、轨道名、乐器名 | 原生字符串 | 用来推角色（kick/bass/pad/lead），不另建命名体系 |

推论：**分析出来的结论永远带 `source`**。`source: "reaper"` 是权威事实，`source: "inferred"` 是建议，两者不会被混为一谈。推断的东西不会悄悄覆盖 REAPER 里已有的东西。

这些事实都是在本机 REAPER 7.86 上实测确认的，见 [docs/reaper-facts.md](docs/reaper-facts.md)。

### 2. 提供工具，不替模型做决定

这里没有"自动修好你的曲子"的按钮。服务器提供的是一组**可组合的工具**：

- **读**：项目结构、音符、分析、度量、诊断
- **改**：移调、八度、量化、人性化、力度、增删音符、换和弦、速度、轨道推子
- **验**：`preview_edits` 在**副本**上算出改完会怎样（指标变化、penalty 变化、副作用警告），`apply_edits` 才真正落地，`undo` 随时撤回
- **接**：REAPER 实时桥，读正在编辑的工程、把模型改完的 MIDI 推回去

规则引擎（`critic/rules.py`）只是**另一个读接口**：它给出的每条诊断都附证据数字和"可以这么改"的 ops，模型可以采纳、改写或无视。审美类建议（加 swing、写对位）**不带可执行 ops**——那是创作者的判断，不是程序该替人做的。

---

## 快速开始

```bash
# 需要 Python >= 3.10 与 uv；REAPER 7.x（已安装即可）
git clone https://github.com/steavenawa/reaper-mcp-server reamind
cd reamind
uv venv && uv pip install -e .

# 1) 不需任何输入的自检：造一个工程 → 分析 → 诊断 → 试算一次编辑
uv run reamind demo

# 2) 分析真实工程
uv run reamind analyze "D:\DOCS\REAPER Media\mysong.rpp"
uv run reamind analyze --json <project.rpp>     # 给模型/脚本用

# 3) 诊断 + 试算（不落地）
uv run reamind critique <project.rpp> --verbose
uv run reamind preview <project.rpp> --ops '[{"kind":"octave","params":{"track":1,"octaves":-1}}]'

# 4) 确认后落地并另存
uv run reamind apply <project.rpp> --ops '[...]' --out fixed.rpp

# 5) 起 REAPER 实时桥（自动装 ReaScript、自动启动 REAPER）
uv run reamind reaper start
uv run reamind reaper status
uv run reamind reaper demo        # 往 REAPER 里写一段可听的小样
```

## 接进任意 MCP 客户端

```json
{
  "mcpServers": {
    "reamind": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/reamind", "run", "reamind", "mcp"]
    }
  }
}
```

（Windows 上请用 `uv.exe` 的绝对路径；Claude Desktop 不继承 shell 的 PATH。）

模型拿到的工具分为四组，全部在 `src/reamind/mcp/server.py`：

**读工程**
`open_project` · `project_summary` · `tracks` · `notes` · `markers`（并入 project_summary）

**理解音乐**
`analyze`（调式+和弦+罗马数字+节奏+曲风+编曲，一次给全） · `harmony_report` · `style_report` · `rhythm_report` · `measure` · `critique`

**改**
`preview_edits` · `apply_edits` · `undo` · `save_project` · `export_midi`
以及原语：`transpose` · `octave_shift` · `quantize` · `humanize` · `set_velocity` · `delete_notes` · `insert_notes` · `replace_chord` · `set_tempo` · `set_track`

**连 REAPER**
`reaper_start` · `reaper_status` · `reaper_sync` · `reaper_push` · `reaper_transport` · `reaper_scale` · `reaper_call`（任意桥命令的逃生口）

一条典型的模型工作流：

```
analyze → 看到 key/harmony/style + register collision
critique → 拿到带证据的诊断和候选 ops
preview_edits(候选 ops) → 看到 major_collisions 0.5→0、penalty 0.11→0
apply_edits → 落地
reaper_push → 进 REAPER 里听
```

---

## 它能"听"出什么

一次 `analyze` 给出（全部可解释、带数字）：

- **调式**：Krumhansl/Temperley 轮廓 + 五声（宫/商/角/徵/羽）分支；REAPER 里有调号/音阶时优先用 REAPER 的
- **和弦**：30 种和弦形态 × 12 根音模板匹配，按**发声重叠时长**加权的 chroma，按音区分层抑制旋律干扰，键内先验消歧 C 大调 / a 小调
- **和声功能**：罗马数字、功能（主/下属/属）、终止式（正格/变格/阻碍/半终止）、离调副属、调式交替、平行五八度
- **节奏/律动**：swing 比率与置信度、切分度（按小节重量加权）、量化漂移、力度动态、16 步鼓型指纹、四踩/反拍检测
- **曲风**：16 个原型（pop/rock/hiphop/trap/edm/techno/jazz/blues/cinematic/classical/lofi/rnb/funk/metal/folk/国风），输出**驱动特征**与备选，不只给标签
- **编曲/混音冲突**：轨道音区重叠 + 时间重叠 → 掩蔽告警；每小节密度/能量曲线；空小节；段落（优先读 REAPER 区域）

## 速度

`python scripts/bench.py --strict`（预算写死在脚本里，超了会非零退出）：

| 场景 | 实测中位数 | 预算 |
|---|---|---|
| 解析小工程 | 0.8 ms | 60 ms |
| 解析 1 万音符 / 0.5 MB | 85 ms | 250 ms |
| 分析 44 音符 | 5.7 ms | 80 ms |
| 分析 1 万音符 / 5 轨 | 115 ms | 400 ms |
| 试算一次编辑（克隆+重算） | 213 ms | 700 ms |
| 生成新 `.rpp` | 1.5 ms | 40 ms |

真实工程参考（本机样本库）：4.5 MB / 755 音符 → 解析 59 ms、分析 17 ms；2.7 MB / 51063 音符 → 解析 416 ms、分析 796 ms。

实时桥（REAPER 7.86，`scripts/live_smoke.py` 实测）：

| 指标 | 结果 |
|---|---|
| 单次往返（ping） | p50 **60 ms**、p95 75 ms |
| 写 1000 音符进 REAPER | **70 ms** |
| 写 5000 音符 | **65 ms**（约 7.7 万音符/秒） |
| 对比：逐个 `MIDI_InsertNote` | 2000 音符 = 294 ms 且卡住主线程 |

快的原因：MIDI 走 `.mid` 文件让 REAPER 原生解析（不是逐音符 API 调用），且一次 batch 只占一个 `defer` tick。

---

## 已知边界（不粉饰）

- **调号编码未完全确证**。REAPER 7.86 没有调号 API；`<KEYSIG` 的数值编码只有间接证据。因此：与 REAPER 默认值 `0 11 1` 相同的块报 `unset`，不同的话给出解码但标 `verified_encoding: false`。**实时**场景改用 MIDI 编辑器的 `scale_root/scale_type`（有 API，可靠）。
- **只跑单速度点**：多处速度变化目前只影响读音符的 beat 换算，写回时按首速度重建。
- **实时的写回是"整轨替换"**：`reaper_push` 用一条合并 item 替换该轨原有 MIDI item（在 REAPER 里是一个 undo 块）。小改动用 `reaper_call` 走更细的原语。
- **音频混音分析**目前只有结构层（音区掩蔽/密度/能量），对渲染后的音频做频谱/LUFS 分析是下一步；上游那段分析器的思路保留在代码注释里。
- **曲风判断只从音符与轨道信息来**，没有音色/音频特征，所以置信度普遍不高，且会明确标出驱动特征，请当成"读法"而非"结论"。

## 目录

```
src/reamind/
  core/      rpp.py(结构解析) midi.py(音符/MIDI) load.py(→模型) writer.py(RPP回写) create.py(新建工程) reaper_meta.py(KEYSIG/区域)
  theory/    keys.py chords.py harmony.py rhythm.py scales.py pitch.py
  analysis/  engine.py(总管线,带计时) style.py arrangement.py
  critic/    rules.py(诊断) types.py ops.py(可执行原语) verify.py(度量/penalty) feedback.py(preview/commit/suggest)
  reaper/    ra_bridge.lua(在REAPER里) bridge.py(客户端) live.py(快照/推送) install.py逻辑在bridge.py
  mcp/       server.py(工具面)
  cli.py     命令行
scripts/     live_smoke.py  reaper_roundtrip.py  bench.py  latency_probe.py
docs/        reaper-facts.md  architecture.md
```

## 开发

```bash
uv pip install pytest
uv run pytest -q                    # 64 项
uv run python scripts/bench.py --strict
uv run python scripts/live_smoke.py # 需要 REAPER，会自动起停
uv run python scripts/reaper_roundtrip.py  # 验证我们写的 RPP 被 REAPER 正确读回
```

## English in one paragraph

ReaMind is a fork of `reaper-mcp-server` turned into a read/write AI MIDI
workstation on top of REAPER. Two rules: read from REAPER rather than
re-inventing what it stores (key signature via the `.rpp` `<KEYSIG` chunk, mode
via the MIDI editor scale API, sections via regions), and ship **tools rather
than opinions** — analysis and measurements are data for a model, edits are
composable primitives, and `preview_edits` quantifies an edit on a throwaway
clone before the model commits it. Live REAPER control runs over a file bus
(60 ms round trip, 5000 notes written in 65 ms via native `.mid` parsing).

## License

MIT，继承上游。上游版权归 dschuler36；ReaMind 的改动同样以 MIT 发布。
