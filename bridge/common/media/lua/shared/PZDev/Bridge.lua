-- PZDev bridge: hot-reload Lua of a mod under development.
-- Driven from outside by a command file; nothing happens unless the file changes.
-- Dev tool only: leave the mod disabled during normal play.

PZDev = PZDev or {}

PZDev.VERSION = "0.1.0"
PZDev.SELF_ID = "PZDevBridge"
PZDev.CMD_REL = "media/pzdev.cmd"
PZDev.OUT_REL = "media/pzdev.out"

local POLL_MS = 250
local lastPoll = 0
local lastSeq = nil
local handlersAdded = false

local function trim(s)
    if s == nil then return "" end
    return (string.gsub(s, "^%s*(.-)%s*$", "%1"))
end

-- Read a whole file out of a mod's virtual folder. Returns text, nil or nil, error.
local function readAll(reader)
    if reader == nil then return nil end
    local ok, res = pcall(function()
        local parts = {}
        while true do
            local line = reader:readLine()
            if line == nil then break end
            parts[#parts + 1] = line
            if #parts > 20000 then break end
        end
        return table.concat(parts, "\n")
    end)
    pcall(function() reader:close() end)
    if not ok then return nil, tostring(res) end
    return res
end

function PZDev.readModFile(modId, rel)
    local ok, out, err = pcall(function()
        return readAll(getModFileReader(modId, rel, false))
    end)
    if not ok then return nil, tostring(out) end
    if out == nil then return nil, "nil reader for " .. tostring(rel) end
    return out, err
end

-- Zomboid-folder file, read straight off disk (no mod VFS, no caching).
function PZDev.readZomboidFile(rel)
    local ok, out, err = pcall(function()
        return readAll(getFileReader(rel, false))
    end)
    if not ok then return nil, tostring(out) end
    if out == nil then return nil, "nil reader for " .. tostring(rel) end
    return out, err
end

-- The command channel lives in <Zomboid>/pzdev/cmd.txt when it exists; the mod
-- folder copy is the fallback.
function PZDev.readChannel()
    local text = PZDev.readZomboidFile("pzdev/cmd.txt")
    if text then return text, "zomboid" end
    local t2, e2 = PZDev.readModFile(PZDev.SELF_ID, PZDev.CMD_REL)
    if t2 then return t2, "mod" end
    return nil, tostring(e2)
end

-- A repo file can sit under common/, 42/ or 42.22/. The engine merges those into
-- media/..., so strip the version folder when reading.
function PZDev.resolve(modId, rel)
    local prefix, rest = string.match(rel, "^([%w%.]+)/(.+)$")
    if prefix and (prefix == "common" or string.match(prefix, "^%d") ~= nil) then
        local t1 = PZDev.readModFile(modId, rest)
        if t1 then return t1, rest end
    end
    local t2, e2 = PZDev.readModFile(modId, rel)
    if t2 then return t2, rel end
    return nil, tostring(e2 or "unreadable")
end

local function writeOut(text)
    -- Preferences are for Zomboid-folder files; mod writer for the mod folder.
    local ok = pcall(function()
        local w = getFileWriter("pzdev/out.txt", true, false)
        if w then
            w:write(text)
            w:close()
        end
        return w ~= nil
    end)
    return ok
end

-- Runs every polled frame. Cheap when the command file is unchanged.
function PZDev.checkCommand()
    local text, source = PZDev.readChannel()
    PZDev.polls = (PZDev.polls or 0) + 1
    if PZDev.polls <= 3 then
        print("[PZDev] poll #" .. PZDev.polls .. " channel=" .. tostring(source)
            .. " len=" .. tostring(text and #text or -1))
    end
    if not text or #text == 0 then return end

    local seq, mod, files = nil, nil, nil
    for key, value in string.gmatch(text, "([%w_%.%-]+)=([^\r\n]*)") do
        if key == "seq" then seq = trim(value)
        elseif key == "mod" then mod = trim(value)
        elseif key == "files" then files = trim(value)
        end
    end
    if not seq or seq == "" or seq == lastSeq then return end
    if seq == "0" then
        -- Pristine channel after boot: remember it, run nothing.
        lastSeq = seq
        return
    end
    lastSeq = seq

    local lines = { "seq=" .. seq }
    if not mod or mod == "" or not files or files == "" then
        lines[#lines + 1] = "status=BAD_COMMAND"
        writeOut(table.concat(lines, "\n") .. "\n")
        print("[PZDev] bad command seq=" .. seq)
        return
    end

    print("[PZDev] reload seq=" .. seq .. " mod=" .. mod)
    local count, failed = 0, 0
    for raw in string.gmatch(files, "[^|]+") do
        local rel = trim(raw)
        if rel ~= "" then
            count = count + 1
            local okR, src, resolved = pcall(PZDev.resolve, mod, rel)
            if not okR then src, resolved = nil, tostring(src) end
            if not src then
                failed = failed + 1
                lines[#lines + 1] = rel .. "\tREAD\t" .. tostring(resolved)
                print("[PZDev] READ-FAIL " .. rel)
            else
                local chunk = "@" .. tostring(resolved)
                local okL, fn, lerr = pcall(loadstring, src, chunk)
                if not okL then
                    okL, fn, lerr = pcall(loadstring, src)
                    if not okL then fn, lerr = nil, tostring(fn) end
                end
                if fn == nil then
                    failed = failed + 1
                    lines[#lines + 1] = rel .. "\tSYNTAX\t" .. tostring(lerr)
                    print("[PZDev] SYNTAX " .. rel .. ": " .. tostring(lerr))
                else
                    local okE, rerr = pcall(fn)
                    if okE then
                        lines[#lines + 1] = rel .. "\tOK\t"
                        print("[PZDev] ok " .. rel)
                    else
                        failed = failed + 1
                        lines[#lines + 1] = rel .. "\tRUNTIME\t" .. tostring(rerr)
                        print("[PZDev] RUNTIME " .. rel .. ": " .. tostring(rerr))
                    end
                end
            end
        end
    end
    lines[#lines + 1] = failed > 0 and "status=FAIL" or "status=OK"
    lines[#lines + 1] = "count=" .. tostring(count)
    lines[#lines + 1] = "failed=" .. tostring(failed)
    writeOut(table.concat(lines, "\n") .. "\n")
    print("[PZDev] done seq=" .. seq .. " files=" .. tostring(count) .. " failed=" .. tostring(failed))
end

function PZDev.poll()
    local ok, err = pcall(PZDev.checkCommand)
    if not ok then
        print("[PZDev] poll error: " .. tostring(err))
    end
end

-- Facts about what the current build actually exposes. Printed once per boot.
function PZDev.selfTest()
    print("[PZDev] === self-test v" .. PZDev.VERSION .. " ===")
    local names = { "getModFileReader", "getFileReader", "getModFileWriter", "getFileWriter",
                    "loadstring", "loadstream", "reloadLuaFile", "getTimestampMs" }
    for i = 1, #names do
        local ok, t = pcall(function() return type(_G[names[i]]) end)
        print("[PZDev] global " .. names[i] .. "=" .. tostring(ok and t or "ERR"))
    end

    local probes = {
        "media/pzdev.cmd",
        "common/media/pzdev.cmd",
        "42/media/pzdev.cmd",
    }
    for i = 1, #probes do
        local text, err = PZDev.readModFile(PZDev.SELF_ID, probes[i])
        print("[PZDev] probe " .. probes[i] .. " -> " .. (text and ("OK len=" .. #text) or ("FAIL " .. tostring(err))))
    end

    local okw = writeOut("probe=" .. tostring(PZDev.VERSION) .. "\n")
    print("[PZDev] writeOut ok=" .. tostring(okw))

    -- Does the engine's own loader see the target mod at all?
    local t, e = PZDev.resolve("KnoxDocuments", "common/media/lua/shared/KCD/Config.lua")
    print("[PZDev] target read -> " .. (t and ("OK len=" .. #t) or ("FAIL " .. tostring(e))))

    local target = "media/lua/shared/KCD/Config.lua"
    local t2, e2 = PZDev.readModFile("KnoxDocuments", target)
    print("[PZDev] target read(media) -> " .. (t2 and ("OK len=" .. #t2) or ("FAIL " .. tostring(e2))))
    print("[PZDev] === self-test end ===")
end

local function hook()
    if handlersAdded then return end
    handlersAdded = true
    if Events.OnGameBoot and Events.OnGameBoot.Add then
        Events.OnGameBoot.Add(function() PZDev.selfTest() end)
    end
    if Events.OnMainMenuEnter and Events.OnMainMenuEnter.Add then
        Events.OnMainMenuEnter.Add(function() PZDev.selfTest() end)
    end
    if Events.OnTick and Events.OnTick.Add then
        Events.OnTick.Add(function() PZDev.poll() end)
    end
    if Events.OnTickEvenPaused and Events.OnTickEvenPaused.Add then
        Events.OnTickEvenPaused.Add(function()
            local now = getTimestampMs and getTimestampMs() or 0
            if now - lastPoll >= POLL_MS then
                lastPoll = now
                PZDev.poll()
            end
        end)
    end
    if Events.OnRenderTick and Events.OnRenderTick.Add then
        Events.OnRenderTick.Add(function()
            local now = getTimestampMs and getTimestampMs() or 0
            if now - lastPoll >= POLL_MS then
                lastPoll = now
                PZDev.poll()
            end
        end)
    end
end

hook()
