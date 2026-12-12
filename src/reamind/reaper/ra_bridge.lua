-- ReaMind bridge: the in-REAPER half of the live link.
--
-- Why a file bus instead of a socket: ReaScript's Lua has no socket library and
-- no way to block, so the only reliable cross-version transport is the
-- filesystem. The cost is one `reaper.defer` tick per command (~30 ms measured
-- on 7.86). To make that acceptable, commands are *batched*: one file can carry
-- a whole edit, and anything bulky (MIDI notes) travels as a .mid file that
-- REAPER parses natively instead of as a command payload.
--
-- Protocol
--   req.json   {"id": <monotonic>, "ops": [ {"op": "...", "params": {...}}, ... ]}
--   res.tsv    line 1 "ok" | "err"; line 2 "id<TAB><monotonic>"; then TSV rows
--   status.tsv heartbeat a few times a second
--
-- The client writes req.json atomically (tmp + rename) and waits for res.tsv to
-- carry its own id, so a stale response can never be mistaken for a fresh one.

local function script_dir()
  local source = debug.getinfo(1, 'S').source or ''
  source = source:gsub('^@', '')
  return (source:match('^(.*)[/\\]') or '.')
end

local DIR = script_dir()
local CONFIG = DIR .. '/reamind_bridge_dir.txt'
local BASE = DIR
do
  local handle = io.open(CONFIG, 'r')
  if handle then
    local line = handle:read('*l')
    handle:close()
    if line and #line > 0 then BASE = line:gsub('[\r\n]+$', '') end
  end
end

local function log(message)
  local handle = io.open(BASE .. '/bridge.log', 'a')
  if handle then
    handle:write(os.date('%H:%M:%S ') .. tostring(message) .. '\n')
    handle:close()
  end
end

-- ---------------------------------------------------------------- JSON (decode)
-- A small, strict JSON reader. The client only ever sends small objects, so
-- decoder cost is irrelevant; a full encoder is unnecessary because bulky
-- results are written as TSV instead.

