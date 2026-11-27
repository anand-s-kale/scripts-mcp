// The launcher opens http://127.0.0.1:<port>/#token=<token>. The fragment is never sent
// to the server, so the token never appears in served HTML (blocks DNS-rebinding theft).
function readLaunchToken() {
  const m = /(?:^#|&)token=([^&]+)/.exec(window.location.hash || "");
  if (m) {
    const tok = decodeURIComponent(m[1]);
    try { sessionStorage.setItem("scriptsToken", tok); } catch (e) { /* storage blocked */ }
    history.replaceState(null, "", window.location.pathname + window.location.search);
    return tok;
  }
  try { return sessionStorage.getItem("scriptsToken") || ""; } catch (e) { return ""; }
}
const TOKEN = readLaunchToken();
let activeCollection = "";

async function api(path, opts = {}) {
  const headers = Object.assign({ "X-Scripts-Token": TOKEN, "Content-Type": "application/json" }, opts.headers || {});
  const resp = await fetch(path, Object.assign({}, opts, { headers }));
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

function showView(name) {
  document.querySelectorAll(".view").forEach(el => el.classList.remove("active"));
  document.getElementById(`view-${name}`).classList.add("active");
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.view === name));
}

async function loadCollections() {
  const cols = await api("/api/collections");
  const root = document.getElementById("collections-list");
  root.innerHTML = `<div class="col-item" data-col=""><span>All</span><span></span></div>` +
    cols.map(c => `<div class="col-item" data-col="${c.collection}"><span>${c.collection}</span><span>${c.count}</span></div>`).join("");
  root.querySelectorAll(".col-item").forEach(el => {
    el.onclick = () => { activeCollection = el.dataset.col; showView("library"); loadLibrary(); };
  });
}

async function loadLibrary() {
  const q = document.getElementById("search-input").value.trim();
  const trust = document.getElementById("trust-filter").value;
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (activeCollection) params.set("collection", activeCollection);
  if (trust) params.set("trust", trust);
  const scripts = await api(`/api/scripts?${params.toString()}`);
  const root = document.getElementById("scripts-list");
  root.innerHTML = scripts.map(s => `
    <div class="card">
      <h3 data-id="${s.id}">${s.title}</h3>
      <div class="meta-row">
        <span class="badge ${s.trust}">${s.trust}</span>
        <span>${s.language}</span>
        <span>${s.lines} lines</span>
        <span>rate ${Math.round((s.success_rate || 0) * 100)}%</span>
      </div>
      <div style="font-size:13px;color:var(--muted)">${s.description}</div>
    </div>
  `).join("") || "<p>No scripts found.</p>";
  root.querySelectorAll("h3").forEach(h => { h.onclick = () => openDetail(h.dataset.id); });
}

async function openDetail(id) {
  const data = await api(`/api/scripts/${id}`);
  const m = data.meta;
  showView("detail");
  const root = document.getElementById("detail-content");
  root.innerHTML = `
    <h2>${m.title} <span class="badge ${m.trust}">${m.trust}</span></h2>
    <p>${m.description}</p>
    <div class="meta-row">
      <button class="secondary" onclick="setTrust('${m.id}','trusted')">Trust</button>
      <button class="secondary" onclick="setTrust('${m.id}','deprecated')">Deprecate</button>
      <button class="danger" onclick="setTrust('${m.id}','broken')">Mark Broken</button>
      <button class="secondary" onclick="openFolder('${m.id}')">Open Folder</button>
    </div>
    ${m.pending ? `
    <div class="pending-box">
      <h3>Pending v${m.pending.ver} (not served to agents until you approve)</h3>
      <p>Saved by ${escapeHtml(m.pending.source || "an agent")} at ${escapeHtml(m.pending.created_at)}</p>
      <div class="meta-row">
        <button onclick="decidePending('${m.id}','approve')">Approve v${m.pending.ver}</button>
        <button class="danger" onclick="decidePending('${m.id}','reject')">Reject</button>
      </div>
      <pre>${escapeHtml(data.pending_diff)}</pre>
    </div>` : ""}
    <h3>Code (v${data.active_version})</h3>
    <pre>${escapeHtml(data.code)}</pre>
  `;
}

window.decidePending = async (id, action) => {
  await api(`/api/scripts/${id}/pending/${action}`, { method: "POST" });
  await openDetail(id);
};

