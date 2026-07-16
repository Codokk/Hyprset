-- ═══════════════════════════════════════════════════════════════════════════
--   Hyprset theme loader · Lua-config Hyprland only
--
--   Seeded into ~/.config/hypr/hyprset/theme-loader.lua and dofile'd from
--   the LAST line of hyprland.lua (Hyprset appends that line on a fresh
--   install) so the active theme overrides the base config. Because this
--   file is part of the normal config load, the `hyprctl reload` a theme
--   switch runs rebuilds the theme's binds and rules from scratch —
--   nothing stale survives from the previous theme.
--
--   Stock (conf-parser) Hyprland never reads this file — there the same
--   role is played by the starter hyprland.conf the package seeds.
-- ═══════════════════════════════════════════════════════════════════════════

local CONFIG = os.getenv("XDG_CONFIG_HOME") or (os.getenv("HOME") .. "/.config")
local HYPRSET = CONFIG .. "/hypr/hyprset"
local DEFAULT_THEME = "hyprset"

local function active_theme()
    local f = io.open(HYPRSET .. "/.active-theme", "r")
    if not f then return DEFAULT_THEME end
    local theme = f:read("*l")
    f:close()
    if theme == nil or theme == "" then return DEFAULT_THEME end
    return theme
end

local theme = active_theme()
local path = HYPRSET .. "/themes/" .. theme .. "/hypr-conf.lua"

local ok, err = pcall(dofile, path)
if not ok then
    hl.notification.create({
        text = "Hyprset theme '" .. theme .. "' failed: " .. tostring(err),
        timeout = 6000,
        icon = "error",
    })
end

-- ── Per-theme overrides saved from Hyprset ───────────────────────────────────
-- hypr-settings.conf lines written by the settings pages' "Update Theme"
-- button, applied after hypr-conf.lua so user tweaks win over the theme's
-- authored look. Six line shapes:
--   section:sub:option=value          → hl.config
--   device[name]:option=value         → hl.device (per-device overrides)
--   gesture=fingers,horizontal,workspace | off  → hl.gesture
--   setcursor=theme size              → hyprctl setcursor
--   bezier:<name>={ x0, y0, x1, y1 }  → hl.curve
--   animation:<leaf>={ enabled=... }  → hl.animation
-- Values starting with "{" are Lua table literals (gradients are
-- { colors = {...}, angle = N }). Curves apply before animations so a
-- leaf can reference a curve persisted in the same file.
local function parse_value(val)
    if val:match("^%s*{") then
        local chunk = load("return " .. val)
        local vok, tbl = pcall(chunk)
        if vok and type(tbl) == "table" then return tbl end
        return nil
    end
    if val == "true" then return true end
    if val == "false" then return false end
    if tonumber(val) then return tonumber(val) end
    return (val:gsub('^"(.*)"$', '%1'))
end

local function apply_saved_settings()
    local f = io.open(HYPRSET .. "/themes/" .. theme .. "/hypr-settings.conf", "r")
    if not f then return end
    local cfg, devices, curves, anims = {}, {}, {}, {}
    local gesture, setcursor
    for line in f:lines() do
        local key, val = line:match("^([^#=][^=]*)=(.+)$")
        if key then
            local dev, opt = key:match("^device%[(.+)%]:([%w_]+)$")
            local curve = key:match("^bezier:([%w_%-]+)$")
            local leaf = key:match("^animation:([%w_]+)$")
            if dev then
                devices[dev] = devices[dev] or { name = dev }
                devices[dev][opt] = parse_value(val)
            elseif curve then
                curves[curve] = parse_value(val)
            elseif leaf then
                anims[leaf] = parse_value(val)
            elseif key == "gesture" then
                gesture = parse_value(val)
            elseif key == "setcursor" then
                setcursor = parse_value(val)
            elseif key:match("^[%w_:%.]+$") then
                local node = cfg
                local parts = {}
                for part in key:gmatch("[^:]+") do parts[#parts + 1] = part end
                for i = 1, #parts - 1 do
                    node[parts[i]] = node[parts[i]] or {}
                    node = node[parts[i]]
                end
                node[parts[#parts]] = parse_value(val)
            end
        end
    end
    f:close()
    local function try(fn, ...)
        local sok, serr = pcall(fn, ...)
        if not sok then
            hl.notification.create({
                text = "Hyprset saved settings for '" .. theme .. "' failed: " .. tostring(serr),
                timeout = 6000,
                icon = "error",
            })
        end
    end
    for name, p in pairs(curves) do
        if type(p) == "table" then
            try(hl.curve, name, { type = "bezier",
                                  points = { {p[1], p[2]}, {p[3], p[4]} } })
        end
    end
    for leaf, props in pairs(anims) do
        if type(props) == "table" then
            props.leaf = leaf
            try(hl.animation, props)
        end
    end
    if next(cfg) ~= nil then try(hl.config, cfg) end
    for _, dev in pairs(devices) do try(hl.device, dev) end
    if gesture ~= nil then
        -- the settings app owns the horizontal workspace swipe: drop the
        -- base config's gesture, then re-add the persisted one (if any)
        for fingers = 3, 5 do
            pcall(hl.gesture, { fingers = fingers, direction = "horizontal", action = "unset" })
        end
        local fingers = tostring(gesture):match("^(%d+),")
        if fingers then
            try(hl.gesture, { fingers = tonumber(fingers), direction = "horizontal", action = "workspace" })
        end
    end
    if setcursor and setcursor ~= "" then
        hl.exec_cmd("hyprctl setcursor " .. setcursor)
    end
end
apply_saved_settings()
