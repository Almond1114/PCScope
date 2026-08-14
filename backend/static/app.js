"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  devices: [],
  selectedId: localStorage.getItem("pcscope-device"),
  history: [],
  socket: null,
  reconnectTimer: null,
  installPrompt: null,
  screenOpen: false,
  historyTimer: null,
  refreshTimer: null,
};

const colors = {
  cyan: "#43e6c4",
  violet: "#a78bfa",
  blue: "#62a8ff",
  green: "#74e38f",
  amber: "#ffbd5c",
  grid: "rgba(159,190,218,.11)",
  label: "#70869a",
};

async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (response.status === 401) {
    showLogin();
    throw new Error("ログインが必要です");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
  return body;
}

function showLogin() {
  $("login-view").hidden = false;
  $("app-view").hidden = true;
  clearTimers();
  if (state.socket) state.socket.close();
}

async function showApp() {
  $("login-view").hidden = true;
  $("app-view").hidden = false;
  const version = await api("/api/version");
  $("app-version").textContent = `v${version.version}`;
  await loadDevices();
  connectSocket();
  clearTimers();
  state.refreshTimer = setInterval(loadDevices, 5000);
  state.historyTimer = setInterval(loadHistory, 30000);
}

function clearTimers() {
  clearInterval(state.refreshTimer);
  clearInterval(state.historyTimer);
}

function toast(message) {
  const element = $("toast");
  element.textContent = message;
  element.classList.add("show");
  clearTimeout(element._timer);
  element._timer = setTimeout(() => element.classList.remove("show"), 3200);
}

function percent(value) {
  return Number.isFinite(Number(value)) ? `${Math.round(Number(value))}%` : "—";
}

function setMeter(id, value) {
  const amount = Number.isFinite(Number(value)) ? Math.max(0, Math.min(Number(value), 100)) : 0;
  $(id).style.width = `${amount}%`;
}

function rate(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const units = ["B/s", "KB/s", "MB/s", "GB/s"];
  let current = Math.max(0, number);
  let index = 0;
  while (current >= 1000 && index < units.length - 1) { current /= 1000; index += 1; }
  const digits = current >= 100 || index === 0 ? 0 : current >= 10 ? 1 : 2;
  return `${current.toFixed(digits)} ${units[index]}`;
}

function duration(seconds, compact = false) {
  let value = Math.max(0, Math.round(Number(seconds) || 0));
  const days = Math.floor(value / 86400); value %= 86400;
  const hours = Math.floor(value / 3600); value %= 3600;
  const minutes = Math.floor(value / 60);
  if (days) return compact ? `${days}日 ${hours}時間` : `${days}日 ${hours}時間 ${minutes}分`;
  if (hours) return `${hours}時間 ${minutes}分`;
  return `${minutes}分`;
}