local function json_decode(text)
  local pos = 1
  local function error_at(message)
    error(string.format('%s at %d', message, pos), 0)
  end
  local function skip()
    while pos <= #text do
      local ch = text:sub(pos, pos)
      if ch == ' ' or ch == '\t' or ch == '\n' or ch == '\r' then
        pos = pos + 1
      else
        break
      end
    end
  end
  local parse_value

  local function parse_string()
    pos = pos + 1 -- opening quote
    local buffer = {}
    while pos <= #text do
      local ch = text:sub(pos, pos)
      if ch == '"' then
        pos = pos + 1
        return table.concat(buffer)
      elseif ch == '\\' then
        local escape = text:sub(pos + 1, pos + 1)
        pos = pos + 2
        if escape == 'n' then buffer[#buffer + 1] = '\n'
        elseif escape == 't' then buffer[#buffer + 1] = '\t'
        elseif escape == 'r' then buffer[#buffer + 1] = '\r'
        elseif escape == 'b' then buffer[#buffer + 1] = '\b'
        elseif escape == 'f' then buffer[#buffer + 1] = '\f'
        elseif escape == 'u' then
          local hex = text:sub(pos, pos + 3)
          pos = pos + 4
          local code = tonumber(hex, 16) or 63
          if code < 128 then
            buffer[#buffer + 1] = string.char(code)
          else
            buffer[#buffer + 1] = '?' -- non-ASCII is not needed by the protocol
          end
        else
          buffer[#buffer + 1] = escape
        end
      else
        buffer[#buffer + 1] = ch
        pos = pos + 1
      end
    end
    error_at('unterminated string')
  end

  local function parse_number()
    local start = pos
    while pos <= #text do
      local ch = text:sub(pos, pos)
      if ch:match('[%d%.eE%+%-]') then pos = pos + 1 else break end
    end
    local value = tonumber(text:sub(start, pos - 1))
    if value == nil then error_at('bad number') end
    return value
  end

  function parse_value()
    skip()
    local ch = text:sub(pos, pos)
    if ch == '{' then
      pos = pos + 1
      local object = {}
      skip()
      if text:sub(pos, pos) == '}' then pos = pos + 1 return object end
      while true do
        skip()
        if text:sub(pos, pos) ~= '"' then error_at('expected key') end
        local key = parse_string()
        skip()
        if text:sub(pos, pos) ~= ':' then error_at('expected colon') end
        pos = pos + 1
        object[key] = parse_value()
        skip()
        local separator = text:sub(pos, pos)
        pos = pos + 1
        if separator == '}' then return object end
        if separator ~= ',' then error_at('expected , or }') end
      end
    elseif ch == '[' then
      pos = pos + 1
      local array = {}
      skip()
      if text:sub(pos, pos) == ']' then pos = pos + 1 return array end
      while true do
        array[#array + 1] = parse_value()
        skip()
        local separator = text:sub(pos, pos)
        pos = pos + 1
        if separator == ']' then return array end
        if separator ~= ',' then error_at('expected , or ]') end
      end
    elseif ch == '"' then
      return parse_string()
    elseif ch == 't' then pos = pos + 4 return true
    elseif ch == 'f' then pos = pos + 5 return false
    elseif ch == 'n' then pos = pos + 4 return nil
    elseif ch == '' then error_at('unexpected end')
    else return parse_number() end
  end

  return parse_value()
end

-- ---------------------------------------------------------------- helpers

local function read_file(path)
  local handle = io.open(path, 'rb')
  if not handle then return nil end
  local data = handle:read('*a')
  handle:close()
  return data
end

local function write_file(path, data)
  local handle = io.open(path, 'wb')
  if not handle then return false end
  handle:write(data)
  handle:close()
  return true
end

local function tsv_escape(value)
  local text = tostring(value == nil and '' or value)
  text = text:gsub('[\t\r\n]', ' ')
  return text
end

local function row(...)
  local parts = {}
  for index = 1, select('#', ...) do
    parts[index] = tsv_escape((select(index, ...)))
  end
  return table.concat(parts, '\t') .. '\n'
end

local function project(proj)
  return proj or 0
end

local function active_take(item)
  local take = reaper.GetActiveTake(item)
  if take then return take end
  local count = reaper.CountTakes(item)
  if count > 0 then return reaper.GetTake(item, 0) end
  return nil
end

local function beats_to_time(beats)
  return reaper.TimeMap2_beatsToTime(0, beats, 0)
end

local function time_to_beats(seconds)
  local beats = reaper.TimeMap2_timeToBeats(0, seconds, 0, 0)
  return beats
end

-- ---------------------------------------------------------------- operations

local ops = {}

function ops.ping(params, out)
  out[#out + 1] = row('version', reaper.GetAppVersion())
  out[#out + 1] = row('resource', reaper.GetResourcePath())
  out[#out + 1] = row('tempo', reaper.Master_GetTempo())
  return true
end

function ops.state(params, out)
  local proj = project(params.project)
  local _, name = reaper.GetProjectName(proj, '')
  local numerator, denominator, tempo = reaper.TimeMap_GetTimeSigAtTime(proj,
    reaper.GetCursorPosition())
  out[#out + 1] = row('name', name)
  out[#out + 1] = row('tracks', reaper.CountTracks(proj))
  out[#out + 1] = row('tempo', tempo or reaper.Master_GetTempo())
  out[#out + 1] = row('time_sig_num', numerator or 4)
  out[#out + 1] = row('time_sig_den', denominator or 4)
  out[#out + 1] = row('length', reaper.GetProjectLength(proj))
  out[#out + 1] = row('play_state', reaper.GetPlayState())
  out[#out + 1] = row('cursor', reaper.GetCursorPosition())
  out[#out + 1] = row('loop', reaper.GetSet_LoopTimeRange2(proj, false, false, 0, 0, false) and 1 or 0)
  out[#out + 1] = row('samplerate', reaper.GetSetProjectInfo(proj, 'PROJECT_SRATE', 0, false))
  out[#out + 1] = row('midi_editor', reaper.MIDIEditor_GetActive() and 1 or 0)
  return true
end

function ops.quit(params, out)
  out[#out + 1] = row('quitting', 1)
  reaper.defer(function() reaper.Main_OnCommand(40004, 0) end)
  return true
end

function ops.tracks(params, out)
  local proj = project(params.project)
  local count = reaper.CountTracks(proj)
  out[#out + 1] = row('index', 'name', 'volume', 'pan', 'mute', 'solo', 'folder_depth', 'items', 'color')
  for index = 0, count - 1 do
    local track = reaper.GetTrack(proj, index)
    local _, name = reaper.GetSetMediaTrackInfo_String(track, 'P_NAME', '', false)
    out[#out + 1] = row(
      index, name,
      reaper.GetMediaTrackInfo_Value(track, 'D_VOL'),
      reaper.GetMediaTrackInfo_Value(track, 'D_PAN'),
      reaper.GetMediaTrackInfo_Value(track, 'B_MUTE'),
      reaper.GetMediaTrackInfo_Value(track, 'B_SOLO'),
      reaper.GetMediaTrackInfo_Value(track, 'I_FOLDERDEPTH'),
      reaper.CountTrackMediaItems(track),
      reaper.GetMediaTrackInfo_Value(track, 'I_CUSTOMCOLOR'))
  end
  return true
end

-- Convert a take-relative PPQ position to quarter notes from the project start.
-- MIDI_GetNote reports positions inside the take's own source, so an item that
-- starts at bar 5 would otherwise report its notes as if it started at bar 1.
-- MIDI_GetProjQNFromPPQPos is the API that already knows about the item offset;
-- the plain PPQ/PPQN division is only a fallback for builds without it.
local function to_project_qn(take, ppq)
  if reaper.MIDI_GetProjQNFromPPQPos then
    local qn = reaper.MIDI_GetProjQNFromPPQPos(take, ppq)
    if qn then return qn end
  end
  local _, ppq_per_qn = reaper.MIDI_GetPPQPosFromProjQN(take, 0)
  local per_qn = ppq_per_qn or 960
  return ppq / per_qn
end

-- Flatten every MIDI take to notes in project beats. This is the authoritative
-- read: it reflects edits made in REAPER that no .rpp on disk knows about yet.
function ops.notes(params, out)
  local proj = project(params.project)
  local track_filter = params.track
  out[#out + 1] = row('track', 'item', 'start', 'duration', 'pitch', 'velocity', 'channel', 'take_midi')
  local count = reaper.CountTracks(proj)
  for index = 0, count - 1 do
    if track_filter == nil or track_filter == index then
      local track = reaper.GetTrack(proj, index)
      local items = reaper.CountTrackMediaItems(track)
      for item_index = 0, items - 1 do
        local item = reaper.GetTrackMediaItem(track, item_index)
        local take = active_take(item)
        local is_midi = take and reaper.TakeIsMIDI(take) or false
        if is_midi then
          local _, notes = reaper.MIDI_CountEvts(take)
          for note_index = 0, notes - 1 do
            local ok, _, muted, start_ppq, end_ppq, channel, pitch, velocity =
              reaper.MIDI_GetNote(take, note_index)
            if ok and not muted then
              local start_qn = to_project_qn(take, start_ppq)
              local end_qn = to_project_qn(take, end_ppq)
              out[#out + 1] = row(index, item_index, start_qn,
                end_qn - start_qn, pitch, velocity, channel, 1)
            end
          end
        end
      end
    end
  end
  return true
end

function ops.items(params, out)
  local proj = project(params.project)
  out[#out + 1] = row('track', 'item', 'position', 'length', 'start_beat',
                      'take', 'midi', 'file', 'volume', 'mute', 'pitch',
                      'playrate', 'loopsrc', 'startoffs')
  -- A caller that asks for one track wants that track, not the whole project:
  -- returning everything made the item list look like it had ignored the filter.
  local first, last = 0, reaper.CountTracks(proj) - 1
  if params.track ~= nil then
    first, last = params.track, params.track
  end
  for index = first, last do
    local track = reaper.GetTrack(proj, index)
    if track then
      for item_index = 0, reaper.CountTrackMediaItems(track) - 1 do
        local item = reaper.GetTrackMediaItem(track, item_index)
        local take = active_take(item)
        local position = reaper.GetMediaItemInfo_Value(item, 'D_POSITION')
        local length = reaper.GetMediaItemInfo_Value(item, 'D_LENGTH')
        local volume = reaper.GetMediaItemInfo_Value(item, 'D_VOL')
        local mute = reaper.GetMediaItemInfo_Value(item, 'B_MUTE')
        local name, midi, path = '', 0, ''
        if take then
          name = reaper.GetTakeName(take)
          midi = reaper.TakeIsMIDI(take) and 1 or 0
          local source = reaper.GetMediaItemTake_Source(take)
          if source and not midi then
            local filename = reaper.GetMediaSourceFileName(source, '')
            if type(filename) ~= 'string' then
              local _, text = reaper.GetMediaSourceFileName(source, '')
              filename = text
            end
            path = filename or ''
          end
        end
        out[#out + 1] = row(index, item_index, position, length,
          time_to_beats(position), name, midi, path, volume, mute,
          take and reaper.GetMediaItemTakeInfo_Value(take, 'D_PITCH') or 0,
          take and reaper.GetMediaItemTakeInfo_Value(take, 'D_PLAYRATE') or 0,
          reaper.GetMediaItemInfo_Value(item, 'B_LOOPSRC'),
          take and reaper.GetMediaItemTakeInfo_Value(take, 'D_STARTOFFS') or 0)
      end
    end
  end
  return true
end

-- Replace an item's MIDI content from a .mid file.
--
-- MIDI_InsertNote costs ~150 us per note (measured: 2000 notes = 294 ms of main
-- thread). Handing REAPER a .mid file instead is one native parse and does not
-- block the UI, which is what makes a 5000-note edit feel instant.
function ops.write_midi(params, out)
  local proj = project(params.project)
  local track_index = params.track or 0
  local track = reaper.GetTrack(proj, track_index)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local path = params.path
  if not path or path == '' then
    out[#out + 1] = row('error', 'missing .mid path')
    return false
  end

  if params.remove_item ~= nil then
    local item = reaper.GetTrackMediaItem(track, params.remove_item)
    if item then reaper.DeleteTrackMediaItem(track, item) end
  end

  local start_seconds = beats_to_time(params.position or 0)
  local length_seconds = beats_to_time((params.position or 0) + (params.length or 4))
    - start_seconds

  local source = reaper.PCM_Source_CreateFromFile(path)
  if not source then
    out[#out + 1] = row('error', 'could not read .mid')
    return false
  end
  local item = reaper.AddMediaItemToTrack(track)
  reaper.SetMediaItemInfo_Value(item, 'D_POSITION', start_seconds)
  reaper.SetMediaItemInfo_Value(item, 'D_LENGTH', length_seconds)
  reaper.SetMediaItemInfo_Value(item, 'B_LOOPSRC', 0)
  local take = reaper.AddTakeToMediaItem(item)
  reaper.SetMediaItemTake_Source(take, source)
  if params.name then
    reaper.GetSetMediaItemTakeInfo_String(take, 'P_NAME', params.name, true)
  end
  reaper.UpdateItemInProject(item)

  local _, note_count = reaper.MIDI_CountEvts(take)
  out[#out + 1] = row('track', track_index)
  out[#out + 1] = row('item', reaper.GetMediaItemInfo_Value(item, 'IP_ITEMNUMBER'))
  out[#out + 1] = row('notes', note_count)
  out[#out + 1] = row('position', start_seconds)
  out[#out + 1] = row('length', length_seconds)
  return true
end

function ops.transport(params, out)
  local proj = project(params.project)
  if params.beat ~= nil then
    reaper.SetEditCurPos(beats_to_time(params.beat), true, true)
  end
  if params.action == 'play' then
    reaper.Main_OnCommand(1007, 0)         -- Transport: Play
  elseif params.action == 'stop' then
    reaper.Main_OnCommand(1016, 0)         -- Transport: Stop
  elseif params.action == 'pause' then
    reaper.Main_OnCommand(1008, 0)         -- Transport: Pause
  elseif params.action == 'record' then
    reaper.Main_OnCommand(1013, 0)         -- Transport: Record
  end
  reaper.UpdateArrange()
  out[#out + 1] = row('play_state', reaper.GetPlayState())
  out[#out + 1] = row('cursor', reaper.GetCursorPosition())
  out[#out + 1] = row('cursor_beat', time_to_beats(reaper.GetCursorPosition()))
  return true
end

function ops.set_track(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  if params.name then
    reaper.GetSetMediaTrackInfo_String(track, 'P_NAME', params.name, true)
  end
  if params.volume then
    reaper.SetMediaTrackInfo_Value(track, 'D_VOL', params.volume)
  end
  if params.pan then
    reaper.SetMediaTrackInfo_Value(track, 'D_PAN', params.pan)
  end
  if params.mute ~= nil then
    reaper.SetMediaTrackInfo_Value(track, 'B_MUTE', params.mute and 1 or 0)
  end
  if params.solo ~= nil then
    reaper.SetMediaTrackInfo_Value(track, 'B_SOLO', params.solo and 1 or 0)
  end
  if params.color then
    reaper.SetTrackColor(track, params.color)
  end
  -- Main send off is how a track joins a bus: its signal then leaves only
  -- through the sends, so the bus owns the level instead of doubling it.
  if params.main_send ~= nil then
    reaper.SetMediaTrackInfo_Value(track, 'B_MAINSEND', params.main_send and 1 or 0)
  end
  if params.folder_depth ~= nil then
    reaper.SetMediaTrackInfo_Value(track, 'I_FOLDERDEPTH', params.folder_depth)
  end
  reaper.UpdateArrange()
  out[#out + 1] = row('track', params.track or 0)
  return true
end

function ops.add_track(params, out)
  local proj = project(params.project)
  local index = reaper.CountTracks(proj)
  reaper.InsertTrackAtIndex(index, true)
  local track = reaper.GetTrack(proj, index)
  if params.name then
    reaper.GetSetMediaTrackInfo_String(track, 'P_NAME', params.name, true)
  end
  out[#out + 1] = row('track', index)
  reaper.UpdateArrange()
  return true
end

function ops.set_tempo(params, out)
  local proj = project(params.project)
  if params.bpm then
    -- 'PROJECT_TEMPO' through GetSetProjectInfo is not a valid desc on 7.86 and
    -- returns 0 without changing anything; SetCurrentBPM is the real setter.
    reaper.SetCurrentBPM(proj, params.bpm, true)
  end
  if params.num and params.den then
    reaper.GetSetProjectInfo(proj, 'PROJECT_TIMESIG', params.num, true)
    reaper.GetSetProjectInfo(proj, 'PROJECT_TIMESIG2', params.den, true)
  end
  out[#out + 1] = row('tempo', reaper.Master_GetTempo())
  local num, den = reaper.TimeMap_GetTimeSigAtTime(proj, 0)
  out[#out + 1] = row('time_sig', tostring(num) .. '/' .. tostring(den))
  return true
end

function ops.master_fx_add(params, out)
  local proj = project(params.project)
  local master = reaper.GetMasterTrack(proj)
  local name = params.name
  if not name or name == '' then
    out[#out + 1] = row('error', 'missing plugin name')
    return false
  end
  local index = reaper.TrackFX_AddByName(master, name, false, -1)
  if index < 0 then
    out[#out + 1] = row('error', 'plugin not found: ' .. tostring(name))
    return false
  end
  out[#out + 1] = row('fx', index)
  return true
end

function ops.master_fx_list(params, out)
  local proj = project(params.project)
  local master = reaper.GetMasterTrack(proj)
  out[#out + 1] = row('index', 'name', 'enabled', 'preset', 'params')
  for index = 0, reaper.TrackFX_GetCount(master) - 1 do
    local _, fx_name = reaper.TrackFX_GetFXName(master, index, '')
    local _, preset = reaper.TrackFX_GetPreset(master, index, '')
    out[#out + 1] = row(index, fx_name,
      reaper.TrackFX_GetEnabled(master, index) and 1 or 0, preset or '',
      reaper.TrackFX_GetNumParams(master, index))
  end
  return true
end

function ops.set_master(params, out)
  local proj = project(params.project)
  local master = reaper.GetMasterTrack(proj)
  if params.volume then
    reaper.SetMediaTrackInfo_Value(master, 'D_VOL', params.volume)
  end
  out[#out + 1] = row('volume', reaper.GetMediaTrackInfo_Value(master, 'D_VOL'))
  return true
end

function ops.master_fx_params(params, out)
  local proj = project(params.project)
  local master = reaper.GetMasterTrack(proj)
  local index = params.fx or 0
  out[#out + 1] = row('param', 'name', 'normalized', 'formatted')
  local count = reaper.TrackFX_GetNumParams(master, index)
  for param = 0, math.min(count, params.limit or count) - 1 do
    local _, name = reaper.TrackFX_GetParamName(master, index, param, '')
    local _, formatted = reaper.TrackFX_GetFormattedParamValue(master, index, param, '')
    out[#out + 1] = row(param, name,
      string.format('%.4f', reaper.TrackFX_GetParamNormalized(master, index, param)),
      formatted or '')
  end
  return true
end

function ops.master_fx_set_param(params, out)
  local proj = project(params.project)
  local master = reaper.GetMasterTrack(proj)
  local index = params.fx or 0
  local param = params.param
  if type(param) == 'string' then
    local count = reaper.TrackFX_GetNumParams(master, index)
    for candidate = 0, count - 1 do
      local _, name = reaper.TrackFX_GetParamName(master, index, candidate, '')
      if name and name:lower():find(param:lower(), 1, true) then
        param = candidate
        break
      end
    end
  end
  if type(param) ~= 'number' then
    out[#out + 1] = row('error', 'param not found')
    return false
  end
  reaper.TrackFX_SetParamNormalized(master, index, param, params.value or 0)
  local _, formatted = reaper.TrackFX_GetFormattedParamValue(master, index, param, '')
  out[#out + 1] = row('param', param)
  out[#out + 1] = row('value', formatted or '')
  return true
end

function ops.markers(params, out)
  local proj = project(params.project)
  out[#out + 1] = row('index', 'is_region', 'position', 'end', 'name', 'color')
  local _, markers = reaper.CountProjectMarkers(proj)
  for index = 0, markers - 1 do
    local ok, is_region, position, end_position, name, number, color =
      reaper.EnumProjectMarkers3(proj, index)
    if ok then
      out[#out + 1] = row(number, is_region and 1 or 0, position,
        is_region and end_position or 0, name, color)
    end
  end
  return true
end

function ops.add_marker(params, out)
  local proj = project(params.project)
  -- Either seconds or beats may be given; regions need both ends.
  local position = params.time
  if position == nil then position = beats_to_time(params.beat or 0) end
  local end_position = params.end_time
  if end_position == nil and params.end_beat ~= nil then
    end_position = beats_to_time(params.end_beat)
  end
  local index = reaper.AddProjectMarker2(proj, params.is_region and true or false,
    position, end_position or 0, params.name or 'ReaMind', params.index or -1,
    params.color or 0)
  out[#out + 1] = row('index', index)
  out[#out + 1] = row('name', params.name or '')
  out[#out + 1] = row('position', position)
  return true
end

-- Set an enumerated/choice parameter by the *label* the plugin prints.
-- Numeric search is useless for a combo box ("Detector input: Auxiliary
-- input"), so the normalised range is walked and the formatted string matched.
function ops.fx_set_param_label(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local index = params.fx or 0
  local param = params.param
  local count = reaper.TrackFX_GetNumParams(track, index)
  if type(param) == 'string' then
    for candidate = 0, count - 1 do
      local _, name = reaper.TrackFX_GetParamName(track, index, candidate, '')
      if name and name:lower():find(param:lower(), 1, true) then
        param = candidate
        break
      end
    end
  end
  if type(param) ~= 'number' then
    out[#out + 1] = row('error', 'param not found')
    return false
  end
  local wanted = (params.label or ''):lower()
  local steps = params.steps or 200
  local original = reaper.TrackFX_GetParamNormalized(track, index, param)
  for step = 0, steps do
    local value = step / steps
    reaper.TrackFX_SetParamNormalized(track, index, param, value)
    local _, formatted = reaper.TrackFX_GetFormattedParamValue(track, index, param, '')
    if formatted and formatted:lower():find(wanted, 1, true) then
      out[#out + 1] = row('param', param)
      out[#out + 1] = row('value', formatted)
      out[#out + 1] = row('normalized', string.format('%.4f', value))
      return true
    end
  end
  -- Leaving the parameter on the last scanned value would silently change the
  -- sound of a patch whose label we simply failed to match.
  reaper.TrackFX_SetParamNormalized(track, index, param, original)
  out[#out + 1] = row('error', 'label not found: ' .. tostring(params.label))
  return false
end

-- Multi-channel routing, which is what a real sidechain needs: the detector
-- reads a signal that never reaches the output.
function ops.set_track_channels(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  reaper.SetMediaTrackInfo_Value(track, 'I_NCHAN', params.channels or 4)
  out[#out + 1] = row('channels', reaper.GetMediaTrackInfo_Value(track, 'I_NCHAN'))
  return true
end

function ops.add_send(params, out)
  local proj = project(params.project)
  local source = reaper.GetTrack(proj, params.source or 0)
  local target = reaper.GetTrack(proj, params.target or 1)
  if not source or not target then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local index = reaper.CreateTrackSend(source, target)
  if index < 0 then
    out[#out + 1] = row('error', 'could not create send')
    return false
  end
  -- I_DSTCHAN: 0/1 = stereo main, 2/3 = second channel pair, ...
  reaper.SetTrackSendInfo_Value(source, 0, index, 'I_DSTCHAN', params.dst_channel or 2)
  reaper.SetTrackSendInfo_Value(source, 0, index, 'D_VOL', params.volume or 1.0)
  reaper.SetTrackSendInfo_Value(source, 0, index, 'I_SENDMODE', params.mode or 3)
  out[#out + 1] = row('send', index)
  out[#out + 1] = row('dst_channel', reaper.GetTrackSendInfo_Value(source, 0, index, 'I_DSTCHAN'))
  return true
end

function ops.list_sends(params, out)
  local proj = project(params.project)
  out[#out + 1] = row('source', 'target', 'dst_channel', 'volume', 'mode')
  for track_index = 0, reaper.CountTracks(proj) - 1 do
    local track = reaper.GetTrack(proj, track_index)
    for send = 0, reaper.GetTrackNumSends(track, 0) - 1 do
      local target = reaper.GetTrackSendInfo_Value(track, 0, send, 'P_DESTTRACK')
      out[#out + 1] = row(track_index, tostring(target),
        reaper.GetTrackSendInfo_Value(track, 0, send, 'I_DSTCHAN'),
        string.format('%.3f', reaper.GetTrackSendInfo_Value(track, 0, send, 'D_VOL')),
        reaper.GetTrackSendInfo_Value(track, 0, send, 'I_SENDMODE'))
    end
  end
  return true
end

-- Duck a track from a list of hit positions, using its volume envelope.
--
-- The textbook sidechain here would be ReaComp with the detector switched to
-- its auxiliary input. That switch is *not* exposed to ReaScript on 7.86 -
-- scanning ReaComp's parameter surface shows "AudIn"/"SignIn" as continuous
-- controls (0..1084), not the six-way enum the UI shows - so a scripted
-- sidechain compressor is impossible on this build. A volume envelope keyed to
-- the kick gives the same audible result, is visible in the arrange view, and
-- can be measured afterwards, which a plugin state cannot.
function ops.duck_envelope(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end

  local env = reaper.GetTrackEnvelopeByName(track, 'Volume')
  if env == nil then
    reaper.SetOnlyTrackSelected(track)
    reaper.Main_OnCommand(40406, 0)   -- Track: Toggle volume envelope visible
    env = reaper.GetTrackEnvelopeByName(track, 'Volume')
  end
  if env == nil then
    out[#out + 1] = row('error', 'could not create volume envelope')
    return false
  end

  if params.clear then
    reaper.DeleteEnvelopePointRange(env, 0, 1e9)
  end

  local points = params.points or {}
  local inserted = 0
  for _, point in ipairs(points) do
    local seconds = beats_to_time(point[1])
    if reaper.InsertEnvelopePoint(env, seconds, point[2],
                                  params.shape or 0, 0, false, true) then
      inserted = inserted + 1
    end
  end
  reaper.Envelope_SortPoints(env)
  local _, env_name = reaper.GetEnvelopeName(env, '')
  out[#out + 1] = row('inserted', inserted)
  out[#out + 1] = row('env', env_name or '')
  out[#out + 1] = row('points', reaper.CountEnvelopePoints(env))
  return true
end

-- Read the envelope back, so a duck can be proven rather than assumed.
function ops.env_probe(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local env = reaper.GetTrackEnvelopeByName(track, params.name or 'Volume')
  if env == nil then
    out[#out + 1] = row('error', 'no envelope')
    return false
  end
  out[#out + 1] = row('beat', 'seconds', 'value')
  local beats = params.beats or {}
  for _, beat in ipairs(beats) do
    local seconds = beats_to_time(beat)
    -- Envelope_ValueAtTime takes the value by pointer, so Lua hands back
    -- (ok, value); reading only the first return gave us "true".
    local ok, value = reaper.Envelope_ValueAtTime(env, seconds, 0)
    out[#out + 1] = row(beat, string.format('%.4f', seconds),
                        string.format('%.4f', ok and value or -1))
  end
  return true
end

-- Which of the optional API functions this REAPER build actually has.
-- Guessing has cost several rounds already (Envelope_ValueAtTime does not
-- exist here), so the surface gets reported instead of assumed.
function ops.api_probe(params, out)
  local names = params.names or {}
  out[#out + 1] = row('name', 'exists')
  for _, name in ipairs(names) do
    out[#out + 1] = row(name, reaper[name] ~= nil and 'yes' or 'no')
  end
  return true
end

-- Read or write an envelope's state chunk.
--
-- InsertEnvelopePoint looked right but produced silence on every value tried,
-- so the chunk is the source of truth: it shows exactly what REAPER stored, and
-- writing a chunk is deterministic in a way that poking points is evidently not.
function ops.env_chunk(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local env = reaper.GetTrackEnvelopeByName(track, params.name or 'Volume')
  if env == nil then
    out[#out + 1] = row('error', 'no envelope')
    return false
  end
  if params.chunk then
    local ok = reaper.SetEnvelopeStateChunk(env, params.chunk, params.undo and true or false)
    out[#out + 1] = row('applied', ok and 1 or 0)
  end
  local _, chunk = reaper.GetEnvelopeStateChunk(env, '', false)
  out[#out + 1] = row('points', reaper.CountEnvelopePoints(env))
  out[#out + 1] = row('active', reaper.GetEnvelopeInfo_Value(env, 'B_ACTIVE'))
  out[#out + 1] = row('chunk', chunk or '')
  return true
end

-- Render a beat range to a file, so the mix can be measured instead of guessed.
-- Peak meters prove "something is audible"; a WAV proves what it *sounds* like
-- (spectral centroid, band balance, loudness, clipping).
function ops.render_region(params, out)
  local proj = project(params.project)
  local path = params.path
  if not path or path == '' then
    out[#out + 1] = row('error', 'missing render path')
    return false
  end
  local start_time = beats_to_time(params.start or 0)
  local end_time = beats_to_time(params['end'] or (params.start or 0) + 8)
  -- Rendering over an existing file raises a modal "overwrite?" warning, which
  -- blocks every later command until a human clicks it. Removing the target
  -- first keeps the operation unattended.
  os.remove(path)
  os.remove((path:gsub('%.%w+$', '')) .. '.wav')
  reaper.GetSet_LoopTimeRange2(proj, true, false, start_time, end_time, false)
  -- RENDER_BOUNDSFLAG: 0 = custom, 1 = entire project, 2 = time selection,
  -- 3 = project regions, 4 = selected items. Passing 1 rendered all eight
  -- minutes (two 127 MB files) instead of the eight bars asked for.
  reaper.GetSetProjectInfo(proj, 'RENDER_BOUNDSFLAG', 2, true)
  reaper.GetSetProjectInfo(proj, 'RENDER_SETTINGS', 1, true)     -- master mix
  reaper.GetSetProjectInfo_String(proj, 'RENDER_FILE',
    path:match('^(.*)[/\\]') or '', true)
  reaper.GetSetProjectInfo_String(proj, 'RENDER_PATTERN',
    (path:match('[^/\\]+$') or 'render'):gsub('%.%w+$', ''), true)
  reaper.Main_OnCommand(41824, 0)   -- File: Render project, recent settings
  out[#out + 1] = row('start', string.format('%.6f', start_time))
  out[#out + 1] = row('end', string.format('%.6f', end_time))
  out[#out + 1] = row('pattern', path)
  return true
end

-- Whole-track state chunk. Envelope chunks are written through this instead:
-- SetEnvelopeStateChunk rejected every shape of a modified VOLENV2 chunk on
-- 7.86, while the track chunk that *contains* the same block round-trips fine.
function ops.track_state(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local getter = reaper.GetSetTrackState or reaper.GetTrackStateChunk
  local setter = reaper.GetSetTrackState or reaper.SetTrackStateChunk
  if getter == nil then
    out[#out + 1] = row('error', 'no track state API')
    return false
  end
  if params.chunk then
    setter(track, params.chunk, params.undo and true or false)
  end
  local _, chunk = getter(track, '', false)
  out[#out + 1] = row('length', #(chunk or ''))
  out[#out + 1] = row('chunk', chunk or '')
  return true
end

-- Place an audio file as an item, with the controls that matter musically:
-- position and length in beats, transpose in semitones, item gain, fades, and
-- whether the source loops to fill the length.
--
-- The item comes from REAPER's own insert, not from hand-building it. Two
-- hand-built versions (item + take + source, and active-take reuse) each produced
-- an item with the right position, length, name and volume that played silence:
-- the source ended up on a take that was not the one being played, which the
-- item report could not show. InsertMedia puts the file on the *selected* track
-- at the edit cursor, so the target is selected first and the new item is found
-- by comparing item pointers before and after.
function ops.add_sample(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local handle = io.open(params.path or '', 'rb')
  if handle == nil then
    -- Without this a project can be saved pointing at a file that does not exist,
    -- and every later load then stops on a modal "replace missing file" dialog
    -- that blocks all unattended work.
    out[#out + 1] = row('error', 'file not found: ' .. tostring(params.path))
    return false
  end
  handle:close()

  reaper.SetOnlyTrackSelected(track)
  local known = {}
  for index = 0, reaper.CountTrackMediaItems(track) - 1 do
    known[reaper.GetTrackMediaItem(track, index)] = true
  end
  reaper.InsertMedia(params.path, 0)
  local item = nil
  for index = 0, reaper.CountTrackMediaItems(track) - 1 do
    local candidate = reaper.GetTrackMediaItem(track, index)
    if not known[candidate] then
      item = candidate
      break
    end
  end
  if item == nil then
    out[#out + 1] = row('error', 'insert produced no item on the track')
    return false
  end

  local take = reaper.GetActiveTake(item)
  local source = take and reaper.GetMediaItemTake_Source(take) or nil
  local source_length = source and reaper.GetMediaSourceLength(source) or 0
  if source_length <= 0 then
    reaper.DeleteTrackMediaItem(track, item)
    out[#out + 1] = row('error', 'inserted item has no source')
    return false
  end

  local start_beat = params.start_beat or 0
  local start_time = beats_to_time(start_beat)
  local length_seconds = source_length
  if (params.length_beats or 0) > 0 then
    length_seconds = beats_to_time(start_beat + params.length_beats) - start_time
  end
  reaper.SetMediaItemInfo_Value(item, 'D_POSITION', start_time)
  reaper.SetMediaItemInfo_Value(item, 'D_LENGTH', length_seconds)
  reaper.SetMediaItemInfo_Value(item, 'B_LOOPSRC', params.loop and 1 or 0)
  reaper.SetMediaItemInfo_Value(item, 'D_VOL', params.volume or 1.0)
  reaper.SetMediaItemInfo_Value(item, 'D_FADEINLEN',
    beats_to_time((params.fade_in_beats or 0)) - beats_to_time(0))
  reaper.SetMediaItemInfo_Value(item, 'D_FADEOUTLEN',
    beats_to_time((params.fade_out_beats or 0)) - beats_to_time(0))
  reaper.SetMediaItemTakeInfo_Value(take, 'D_PITCH', params.pitch or 0)
  if params.name then
    reaper.GetSetMediaItemTakeInfo_String(take, 'P_NAME', params.name, true)
  end
  reaper.UpdateArrange()

  out[#out + 1] = row('ok', 1)
  out[#out + 1] = row('source_seconds', string.format('%.3f', source_length))
  out[#out + 1] = row('placed_seconds', string.format('%.3f', length_seconds))
  out[#out + 1] = row('pitch', params.pitch or 0)
  return true
end

function ops.clear_sends(params, out)
  local proj = project(params.project)
  local removed = 0
  local function wipe(track)
    while reaper.GetTrackNumSends(track, 0) > 0 do
      reaper.RemoveTrackSend(track, 0, 0)
      removed = removed + 1
    end
  end
  if params.all then
    for index = 0, reaper.CountTracks(proj) - 1 do
      wipe(reaper.GetTrack(proj, index))
    end
  else
    local track = reaper.GetTrack(proj, params.track or 0)
    if track then wipe(track) end
  end
  out[#out + 1] = row('removed', removed)
  return true
end

function ops.set_folder_depth(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  reaper.SetMediaTrackInfo_Value(track, 'I_FOLDERDEPTH', params.depth or 0)
  out[#out + 1] = row('depth', reaper.GetMediaTrackInfo_Value(track, 'I_FOLDERDEPTH'))
  return true
end

function ops.item_notes(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local item = reaper.GetTrackMediaItem(track, params.item or 0)
  if not item then
    out[#out + 1] = row('error', 'no such item')
    return false
  end
  local ok, value = reaper.GetSetMediaItemInfo_String(item, 'P_NOTES', params.notes or '', params.notes ~= nil)
  out[#out + 1] = row('notes', tostring(value))
  return true
end

-- REAPER's own editing scale. This is the closest thing to a "mode" the API
-- exposes, and it is what the MIDI editor paints, so a live session should
-- prefer it over anything inferred.
function ops.midi_scale(params, out)
  local editor = reaper.MIDIEditor_GetActive()
  if not editor then
    local item = nil
    if params.track ~= nil then
      local proj = project(params.project)
      local track = reaper.GetTrack(proj, params.track)
      if track and reaper.CountTrackMediaItems(track) > 0 then
        item = reaper.GetTrackMediaItem(track, 0)
      end
      if item then
        reaper.SetMediaItemSelected(item, true)
        reaper.Main_OnCommand(40153, 0)  -- open items in built-in MIDI editor
        editor = reaper.MIDIEditor_GetActive()
      end
    end
  end
  if not editor then
    out[#out + 1] = row('available', 0)
    return true
  end
  out[#out + 1] = row('available', 1)
  out[#out + 1] = row('scale_root', reaper.MIDIEditor_GetSetting_int(editor, 'scale_root'))
  out[#out + 1] = row('scale_type', reaper.MIDIEditor_GetSetting_int(editor, 'scale_type'))
  return true
end

function ops.set_midi_scale(params, out)
  local editor = reaper.MIDIEditor_GetActive()
  if not editor then
    out[#out + 1] = row('available', 0)
    return false
  end
  reaper.MIDIEditor_SetSetting_int(editor, 'scale_root', params.root or 0)
  reaper.MIDIEditor_SetSetting_int(editor, 'scale_type', params.scale_type or 0)
  out[#out + 1] = row('scale_root', reaper.MIDIEditor_GetSetting_int(editor, 'scale_root'))
  out[#out + 1] = row('scale_type', reaper.MIDIEditor_GetSetting_int(editor, 'scale_type'))
  return true
end

function ops.render(params, out)
  local proj = project(params.project)
  if not params.path then
    out[#out + 1] = row('error', 'missing output path')
    return false
  end
  if params.start and params['end'] then
    reaper.GetSet_LoopTimeRange2(proj, true, false,
      beats_to_time(params.start), beats_to_time(params['end']), false)
  end
  reaper.GetSetProjectInfo(proj, 'RENDER_FILE', 0, false)
  reaper.GetSetProjectInfo_String(proj, 'RENDER_FILE', params.path:match('^(.*)[/\\]') or '', true)
  reaper.GetSetProjectInfo_String(proj, 'RENDER_PATTERN',
    (params.path:match('[^/\\]+$') or 'render'):gsub('%.%w+$', ''), true)
  reaper.Main_OnCommand(41824, 0) -- File: Render project, using the most recent render settings
  out[#out + 1] = row('render', params.path)
  return true
end

function ops.undo(params, out)
  if params.action == 'begin' then
    reaper.Undo_BeginBlock2(0)
  elseif params.action == 'end' then
    reaper.Undo_EndBlock2(0, params.label or 'ReaMind edit', -1)
  elseif params.action == 'do' then
    reaper.Main_OnCommand(40029, 0)
  end
  out[#out + 1] = row('action', params.action or '')
  return true
end

function ops.run_action(params, out)
  local command = params.command or 0
  if type(command) == 'string' then
    command = reaper.NamedCommandLookup(command)
  end
  reaper.Main_OnCommand(command, 0)
  out[#out + 1] = row('command', command)
  return true
end

-- ---------------------------------------------------------------- fx chain
-- Adding an instrument and shaping its chain is the single most common setup
-- task, and it is the part a project template cannot cover when the chain
-- depends on the material. These ops make it scriptable; the plugin *state*
-- (which piano is loaded inside Kontakt) is captured by saving the project and
-- lifting its <VST ...> chunk, because ReaScript exposes no FX state getter.

function ops.fx_add(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local name = params.name
  if not name or name == '' then
    out[#out + 1] = row('error', 'missing plugin name')
    return false
  end
  local index = reaper.TrackFX_AddByName(track, name, false,
    params.instantiate or -1)
  if index < 0 and params.index then
    index = reaper.TrackFX_AddByName(track, name, false, params.index)
  end
  if index < 0 then
    out[#out + 1] = row('error', 'plugin not found: ' .. tostring(name))
    return false
  end
  local _, fx_name = reaper.TrackFX_GetFXName(track, index, '')
  out[#out + 1] = row('fx', index)
  out[#out + 1] = row('name', fx_name)
  return true
end

function ops.fx_list(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  out[#out + 1] = row('index', 'name', 'enabled', 'offline', 'preset', 'params')
  local count = reaper.TrackFX_GetCount(track)
  for index = 0, count - 1 do
    local _, fx_name = reaper.TrackFX_GetFXName(track, index, '')
    local _, preset = reaper.TrackFX_GetPreset(track, index, '')
    out[#out + 1] = row(index, fx_name,
      reaper.TrackFX_GetEnabled(track, index) and 1 or 0,
      reaper.TrackFX_GetOffline(track, index) and 1 or 0,
      preset or '', reaper.TrackFX_GetNumParams(track, index))
  end
  return true
end

function ops.fx_set_preset(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  local index = params.fx or 0
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local ok
  if params.preset_index ~= nil then
    ok = reaper.TrackFX_SetPresetByIndex(track, index, params.preset_index)
  else
    ok = reaper.TrackFX_SetPreset(track, index, params.name or '')
  end
  local _, preset = reaper.TrackFX_GetPreset(track, index, '')
  out[#out + 1] = row('ok', ok and 1 or 0)
  out[#out + 1] = row('preset', preset or '')
  return true
end

-- Preset enumeration. A synth's factory library is the fastest honest way to
-- learn what it can do: the preset names describe the sounds better than a
-- parameter dump does, and picking by name is reproducible.
function ops.fx_preset_count(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local _, current, total = reaper.TrackFX_GetPresetIndex(track, params.fx or 0)
  out[#out + 1] = row('count', total or 0)
  out[#out + 1] = row('current', current or -1)
  return true
end

function ops.fx_preset_scan(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  local fx = params.fx or 0
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local _, _, total = reaper.TrackFX_GetPresetIndex(track, fx)
  if not total or total < 1 then
    out[#out + 1] = row('error', 'plugin reports no presets')
    return false
  end
  local from = params.from or 0
  local to = math.min(total - 1, (params.to or total) - 1)
  out[#out + 1] = row('index', 'name')
  for index = from, to do
    reaper.TrackFX_SetPresetByIndex(track, fx, index)
    local _, name = reaper.TrackFX_GetPreset(track, fx, '')
    out[#out + 1] = row(index, name or '')
  end
  out[#out + 1] = row('total', total)
  return true
end

function ops.fx_params(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  local index = params.fx or 0
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  out[#out + 1] = row('param', 'name', 'normalized', 'formatted')
  local count = reaper.TrackFX_GetNumParams(track, index)
  local limit = params.limit or count
  for param = 0, math.min(count, limit) - 1 do
    local _, name = reaper.TrackFX_GetParamName(track, index, param, '')
    local _, formatted = reaper.TrackFX_GetFormattedParamValue(track, index, param, '')
    out[#out + 1] = row(param, name,
      string.format('%.4f', reaper.TrackFX_GetParamNormalized(track, index, param)),
      formatted or '')
  end
  return true
end

function ops.fx_set_param(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  local index = params.fx or 0
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local param = params.param
  if type(param) == 'string' then
    local count = reaper.TrackFX_GetNumParams(track, index)
    for candidate = 0, count - 1 do
      local _, name = reaper.TrackFX_GetParamName(track, index, candidate, '')
      if name and name:lower():find(param:lower(), 1, true) then
        param = candidate
        break
      end
    end
  end
  if type(param) ~= 'number' then
    out[#out + 1] = row('error', 'param not found')
    return false
  end
  reaper.TrackFX_SetParamNormalized(track, index, param, params.value or 0)
  local _, formatted = reaper.TrackFX_GetFormattedParamValue(track, index, param, '')
  out[#out + 1] = row('param', param)
  out[#out + 1] = row('value', formatted or '')
  return true
end

function ops.fx_bypass(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  reaper.TrackFX_SetEnabled(track, params.fx or 0, params.enabled and true or false)
  out[#out + 1] = row('enabled', params.enabled and 1 or 0)
  return true
end

function ops.fx_show(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  -- showFlag: 1 = chain, 2 = embedded, 3 = floating window for one plugin.
  reaper.TrackFX_Show(track, params.fx or 0, params.flag or 3)
  reaper.TrackFX_SetOpen(track, params.fx or 0, true)
  out[#out + 1] = row('track', params.track or 0)
  out[#out + 1] = row('fx', params.fx or 0)
  return true
end

function ops.fx_remove(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local index = params.fx or 0
  if params.name then
    for candidate = 0, reaper.TrackFX_GetCount(track) - 1 do
      local _, fx_name = reaper.TrackFX_GetFXName(track, candidate, '')
      if fx_name and fx_name:lower():find(params.name:lower(), 1, true) then
        index = candidate
        break
      end
    end
  end
  reaper.TrackFX_Delete(track, index)
  out[#out + 1] = row('removed', index)
  out[#out + 1] = row('remaining', reaper.TrackFX_GetCount(track))
  return true
end

function ops.fx_named_parm(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local name = params.name
  if params.value ~= nil then
    reaper.TrackFX_SetNamedConfigParm(track, params.fx or 0, name, tostring(params.value))
  end
  local _, value = reaper.TrackFX_GetNamedConfigParm(track, params.fx or 0, name)
  out[#out + 1] = row('name', name)
  out[#out + 1] = row('value', value or '')
  return true
end

-- ReaSamplOmatic5000 takes its sample path through a named config parm
-- ("FILE0"), which is what makes a sampled drum kit buildable from a script
-- instead of by dragging files into the plugin UI.
function ops.sampler_load(params, out)
  local proj = project(params.project)
  local track = reaper.GetTrack(proj, params.track or 0)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local path = params.path
  if not path or path == '' then
    out[#out + 1] = row('error', 'missing sample path')
    return false
  end
  local index = params.fx
  if index == nil then
    index = reaper.TrackFX_AddByName(track, 'ReaSamplOmatic5000 (Cockos)', false, -1)
    if index < 0 then
      index = reaper.TrackFX_GetCount(track) - 1
    end
  end
  local ok = reaper.TrackFX_SetNamedConfigParm(track, index, 'FILE0', path)
  local _, value = reaper.TrackFX_GetNamedConfigParm(track, index, 'FILE0')
  out[#out + 1] = row('fx', index)
  out[#out + 1] = row('ok', ok and 1 or 0)
  out[#out + 1] = row('file', value or '')
  return ok
end

-- Drop an audio file onto a track at a beat position. Some material (a 180 BPM
-- hat loop, a reversed crash) is simply audio; rebuilding it from MIDI would be
-- a worse copy of the original.
function ops.add_media(params, out)
  local proj = project(params.project)
  local track_index = params.track or 0
  local track = reaper.GetTrack(proj, track_index)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local path = params.path
  if not path or path == '' then
    out[#out + 1] = row('error', 'missing media path')
    return false
  end
  local position = beats_to_time(params.position or 0)

  -- InsertMedia always targets a new track, so it is called with the track
  -- deselected convention: insert, then move the item to the wanted track.
  local before = reaper.CountTracks(proj)
  reaper.InsertMedia(path, 0)
  local item
  for index = 0, reaper.CountTracks(proj) - 1 do
    local candidate = reaper.GetTrack(proj, index)
    for item_index = 0, reaper.CountTrackMediaItems(candidate) - 1 do
      local media_item = reaper.GetTrackMediaItem(candidate, item_index)
      if media_item and reaper.GetMediaItemInfo_Value(media_item, 'D_POSITION') == 0 then
        item = media_item
      end
    end
  end
  if item == nil then
    out[#out + 1] = row('error', 'insert produced no item')
    return false
  end
  local holder = reaper.GetMediaItem_Track(item)
  reaper.SetMediaItemInfo_Value(item, 'D_POSITION', position)
  if holder ~= track then
    reaper.MoveMediaItemToTrack(item, track)
  end
  reaper.UpdateArrange()
  out[#out + 1] = row('track', track_index)
  out[#out + 1] = row('position', position)
  out[#out + 1] = row('length', reaper.GetMediaItemInfo_Value(item, 'D_LENGTH'))
  out[#out + 1] = row('tracks_before', before)
  return true
end

function ops.clear_items(params, out)
  local proj = project(params.project)
  local track_index = params.track
  if track_index == nil then
    out[#out + 1] = row('error', 'missing track')
    return false
  end
  local track = reaper.GetTrack(proj, track_index)
  if not track then
    out[#out + 1] = row('error', 'no such track')
    return false
  end
  local removed = 0
  -- Delete from the end: indices shift under us otherwise.
  for index = reaper.CountTrackMediaItems(track) - 1, 0, -1 do
    local item = reaper.GetTrackMediaItem(track, index)
    if item then
      reaper.DeleteTrackMediaItem(track, item)
      removed = removed + 1
    end
  end
  out[#out + 1] = row('removed', removed)
  out[#out + 1] = row('remaining', reaper.CountTrackMediaItems(track))
  return true
end

function ops.save_project(params, out)
  local path = params.path
  if not path or path == '' then
    out[#out + 1] = row('error', 'missing path')
    return false
  end
  -- Main_SaveProjectEx returns 0 even when it writes the file, so success is
  -- decided by the caller reading the file back, not by this return value.
  reaper.Main_SaveProjectEx(0, path, 0)
  out[#out + 1] = row('ok', 1)
  out[#out + 1] = row('path', path)
  return true
end

function ops.set_selection(params, out)
  local proj = project(params.project)
  reaper.GetSet_LoopTimeRange2(proj, true, false,
    beats_to_time(params.start or 0), beats_to_time(params['end'] or 0), false)
  out[#out + 1] = row('start', params.start or 0)
  out[#out + 1] = row('end', params['end'] or 0)
  return true
end

-- Audibility probe. Whether a sampled instrument actually produced sound cannot
-- be read from its state chunk, and asking the user to listen is not a test.
-- Track_GetPeakInfo reads the same meters the mixer shows, so playing a couple of
-- seconds and reading peaks answers "is there signal" without any GUI.
function ops.peaks(params, out)
  local proj = project(params.project)
  out[#out + 1] = row('track', 'peak_l', 'peak_r')
  local count = reaper.CountTracks(proj)
  for index = 0, count - 1 do
    local track = reaper.GetTrack(proj, index)
    out[#out + 1] = row(index,
      string.format('%.6f', reaper.Track_GetPeakInfo(track, 0)),
      string.format('%.6f', reaper.Track_GetPeakInfo(track, 1)))
  end
  local master = reaper.GetMasterTrack(proj)
  out[#out + 1] = row('master',
    string.format('%.6f', reaper.Track_GetPeakInfo(master, 0)),
    string.format('%.6f', reaper.Track_GetPeakInfo(master, 1)))
  return true
end

-- ---------------------------------------------------------------- dispatcher

local function execute(payload)
  local out = {}
  local ok_all = true
  local list = payload.ops or { payload }
  for _, entry in ipairs(list) do
    local name = entry.op or entry.verb
    local handler = ops[name]
    if not handler then
      out[#out + 1] = row('error', 'unknown op ' .. tostring(name))
      ok_all = false
    else
      reaper.Undo_BeginBlock2(0)
      local ok, result = pcall(handler, entry.params or entry, out, entry)
      if not ok then
        out[#out + 1] = row('error', tostring(result))
        ok_all = false
      elseif result == false then
        -- A handler that declines (missing track, unreadable file) must not be
        -- reported as success: the client would go on to act on a lie.
        ok_all = false
      end
      reaper.Undo_EndBlock2(0, 'ReaMind ' .. tostring(name), -1)
    end
  end
  return ok_all, out
end

local TICKS = 0
local TICK_MS = 0
local last_status = 0
local last_tick = 0
local HEARTBEAT = 0.25

local function write_status()
  local out = {}
  out[#out + 1] = row('alive', 1)
  out[#out + 1] = row('time', reaper.time_precise())
  out[#out + 1] = row('ticks', TICKS)
  out[#out + 1] = row('tick_ms', string.format('%.2f', TICK_MS))
  out[#out + 1] = row('project', reaper.GetProjectName(0, ''))
  out[#out + 1] = row('tracks', reaper.CountTracks(0))
  out[#out + 1] = row('tempo', reaper.Master_GetTempo())
  out[#out + 1] = row('play_state', reaper.GetPlayState())
  out[#out + 1] = row('cursor', reaper.GetCursorPosition())
  out[#out + 1] = row('version', reaper.GetAppVersion())
  write_file(BASE .. '/status.tsv', table.concat(out))
end
-- ---------------------------------------------------------------- transport
-- One request file, one response file. Directory enumeration was the obvious
-- design and it was wrong: reaper.EnumerateFiles serves a cached listing, so a
-- freshly written command sat unseen for ~17 ticks (measured 527 ms round trip).
-- Reading a fixed path has no such cache, and the id in the file tells us
-- whether it is new without any stat() call.

local REQ = BASE .. '/req.json'
local last_request_id = nil
local last_result_file = nil

local function read_head(path, limit)
  local handle = io.open(path, 'rb')
  if not handle then return nil end
  local data = handle:read(limit or 4096)
  handle:close()
  return data
end

local function handle_request()
  local head = read_head(REQ, 256)
  if not head then return end
  -- The id is written first by the client so the hot path only reads 256 bytes.
  local id = head:match('"id"%s*:%s*(%d+)')
  if id == nil or id == last_request_id then return end
  local text = read_head(REQ, 8 * 1024 * 1024)
  if not text then return end
  last_request_id = id

  local ok_decode, payload = pcall(json_decode, text)
  local ok_exec, out
  if not ok_decode then
    ok_exec = false
    out = { row('error', 'bad json: ' .. tostring(payload)) }
  else
    ok_exec, out = execute(payload)
  end

  local header = ok_exec and 'ok\n' or 'err\n'
  -- One response file per request id. Reusing a single res.tsv meant renaming
  -- over a file the client might have open, which fails on Windows and left the
  -- answer stuck in res.tmp - a hang the client could only see as a timeout.
  local target = BASE .. '/res_' .. id .. '.tsv'
  local temporary = BASE .. '/res_' .. id .. '.tmp'
  write_file(temporary, header .. 'id\t' .. id .. '\n' .. table.concat(out))
  os.rename(temporary, target)
  if last_result_file and last_result_file ~= target then
    os.remove(last_result_file)
  end
  last_result_file = target
end

local function tick()
  local ok, error_message = xpcall(function()
    local now = reaper.time_precise()
    if last_tick > 0 then
      TICK_MS = TICK_MS * 0.9 + (now - last_tick) * 1000.0 * 0.1
    end
    last_tick = now
    TICKS = TICKS + 1
    if now - last_status > HEARTBEAT then
      last_status = now
      write_status()
    end
    handle_request()
  end, function(message)
    return tostring(message) .. '\n' .. debug.traceback()
  end)

  if not ok then
    log('TICK ERROR ' .. tostring(error_message))
  end
  reaper.defer(tick)
end

do
  log('bridge started in ' .. BASE .. ' (reaper ' .. reaper.GetAppVersion() .. ')')
  write_status()
  write_file(BASE .. '/hello.tsv', row('version', reaper.GetAppVersion())
    .. row('pwd', BASE) .. row('time', reaper.time_precise()))
  reaper.defer(tick)
end
