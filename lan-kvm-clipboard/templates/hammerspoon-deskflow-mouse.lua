-- Deskflow macOS 客户端鼠标侧键与中键手势映射（Hammerspoon）
-- 特性：
--   1. 仅在 macOS 本地运行 Deskflow 时生效，光标回到主控机（如 Windows）后完全无影响。
--   2. 不依赖物理直连 HID 鼠标，可稳定接管 Deskflow 注入的虚拟鼠标事件。
-- 默认映射（可按实际鼠标按键编号或通过菜单栏一键调整）：
--   按下滚轮（中键，编号 2） -> 打开/关闭调度中心（替代触控板四指向上）
--   下侧键（编号 3）         -> 切换到左边桌面
--   上侧键（编号 4）         -> 切换到右边桌面
--
-- 使用方法：
--   - 若本机尚无 ~/.hammerspoon/init.lua：直接复制本文件为 ~/.hammerspoon/init.lua
--   - 若已有 ~/.hammerspoon/init.lua：将本文件复制到 ~/.hammerspoon/deskflow-mouse.lua，
--     并在现有 init.lua 末尾添加：require("deskflow-mouse")

local enabled = true
local swapSideButtons = false
local debugAlert = false
local debugLog = false

local BUTTON_MIDDLE = 2
local BUTTON_SIDE_DOWN = 3
local BUTTON_SIDE_UP = 4

local deskflowRunning = false

local function refreshDeskflowStatus()
  deskflowRunning = (hs.application.get("Deskflow") ~= nil)
end

refreshDeskflowStatus()
local statusTimer = hs.timer.doEvery(2, refreshDeskflowStatus)

local function logEvent(msg)
  if not debugLog then return end
  local tmpDir = os.getenv("TMPDIR") or "/tmp/"
  local logPath = tmpDir .. "hs_deskflow_mouse.log"
  local f = io.open(logPath, "a")
  if f then
    f:write(os.date("%H:%M:%S ") .. msg .. "\n")
    f:close()
  end
end

-- 发送带 ctrl + fn 标志的方向键，稳定触发 macOS 原生左/右切换桌面快捷键
local function sendSwitchSpace(direction)
  local keycode = (direction == "left") and 123 or 124
  local flags = { ctrl = true, fn = true }
  local down = hs.eventtap.event.newKeyEvent(keycode, true)
  down:setFlags(flags)
  down:post()

  hs.timer.doAfter(0.03, function()
    local up = hs.eventtap.event.newKeyEvent(keycode, false)
    up:setFlags(flags)
    up:post()
  end)
end

local function triggerAction(btn)
  local leftBtn = swapSideButtons and BUTTON_SIDE_UP or BUTTON_SIDE_DOWN
  local rightBtn = swapSideButtons and BUTTON_SIDE_DOWN or BUTTON_SIDE_UP

  if btn == BUTTON_MIDDLE then
    -- 直接唤起/关闭原生调度中心（替代四指向上）
    hs.spaces.toggleMissionControl()
    logEvent("triggered toggleMissionControl")
    return true
  elseif btn == leftBtn then
    sendSwitchSpace("left")
    logEvent("triggered switchSpace left")
    return true
  elseif btn == rightBtn then
    sendSwitchSpace("right")
    logEvent("triggered switchSpace right")
    return true
  end
  return false
end

local mouseTap = hs.eventtap.new(
  {
    hs.eventtap.event.types.otherMouseDown,
    hs.eventtap.event.types.otherMouseUp,
  },
  function(e)
    local btn = e:getProperty(hs.eventtap.event.properties.mouseEventButtonNumber)
    local evType = e:getType()

    if evType == hs.eventtap.event.types.otherMouseDown then
      logEvent(string.format("otherMouseDown btn=%s deskflow=%s enabled=%s", tostring(btn), tostring(deskflowRunning), tostring(enabled)))
      if debugAlert then
        hs.alert.show("检测到鼠标按键编号: " .. tostring(btn), 1.5)
      end
    end

    if not enabled or not deskflowRunning then
      return false
    end

    if btn ~= BUTTON_MIDDLE and btn ~= BUTTON_SIDE_DOWN and btn ~= BUTTON_SIDE_UP then
      return false
    end

    if evType == hs.eventtap.event.types.otherMouseDown then
      hs.timer.doAfter(0.01, function()
        triggerAction(btn)
      end)
    end

    -- 同时拦截 Down 与 Up，避免浏览器等应用触发原生中键或前进/后退
    return true
  end
)

mouseTap:start()

-- 看门狗：防止系统休眠或瞬时卡顿后 eventtap 自动停用
local watchdogTimer = hs.timer.doEvery(10, function()
  if enabled and mouseTap and not mouseTap:isEnabled() then
    mouseTap:start()
  end
end)

-- 菜单栏快捷开关（若刘海屏遮挡，可通过 Hammerspoon 菜单或直接修改上方默认值调整）
local menu = hs.menubar.new()
local function updateMenu()
  if not menu then return end
  menu:setTitle(enabled and "🖱️" or "🖱️✕")
  menu:setMenu(function()
    refreshDeskflowStatus()
    local leftLabel = swapSideButtons and "编号 4" or "编号 3"
    local rightLabel = swapSideButtons and "编号 3" or "编号 4"
    return {
      {
        title = deskflowRunning and "状态：Deskflow 运行中（映射已启用）" or "状态：未运行 Deskflow（自动休眠）",
        disabled = true,
      },
      { title = "-" },
      {
        title = "启用鼠标桌面切换映射",
        checked = enabled,
        fn = function()
          enabled = not enabled
          updateMenu()
        end,
      },
      {
        title = "互换上下侧键（当前 左=" .. leftLabel .. " / 右=" .. rightLabel .. "）",
        checked = swapSideButtons,
        fn = function()
          swapSideButtons = not swapSideButtons
          updateMenu()
        end,
      },
      {
        title = "显示按键编号气泡（调试）",
        checked = debugAlert,
        fn = function()
          debugAlert = not debugAlert
          updateMenu()
        end,
      },
      { title = "-" },
      {
        title = "重新加载配置",
        fn = function() hs.reload() end,
      },
    }
  end)
end

updateMenu()
logEvent("Hammerspoon Deskflow mouse script loaded")
hs.alert.show("Deskflow 鼠标切换桌面已就绪", 1.5)
