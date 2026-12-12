-- Load an instrument into the Kontakt instance that runs this script.
--
-- Kontakt 8 ships a Lua API for exactly this: `Kontakt.load_instrument(path)`.
-- It can only run inside Kontakt (its menu: "Run Lua script…" = F11), because
-- the instrument list is plugin state, not host state - REAPER has no setter
-- for it. So the host side of ReaMind writes a script like this and triggers
-- F11 once; everything after that is reproducible.

local path = 'D:/DOCU/GentlemenLib/The Gentleman Library/Instruments/The Gentleman.nki'

local ok, slot = pcall(Kontakt.load_instrument, path)
if ok then
  print('ReaMind: loaded ' .. path .. ' into slot ' .. tostring(slot))
else
  print('ReaMind: load failed: ' .. tostring(slot))
end
