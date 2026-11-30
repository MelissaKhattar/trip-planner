// One-click saving to the repo's shared/inbox folder.
//
// The GitHub key is NEVER in this code. Each person pastes their own key once
// per device; it is kept only in that browser (localStorage). The key should be
// a fine-grained token limited to the trip-planner repo with "Contents: read and
// write". Without a key, saving falls back to opening GitHub's "new file" page.
(function () {
  const OWNER = "MelissaKhattar", REPO = "trip-planner", BRANCH = "main";
  const KEY = "tripplanner.githubKey";
  const API = `https://api.github.com/repos/${OWNER}/${REPO}`;
  const TOKEN_URL = "https://github.com/settings/personal-access-tokens/new?" + new URLSearchParams({
    name: "Trip planner save", description: "Lets the trip form save to the trip-planner repo",
    target_name: OWNER, expires_in: "366", contents: "write",
  });

  const get = () => { try { return localStorage.getItem(KEY) || ""; } catch { return ""; } };
  const set = (v) => { try { v ? localStorage.setItem(KEY, v) : localStorage.removeItem(KEY); } catch {} };

  function b64(text) {
    const bytes = new TextEncoder().encode(text);
    let bin = "";
    bytes.forEach(b => bin += String.fromCharCode(b));
    return btoa(bin);
  }

  async function check(token) {
    const r = await fetch(API, { headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" } });
    if (r.status === 401) return "That key isn't valid. Check you copied all of it.";
    if (!r.ok) return "GitHub couldn't find the trip-planner repo with that key. Make sure the key includes it.";
    const j = await r.json();
    if (!j.permissions || !j.permissions.push) return 'That key can read but not save. Give it "Contents: Read and write".';
    return "";
  }

  function fallbackUrl(path, body, message) {
    return `https://github.com/${OWNER}/${REPO}/new/${BRANCH}?filename=` + encodeURIComponent(path) +
      "&value=" + encodeURIComponent(body) + "&message=" + encodeURIComponent(message);
  }

  // Returns {ok: true} when saved directly, or {ok: false, url, reason} to fall back.
  async function save(path, body, message) {
    const token = get();
    if (!token) return { ok: false, url: fallbackUrl(path, body, message), reason: "no-key" };
    try {
      const r = await fetch(`${API}/contents/${path.split("/").map(encodeURIComponent).join("/")}`, {
        method: "PUT",
        headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" },
        body: JSON.stringify({ message, content: b64(body), branch: BRANCH }),
      });
      if (r.ok) return { ok: true };
      if (r.status === 401 || r.status === 403) set("");
      return { ok: false, url: fallbackUrl(path, body, message), reason: `GitHub said ${r.status}` };
    } catch (e) {
      return { ok: false, url: fallbackUrl(path, body, message), reason: "network" };
    }
  }

  // A small setup box. Call TripSave.mountSetup(element) to show it.
  function mountSetup(el) {
    const render = () => {
      if (get()) {
        el.innerHTML = `<p class="hint" style="margin:0">One-click save is on for this device.
          <a href="#" id="ts-forget">Remove the key from this device</a></p>`;
        el.querySelector("#ts-forget").onclick = (e) => { e.preventDefault(); set(""); render(); };
        return;
      }
      el.innerHTML = `
        <details>
          <summary><b>Turn on one-click save</b> (once per device, about 5 minutes)</summary>
          <ol style="padding-left:20px;margin:8px 0">
            <li><a href="${TOKEN_URL}" target="_blank" rel="noopener">Open GitHub's new key page</a>. Name and permission are filled in for you.</li>
            <li>Under <b>Repository access</b>, choose <b>Only select repositories</b> and pick <b>trip-planner</b>.</li>
            <li>Check that <b>Repository permissions</b> shows <b>Contents: Read and write</b>.</li>
            <li>Click <b>Generate token</b> and copy it.</li>
            <li>Paste it here. It stays in this browser only and is never shared.</li>
          </ol>
          <div style="display:flex;gap:8px">
            <input type="password" id="ts-key" placeholder="github_pat_..." autocomplete="off" style="flex:1">
            <button type="button" id="ts-save" class="btn secondary">Save key</button>
          </div>
          <p class="hint" id="ts-msg" style="margin:6px 0 0"></p>
        </details>`;
      el.querySelector("#ts-save").onclick = async () => {
        const v = el.querySelector("#ts-key").value.trim();
        const msg = el.querySelector("#ts-msg");
        if (!v) { msg.textContent = "Paste the key first."; return; }
        msg.textContent = "Checking...";
        const problem = await check(v).catch(() => "Couldn't reach GitHub. Try again.");
        if (problem) { msg.textContent = problem; return; }
        set(v);
        render();
      };
    };
    render();
  }

  window.TripSave = { save, mountSetup, hasKey: () => !!get() };
})();