function dateTime(ms) {
  if (!ms) return "—";
  return new Intl.DateTimeFormat("ja-JP", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(new Date(ms));
}

function selectedDevice() {
  return state.devices.find((item) => item.device_id === state.selectedId) || null;
}

async function loadDevices() {
  try {
    const { devices } = await api("/api/devices");
    state.devices = devices;
    if (!devices.length) {
      $("empty-state").hidden = false;
      $("dashboard-content").hidden = true;
      $("device-select").replaceChildren();
      return;
    }
    $("empty-state").hidden = true;
    $("dashboard-content").hidden = false;
    if (!devices.some((item) => item.device_id === state.selectedId)) state.selectedId = devices[0].device_id;
    localStorage.setItem("pcscope-device", state.selectedId);
    renderDeviceOptions();
    renderDevice(selectedDevice());
  } catch (error) {
    if (!$("app-view").hidden) toast(error.message);
  }
}

function renderDeviceOptions() {
  const select = $("device-select");
  const existing = select.value;
  select.replaceChildren();
  for (const device of state.devices) {
    const option = document.createElement("option");
    option.value = device.device_id;
    option.textContent = `${device.online ? "●" : "○"} ${device.name}`;
    option.selected = device.device_id === state.selectedId;
    select.append(option);
  }
  if (existing !== state.selectedId) loadHistory();
}

function renderDevice(device) {
  if (!device) return;
  const latest = device.latest || {};
  $("device-name").textContent = device.name;
  $("device-platform").textContent = `${device.platform} · Agent ${device.agent_version}`;
  $("online-dot").classList.toggle("online", Boolean(device.online));
  $("online-text").textContent = device.online ? "オンライン" : "オフライン";
  $("last-update").textContent = dateTime(device.last_seen);
  $("cpu-value").textContent = percent(latest.cpu_percent);
  $("gpu-value").textContent = percent(latest.gpu_percent);
  $("memory-value").textContent = percent(latest.memory_percent);
  setMeter("cpu-meter", latest.cpu_percent);
  setMeter("gpu-meter", latest.gpu_percent);
  setMeter("memory-meter", latest.memory_percent);
  $("gpu-detail").textContent = `温度 ${Number.isFinite(Number(latest.gpu_temperature)) ? `${Math.round(latest.gpu_temperature)}℃` : "—"}`;
  const today = new Date().toLocaleDateString("sv-SE");
  const todayUsage = (device.daily_usage || []).find((item) => item.day === today)?.active_seconds || 0;
  $("screen-time-value").textContent = duration(todayUsage, true);
  $("activity-detail").textContent = latest.active ? "操作中" : `アイドル ${duration(latest.idle_seconds || 0, true)}`;
  $("uptime-value").textContent = duration(latest.uptime_seconds || 0, true);
  $("boot-time-detail").textContent = `起動 ${dateTime((device.boot_time || 0) * 1000)}`;
  $("boot-count-value").textContent = `${device.boot_count ?? 0} 回`;
  $("disk-read-value").textContent = rate(latest.disk_read_bps);
  $("disk-write-value").textContent = rate(latest.disk_write_bps);
  $("wifi-rx-value").textContent = rate(latest.wifi_rx_bps);
  $("wifi-tx-value").textContent = rate(latest.wifi_tx_bps);
  $("wifi-name").textContent = latest.wifi_name || "NETWORK";
  $("wifi-signal").textContent = `信号強度 ${percent(latest.wifi_signal)}`;
  const screenButton = $("screen-button");
  screenButton.disabled = !device.online || !device.screen_allowed;
  screenButton.textContent = !device.screen_allowed ? "画面共有は無効" : device.online ? "画面を見る" : "PCはオフライン";
  renderUsage(device.daily_usage || []);
}

async function loadHistory() {
  if (!state.selectedId || $("app-view").hidden) return;
  try {
    const result = await api(`/api/devices/${encodeURIComponent(state.selectedId)}/history?minutes=60`);
    if (result.device_id !== state.selectedId) return;
    state.history = result.history;
    drawCharts();
  } catch (error) {
    console.warn(error);
  }
}

function renderUsage(items) {
  const lookup = new Map(items.map((item) => [item.day, Number(item.active_seconds) || 0]));
  const days = [];
  for (let offset = 13; offset >= 0; offset -= 1) {
    const day = new Date();
    day.setHours(12, 0, 0, 0);
    day.setDate(day.getDate() - offset);
    const key = day.toLocaleDateString("sv-SE");
    days.push({ key, label: `${day.getMonth() + 1}/${day.getDate()}`, seconds: lookup.get(key) || 0 });
  }
  const max = Math.max(3600, ...days.map((item) => item.seconds));
  const container = $("usage-bars");
  container.replaceChildren();
  for (const item of days) {
    const column = document.createElement("div");
    column.className = "usage-column";
    column.title = `${item.label}: ${duration(item.seconds)}`;
    const wrap = document.createElement("div");
    wrap.className = "usage-bar-wrap";
    const bar = document.createElement("div");
    bar.className = "usage-bar";
    bar.style.height = `${Math.max(2, item.seconds / max * 100)}%`;
    const label = document.createElement("small");
    label.textContent = item.label;
    wrap.append(bar); column.append(wrap, label); container.append(column);
  }
  const total = days.reduce((sum, item) => sum + item.seconds, 0);
  $("usage-total").textContent = `合計 ${duration(total)}`;
}

function drawLineChart(canvas, series, options = {}) {
  const box = canvas.getBoundingClientRect();
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.max(300, Math.floor(box.width * ratio));
  canvas.height = Math.floor((options.height || 230) * ratio);
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  const width = canvas.width / ratio;
  const height = canvas.height / ratio;
  const pad = { left: 38, right: 10, top: 10, bottom: 24 };
  const chartW = width - pad.left - pad.right;
  const chartH = height - pad.top - pad.bottom;
  const values = series.flatMap((item) => item.values.filter(Number.isFinite));
  const maxValue = options.max || Math.max(options.minMax || 1, ...values, 1);
  ctx.clearRect(0, 0, width, height);
  ctx.font = "10px Segoe UI";
  ctx.textAlign = "right";
  ctx.fillStyle = colors.label;
  ctx.strokeStyle = colors.grid;
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i += 1) {
    const y = pad.top + chartH * i / 4;
    ctx.beginPath(); ctx.moveTo(pad.left, y); ctx.lineTo(width - pad.right, y); ctx.stroke();
    const value = maxValue * (1 - i / 4);
    ctx.fillText(options.valueLabel ? options.valueLabel(value) : `${Math.round(value)}`, pad.left - 7, y + 3);
  }
  const count = Math.max(2, ...series.map((item) => item.values.length));
  for (const item of series) {
    if (!item.values.length) continue;
    ctx.beginPath();
    ctx.strokeStyle = item.color;
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    item.values.forEach((raw, index) => {
      const value = Number.isFinite(raw) ? raw : 0;
      const x = pad.left + chartW * index / (count - 1);
      const y = pad.top + chartH * (1 - Math.max(0, Math.min(value / maxValue, 1)));
      if (index === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
  }
  ctx.textAlign = "left";
  ctx.fillStyle = colors.label;
  ctx.fillText("60分前", pad.left, height - 5);
  ctx.textAlign = "right";
  ctx.fillText("現在", width - pad.right, height - 5);
}

function drawCharts() {
  const rows = state.history.slice(-900);
  drawLineChart($("performance-chart"), [
    { color: colors.cyan, values: rows.map((item) => Number(item.cpu_percent)) },
    { color: colors.violet, values: rows.map((item) => Number(item.gpu_percent)) },
    { color: colors.blue, values: rows.map((item) => Number(item.memory_percent)) },
  ], { max: 100, valueLabel: (value) => `${Math.round(value)}%` });
  const ioSeries = [
    { color: colors.green, values: rows.map((item) => Number(item.disk_read_bps)) },
    { color: colors.amber, values: rows.map((item) => Number(item.disk_write_bps)) },
    { color: colors.cyan, values: rows.map((item) => Number(item.wifi_rx_bps)) },
  ];
  const maxIo = Math.max(1024, ...ioSeries.flatMap((item) => item.values.filter(Number.isFinite)));
  drawLineChart($("io-chart"), ioSeries, { max: maxIo, valueLabel: rate });
}

function connectSocket() {
  clearTimeout(state.reconnectTimer);
  if (state.socket && state.socket.readyState <= 1) return;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/ws/viewer`);
  state.socket = socket;
  socket.addEventListener("open", () => {
    if (state.selectedId) socket.send(JSON.stringify({ type: "subscribe", device_id: state.selectedId }));
  });
  socket.addEventListener("message", (event) => {
    let message;
    try { message = JSON.parse(event.data); } catch { return; }
    if (message.type === "telemetry" && message.device_id === state.selectedId) {
      const device = selectedDevice();
      if (device) {
        device.latest = message.data;
        device.last_seen = Date.now();
        device.online = true;
        state.history.push(message.data);
        if (state.history.length > 1200) state.history.shift();
        renderDevice(device);
        drawCharts();
      }
    } else if (message.type === "screen.frame" && state.screenOpen && message.device_id === state.selectedId) {
      $("screen-image").src = `data:image/jpeg;base64,${message.jpeg}`;
      $("screen-placeholder").hidden = true;
      $("screen-status").textContent = `${message.width || "—"} × ${message.height || "—"}`;
    } else if (message.type === "screen.status" && message.device_id === state.selectedId) {
      $("screen-status").textContent = message.message || (message.active ? "共有中" : "停止");
      if (!message.active && state.screenOpen && message.message) toast(message.message);
    } else if (message.type === "device.online" || message.type === "device.offline") {
      loadDevices();
    } else if (message.type === "error") {
      toast(message.message || "接続エラー");
      if (state.screenOpen) closeScreen();
    }
  });
  socket.addEventListener("close", () => {
    if (!$("app-view").hidden) state.reconnectTimer = setTimeout(connectSocket, 2500);
  });
}

function sendSocket(message) {
  if (!state.socket || state.socket.readyState !== WebSocket.OPEN) {
    toast("リアルタイム接続を再接続しています");
    connectSocket();
    return false;
  }
  state.socket.send(JSON.stringify(message));
  return true;
}

function openScreen() {
  const device = selectedDevice();
  if (!device || !device.online || !device.screen_allowed) return;
  state.screenOpen = true;
  $("screen-device-name").textContent = device.name;
  $("screen-status").textContent = "接続中…";
  $("screen-image").removeAttribute("src");
  $("screen-placeholder").hidden = false;
  $("screen-dialog").showModal();
  if (!sendSocket({ type: "screen.start", device_id: device.device_id })) closeScreen();
}

function closeScreen() {
  if (state.screenOpen && state.selectedId) sendSocket({ type: "screen.stop", device_id: state.selectedId });
  state.screenOpen = false;
  const dialog = $("screen-dialog");
  if (dialog.open) dialog.close();
  $("screen-image").removeAttribute("src");
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").textContent = "";
  const button = event.submitter;
  button.disabled = true;
  try {
    await api("/api/login", { method: "POST", body: JSON.stringify({ password: $("password").value }) });
    $("password").value = "";
    await showApp();
  } catch (error) {
    $("login-error").textContent = error.message === "Wrong password" ? "パスワードが違います" : error.message;
  } finally {
    button.disabled = false;
  }
});

$("password-toggle").addEventListener("click", () => {
  const field = $("password");
  field.type = field.type === "password" ? "text" : "password";
  $("password-toggle").textContent = field.type === "password" ? "表示" : "隠す";
});

$("logout-button").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" }).catch(() => {});
  showLogin();
});

$("device-select").addEventListener("change", (event) => {
  if (state.screenOpen) closeScreen();
  state.selectedId = event.target.value;
  localStorage.setItem("pcscope-device", state.selectedId);
  renderDevice(selectedDevice());
  loadHistory();
  sendSocket({ type: "subscribe", device_id: state.selectedId });
});

$("screen-button").addEventListener("click", openScreen);
$("screen-close").addEventListener("click", closeScreen);
$("screen-dialog").addEventListener("cancel", (event) => { event.preventDefault(); closeScreen(); });
window.addEventListener("resize", () => requestAnimationFrame(drawCharts));

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  state.installPrompt = event;
  $("install-button").hidden = false;
});

$("install-button").addEventListener("click", async () => {
  if (!state.installPrompt) return;
  state.installPrompt.prompt();
  await state.installPrompt.userChoice;
  state.installPrompt = null;
  $("install-button").hidden = true;
});

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(console.warn);

(async () => {
  try {
    await api("/api/me");
    await showApp();
  } catch {
    showLogin();
  }
})();

