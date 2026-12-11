// This page uses the same HTTP contract as the demo script and Swagger UI.
const byId = (id) => document.getElementById(id);
const dateTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC", day: "2-digit", month: "short", year: "numeric",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
});
const weekday = new Intl.DateTimeFormat("en-GB", { weekday: "short", timeZone: "UTC" });
const utc = (timestamp) => dateTime.format(new Date(timestamp)) + " UTC";
let selectedCode = "";
let lastCreatedCode = "";
let pendingCode = "";
let teamKey = "";
let lookupSequence = 0;
let cooldownTimer;
let cooldownUntil = 0;

function message(id, text = "", error = false) {
  const node = byId(id);
  node.textContent = text;
  node.classList.toggle("error", error);
  node.hidden = !text;
}

function apiError(body) {
  if (Array.isArray(body.detail)) {
    return body.detail.map((item) => {
      const name = item.loc?.at(-1);
      const field = name === "url" ? "Destination URL" : name === "custom_code" ? "Custom code" : "Input";
      return field + " · " + item.msg.replace(/^Value error, /, "");
    }).join(" ");
  }
  return typeof body.detail === "string" ? body.detail : "The request could not be completed.";
}

async function send(path, options = {}) {
  const response = await fetch(path, { cache: "no-store", ...options });
  const type = response.headers.get("content-type") || "";
  const body = type.includes("application/json") ? await response.json() : {};
  return { response, body };
}

function beginCooldown(seconds) {
  clearInterval(cooldownTimer);
  cooldownUntil = Date.now() + seconds * 1000;
  const button = byId("create-button");
  button.disabled = true;
  function tick() {
    const left = Math.ceil((cooldownUntil - Date.now()) / 1000);
    if (left > 0) {
      button.textContent = "Try again in " + left + "s";
    } else {
      clearInterval(cooldownTimer);
      button.disabled = false;
      button.textContent = "Create link →";
      message("create-message", "You can create another link now.");
    }
  }
  tick();
  cooldownTimer = setInterval(tick, 250);
}

function showShareLink(record) {
  byId("share-url").value = record.short_url;
  byId("share-url").title = record.short_url;
  byId("open").href = record.short_url;
  byId("result-label").textContent = record.code === lastCreatedCode ? "Your short link" : "Selected short link";
  byId("created-result").hidden = false;
}

byId("create-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (byId("create-button").disabled) return;
  const url = byId("destination").value.trim();
  const code = byId("custom-code").value.trim();
  const data = code ? { url, custom_code: code } : { url };
  byId("create-button").disabled = true;
  message("create-message");
  try {
    const { response, body } = await send("/api/links", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data)
    });
    if (response.status === 429) {
      const reason = body.limit === "attempts"
        ? "Too many attempts in the last minute."
        : "Five links created in the last minute.";
      message("create-message", reason + " Existing links keep working.", true);
      beginCooldown(Number(response.headers.get("Retry-After") || body.retry_after_seconds || 60));
    } else if (!response.ok) {
      message("create-message", apiError(body), true);
    } else {
      lastCreatedCode = body.code;
      showShareLink(body);
      byId("lookup-code").value = body.code;
      message("create-message");
      await lookup(body.code);
    }
  } catch {
    message("create-message", "Could not reach Linkroom. Check your connection and try again.", true);
  } finally {
    if (Date.now() >= cooldownUntil) byId("create-button").disabled = false;
  }
});

byId("copy").addEventListener("click", async () => {
  const input = byId("share-url");
  try {
    await navigator.clipboard.writeText(input.value);
    message("create-message", "Short link copied.");
  } catch {
    input.focus();
    input.select();
    message("create-message", "Short link selected. Use your device’s copy command.");
  }
});

function drawChart(days) {
  const peak = Math.max(1, ...days.map((day) => day.clicks));
  const step = Math.max(1, Math.ceil(peak / 4));
  const top = 4 * step;
  const scale = byId("scale");
  const bars = byId("bars");
  const values = byId("chart-values");
  scale.replaceChildren();
  bars.replaceChildren();
  values.replaceChildren();
  for (let n = 4; n >= 0; n--) {
    const tick = document.createElement("span");
    tick.textContent = String(n * step);
    scale.append(tick);
  }
  for (const day of days) {
    const col = document.createElement("div");
    const track = document.createElement("div");
    const bar = document.createElement("div");
    const label = document.createElement("span");
    const item = document.createElement("li");
    col.className = "day";
    track.className = "track";
    bar.className = "bar";
    label.className = "day-label";
    bar.style.height = (100 * day.clicks / top) + "%";
    label.textContent = weekday.format(new Date(day.date + "T00:00:00Z"));
    col.title = day.date + " · " + day.clicks + " clicks";
    item.textContent = col.title;
    track.append(bar);
    col.append(track, label);
    bars.append(col);
    values.append(item);
  }
}

function render(stats) {
  showShareLink(stats);
  byId("empty-insights").hidden = true;
  byId("stats").hidden = false;
  byId("selected-code").textContent = stats.code;
  byId("selected-url").textContent = stats.original_url;
  byId("selected-created").dateTime = stats.created_at;
  byId("selected-created").textContent = utc(stats.created_at);
  byId("total").textContent = stats.total_clicks.toLocaleString();
  byId("last").textContent = stats.last_accessed_at ? utc(stats.last_accessed_at) : "Never";
  drawChart(stats.daily_clicks);
  byId("no-visits").hidden = stats.recent_accesses.length > 0;
  byId("recent-count").textContent = stats.recent_accesses.length ? "Latest " + stats.recent_accesses.length : "";
  const list = byId("visit-list");
  list.replaceChildren();
  for (const timestamp of stats.recent_accesses) {
    const row = document.createElement("li");
    const time = document.createElement("time");
    time.dateTime = timestamp;
    time.textContent = utc(timestamp);
    time.title = timestamp;
    row.append(time);
    list.append(row);
  }
}

async function lookup(code) {
  if (!code) return;
  const sequence = ++lookupSequence;
  const changed = selectedCode !== code;
  pendingCode = code;
  if (changed) {
    byId("stats").hidden = true;
    selectedCode = "";
  }
  byId("empty-insights").hidden = true;
  byId("unlock-form").hidden = true;
  message("stats-message", "Loading insights…");
  try {
    const { response, body } = await send("/api/links/" + encodeURIComponent(code) + "/stats", {
      headers: teamKey ? { "X-Team-Key": teamKey } : {}
    });
    if (sequence !== lookupSequence) return;
    if (!response.ok) {
      if (response.status === 401) {
        teamKey = "";
        byId("stats").hidden = true;
        byId("unlock-form").hidden = false;
        byId("team-key").focus();
      }
      message("stats-message", apiError(body), true);
      return;
    }
    selectedCode = body.code;  // The server's lowercase form of what was typed.
    render(body);
    message("stats-message");
    const url = new URL(location.href);
    url.searchParams.set("code", body.code);
    history.replaceState(null, "", url);
  } catch {
    if (sequence === lookupSequence) message("stats-message", "Could not load insights. Please retry.", true);
  }
}

byId("lookup-form").addEventListener("submit", (event) => {
  event.preventDefault();
  lookup(byId("lookup-code").value.trim());
});
byId("refresh").addEventListener("click", () => lookup(selectedCode));
byId("unlock-form").addEventListener("submit", (event) => {
  event.preventDefault();
  teamKey = byId("team-key").value;
  byId("team-key").value = "";
  lookup(pendingCode);
});
const bookmarked = new URLSearchParams(location.search).get("code");
if (bookmarked) {
  byId("lookup-code").value = bookmarked;
  lookup(bookmarked);
}
