const API = "/api/clips";

async function jget(u) { return (await fetch(u)).json(); }
async function jpost(u, body) {
  return (await fetch(u, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  })).json();
}

async function emit(event, extra) {
  try { await jpost(API + "/metrics/events", Object.assign({ event }, extra || {})); } catch (e) {}
}

let currentTask = null;

async function loadTasks() {
  const tasks = await jget(API + "/tasks");
  const ul = document.getElementById("task-list");
  ul.innerHTML = "";
  tasks.forEach((t) => {
    const li = document.createElement("li");
    li.textContent = `${t.title || t.id} · ${t.status}${t.phase ? " / " + t.phase : ""}`;
    if (t.id === currentTask) li.classList.add("active");
    li.onclick = () => openTask(t.id);
    ul.appendChild(li);
  });
}

async function openTask(id) {
  currentTask = id;
  const segs = await jget(`${API}/tasks/${id}/segments`);
  const box = document.getElementById("segments");
  box.innerHTML = "<h2>高光候选</h2>";
  if (!segs.length) {
    box.innerHTML += '<p class="hint">尚无候选，任务可能仍在处理。</p>';
  }
  segs.forEach((s) => {
    const a = (s.assets || [])[0];
    const div = document.createElement("div");
    div.className = "seg status-" + s.status;
    const risks = (() => { try { return JSON.parse(s.risks_json || "[]"); } catch (e) { return []; } })();
    div.innerHTML =
      `<b>${s.title || "(无标题)"}</b> · 分数 ${s.score ?? "-"} · <span class="badge">${s.status}</span>` +
      `<div class="hook">${s.hook || ""}</div>` +
      `<small>${s.reason || ""}</small>` +
      (risks.length ? `<div class="risk">风险：${risks.join("、")}</div>` : "");
    const keep = document.createElement("button");
    keep.textContent = "保留";
    keep.onclick = async () => {
      if (a) await jpost(`${API}/assets/${a.id}/review`, { action: "approve" });
      await emit("clip_kept", { taskId: id, segmentId: s.id });
      openTask(id);
    };
    const del = document.createElement("button");
    del.textContent = "删除";
    del.className = "ghost";
    del.onclick = async () => {
      if (a) await jpost(`${API}/assets/${a.id}/review`, { action: "reject" });
      await emit("clip_rejected", { taskId: id, segmentId: s.id });
      openTask(id);
    };
    div.appendChild(keep);
    div.appendChild(del);
    if (a && a.previewUrl) {
      const p = document.createElement("button");
      p.textContent = "预览";
      p.className = "ghost";
      p.onclick = () => {
        document.getElementById("preview").src = a.previewUrl;
        emit("clip_viewed", { taskId: id, segmentId: s.id });
      };
      div.appendChild(p);
    }
    // 起止点微调（秒）+ 增量重渲
    const edit = document.createElement("div");
    edit.className = "edit";
    const ss = document.createElement("input");
    ss.type = "number"; ss.value = Math.round((s.start_ms || 0) / 1000); ss.title = "起(秒)"; ss.style.width = "64px";
    const ee = document.createElement("input");
    ee.type = "number"; ee.value = Math.round((s.end_ms || 0) / 1000); ee.title = "止(秒)"; ee.style.width = "64px";
    const save = document.createElement("button");
    save.textContent = "保存并重渲";
    save.onclick = async () => {
      await fetch(`${API}/segments/${s.id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ start_ms: Number(ss.value) * 1000, end_ms: Number(ee.value) * 1000 }),
      });
      if (a) {
        const rr = await jpost(`${API}/assets/${a.id}/rerender`, {});
        if (rr.previewUrl) document.getElementById("preview").src = rr.previewUrl + "?t=" + Date.now();
      }
      await emit("clip_trimmed", { taskId: id, segmentId: s.id });
      openTask(id);
    };
    edit.appendChild(ss); edit.appendChild(ee); edit.appendChild(save);
    div.appendChild(edit);
    const exp = document.createElement("button");
    exp.textContent = "导出1080";
    exp.className = "ghost";
    exp.onclick = async () => {
      if (!a) return;
      const r = await jpost(`${API}/assets/${a.id}/export`, {});
      if (r.finalUrl) window.open(r.finalUrl, "_blank");
      await emit("clip_exported", { taskId: id, segmentId: s.id });
      openTask(id);
    };
    div.appendChild(exp);
    box.appendChild(div);
  });
}

document.getElementById("create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const p = document.getElementById("source-path").value.trim();
  if (!p) return;
  await jpost(API + "/tasks", { sourceVideoPath: p, title: p.split("/").pop() });
  document.getElementById("source-path").value = "";
  loadTasks();
});

loadTasks();
setInterval(() => { loadTasks(); if (currentTask) openTask(currentTask); }, 3000);
