# REAPER 7.86 实测事实

这份文档记录设计所依赖的、在**本机 REAPER 7.86 x64 / Windows 11** 上实测确认的行为。目的有两个：一是"REAPER 有的不重复造"需要知道 REAPER 到底有什么；二是把踩过的坑写下来，避免以后重新踩。

所有结论都可以用 `_probe/*.lua` 与 `scripts/live_smoke.py`、`scripts/reaper_roundtrip.py` 复现。

## 1. 可以命令行直接跑 ReaScript

```
Usage: reaper [options] [projectfile.rpp | mediafile.wav | scriptfile.lua [...]]
Multiple media files and/or scripts may be specified, and will be added or run in order.
-nonewinst can be used to add media files and/or run scripts in an already-running instance
```

推论：**不需要让用户手动 Actions → Load ReaScript**。`reamind reaper start` 把脚本装到
`<resource>/Scripts/ReaMind/ra_bridge.lua`，然后
`reaper.exe -nosplash [-new] [project.rpp] ra_bridge.lua`；已开着 REAPER 时用
`reaper.exe -nonewinst ra_bridge.lua` 注入。

ReaScript 拿不到命令行参数，所以桥目录通过脚本同目录的
`reamind_bridge_dir.txt` 传递。

## 2. 调号：没有 API

- `reaper.GetProjectStateChunk` / `SetProjectStateChunk` / `GetSetProjectState` **不存在**（7.86）。
- `GetSetProjectInfo_String(0, "PROJECT_KEY" | "PROJECT_KEYSIG" | "PROJECT_SCALE" | ...)` 一律返回 `false`。
- 唯一存储是 `.rpp` 里的：

```
  <KEYSIG
    0 11 1 0xAB5
  >
```

新工程默认写 `0 11 1`。字段语义只能间接推断，所以 ReaMind 对它：
默认值报 `unset`；非常规值给出解码但标 `verified_encoding: false`；**从不**用它覆盖推断结果之外的判断。

## 3. 调式（音阶）：MIDI 编辑器有 API

```
reaper.MIDIEditor_GetActive()
reaper.MIDIEditor_GetSetting_int(editor, 'scale_root')   -- 0..11
reaper.MIDIEditor_GetSetting_int(editor, 'scale_type')   -- -1 = 未设置
reaper.MIDIEditor_SetSetting_int(editor, 'scale_root', 9)
```

这是 REAPER 里最接近"调式"的可靠接口，实时会话应当优先用它。注意它**不写进 `.rpp`**（设了之后存盘，文件大小与内容不含该设置），所以离线时只能靠 `<KEYSIG` 或推断。

## 4. MIDI 写入：逐个插入很贵

| 方式 | 2000 音符 | 备注 |
|---|---|---|
| `MIDI_InsertNote` × 2000 + `MIDI_Sort` | 294 ms + 6 ms | 期间主线程被占住，UI 卡 |
| `.mid` 文件 + `PCM_Source_CreateFromFile` + `AddTakeToMediaItem` | **65 ms 往返（5000 音符）** | REAPER 原生解析，不卡 UI |

推论：**批量写入一律走 `.mid` 文件**。这条是 `reaper_push` 与 `write_midi` op 的实现基础。

## 5. `reaper.defer` 的节拍

- 空转时约 **22–28 Hz**，播放中约 **30–32 Hz**（实测 `tick_ms` ≈ 31 ms）。
- 这是交互延迟的下限：一次命令至少要等一个 tick。

## 6. 桥的传输：不要枚举目录

最初用 `cmds/<seq>.json` + `res/<seq>.tsv`，用 `reaper.EnumerateFiles` 轮询命令目录。
结果：**每次往返 527 ms**——`EnumerateFiles` 返回的是被缓存的目录列表，新文件要等十几
个 tick 才被看到。

改成**单文件请求 + 按 id 命名的响应**（`req.json` / `res_<id>.tsv`）后：**p50 60 ms**。

另外两个 Windows 文件系统坑：

- **不要 rename 覆盖已响应的文件**。客户端可能正打开 `res.tsv` 读取，`os.rename` 目标存在/被打开就会失败，响应卡在 `.tmp` 里，客户端只能看到超时。→ 每次响应写独立文件名。
- **不要在启动前信任旧心跳**。被 kill 的实例留下的 `status.tsv` 在两秒内看起来仍然"新鲜"，`wait_until_alive` 会提前返回，随后每个命令都超时。→ 启动前先删 `status.tsv`。

## 7. 其他确认过的 API

存在且可用：`MIDI_CountEvts` `MIDI_GetNote` `MIDI_GetProjQNFromPPQPos` `MIDI_GetPPQPosFromProjQN`
`CreateNewMIDIItemInProj` `Main_SaveProjectEx` `InsertMedia` `CountProjectMarkers`
`EnumProjectMarkers3` `AddProjectMarker2` `TimeMap_GetTimeSigAtTime` `Master_GetTempo`
`GetSet_LoopTimeRange2` `PCM_Source_CreateFromFile` `SetMediaItemTake_Source`。

不存在：`EnumTempoTimeSigMarker`（用 `GetTempoTimeSigMarker`）、`CountProjects`。

## 8. `.rpp` 的 MIDI 源格式

```
<SOURCE MIDI
  HASDATA 1 96 QN          # <has_data> <ppq> <QN|SEC>
  POOLEDEVTS {GUID}        # 仅标记；事件仍内联在这块里
  <X ...>                  # 无关块，忽略
  E 0 90 3c 64             # E <delta_ticks> <status hex> <d1> <d2>
  E 48 80 3c 40
  IGNTEMPO 0 120 4 4
>
```

- `HASDATA` 的第 2 个字段是 PPQ，不是第 1 个（第 1 个是"有数据"标志）——踩过这个坑，它会把整个 take 的时值放大 96 倍。
- 事件是**累积 delta**，status 为十六进制小写。
- 同一 tick 上音符关必须在音符开之前写出，否则连奏的同音会被合并成一个长音。