window.setTrust = async (id, trust) => {
  await api(`/api/scripts/${id}/status`, { method: "POST", body: JSON.stringify({ trust }) });
  await openDetail(id);
  await loadCollections();
};

window.openFolder = async (id) => {
  await api(`/api/scripts/${id}/open-folder`, { method: "POST" });
};

async function loadInbox() {
  const items = await api("/api/inbox");
  const root = document.getElementById("inbox-list");
  root.innerHTML = items.map(it => `
    <div class="card">
      <strong>${it.id} (${it.filename})</strong>
      <pre>${escapeHtml(it.code.slice(0, 1200))}</pre>
      <div class="meta-row">
        <button class="primary" onclick="approveInbox('${it.id}')">Approve &amp; Trust</button>
        <button class="danger" onclick="rejectInbox('${it.id}')">Reject</button>
      </div>
    </div>
  `).join("") || "<p>Inbox is empty.</p>";
}

window.approveInbox = async (id) => {
  await api(`/api/inbox/${id}/approve`, { method: "POST", body: JSON.stringify({ title: id, description: "Approved from Inbox", collection: "misc" }) });
  await loadInbox();
  await loadCollections();
};

window.rejectInbox = async (id) => {
  await api(`/api/inbox/${id}/reject`, { method: "POST" });
  await loadInbox();
};

async function loadProposals() {
  const items = await api("/api/proposals");
  const root = document.getElementById("proposals-list");
  root.innerHTML = items.map(p => `
    <div class="card">
      <strong>${p.id} (${p.kind})</strong>
      ${p.diff ? `<pre>${escapeHtml(p.diff)}</pre>` : `<pre>${escapeHtml(JSON.stringify(p, null, 2))}</pre>`}
      <div class="meta-row">
        <button class="primary" onclick="acceptProp('${p.id}')">Accept</button>
        <button class="danger" onclick="rejectProp('${p.id}')">Reject</button>
      </div>
    </div>
  `).join("") || "<p>No pending proposals.</p>";
}

window.acceptProp = async (id) => { await api(`/api/proposals/${id}/accept`, { method: "POST" }); await loadProposals(); };
window.rejectProp = async (id) => { await api(`/api/proposals/${id}/reject`, { method: "POST" }); await loadProposals(); };

async function loadStats() {
  const st = await api("/api/stats");
  document.getElementById("stats-content").innerHTML = `
    <div class="stat-grid">
      <div class="stat-card"><div>Total Scripts</div><div class="stat-val">${st.total_scripts}</div></div>
      <div class="stat-card"><div>Trusted</div><div class="stat-val">${st.trusted_scripts}</div></div>
      <div class="stat-card"><div>Searches</div><div class="stat-val">${st.searches}</div></div>
      <div class="stat-card"><div>Hit Rate</div><div class="stat-val">${Math.round(st.hit_rate * 100)}%</div></div>
      <div class="stat-card"><div>Copies</div><div class="stat-val">${st.copies}</div></div>
      <div class="stat-card"><div>Est. Output Tokens Saved</div><div class="stat-val">${st.estimated_output_tokens_saved}</div></div>
    </div>
  `;
}

async function loadSettings() {
  const [cfg, tax] = await Promise.all([api("/api/settings"), api("/api/taxonomy")]);
  document.getElementById("settings-content").innerHTML = `
    <div class="card">
      <pre>${escapeHtml(JSON.stringify(cfg, null, 2))}</pre>
      <label>Taxonomy (comma-separated):</label>
      <input id="tax-input" value="${tax.collections.join(", ")}" />
      <button class="primary" onclick="saveTax()">Save Taxonomy</button>
    </div>
  `;
}

window.saveTax = async () => {
  const cols = document.getElementById("tax-input").value.split(",").map(s => s.trim()).filter(Boolean);
  await api("/api/taxonomy", { method: "PUT", body: JSON.stringify({ collections: cols }) });
};

function escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

document.querySelectorAll(".nav-btn").forEach(btn => {
  btn.onclick = () => {
    const v = btn.dataset.view;
    showView(v);
    if (v === "library") loadLibrary();
    if (v === "inbox") loadInbox();
    if (v === "proposals") loadProposals();
    if (v === "stats") loadStats();
    if (v === "settings") loadSettings();
  };
});
document.getElementById("search-btn").onclick = loadLibrary;
document.getElementById("back-to-lib").onclick = () => { showView("library"); loadLibrary(); };

loadCollections();
loadLibrary();
