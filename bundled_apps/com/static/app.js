(() => {
  const LABELS = { idle: "Idle", working: "Working", success: "Complete" };
  const state = {
    agents: [],
    terminals: [],
    sessions: [],
    currentSession: "host",
    hostConfigured: false,
    appConfigured: false,
    open: null,
    activeTerminal: null,
    seq: 0,
    streaming: null,
    presets: { styles: [], labels: LABELS, style_labels: {} },
  };

  const els = {
    stack: document.getElementById("avatar-stack"),
    cue: document.getElementById("workspace-cue-text"),
    sessionTitle: document.getElementById("session-title"),
    teamTrigger: document.getElementById("team-trigger"),
    sessionTrigger: document.getElementById("session-trigger"),
    workspaceTrigger: document.getElementById("workspace-trigger"),
    settingsTrigger: document.getElementById("settings-trigger"),
    overlay: document.getElementById("overlay-layer"),
    teamPanel: document.getElementById("team-panel"),
    sessionPanel: document.getElementById("session-panel"),
    workspacePanel: document.getElementById("workspace-panel"),
    settingsPanel: document.getElementById("settings-panel"),
    teamList: document.getElementById("team-list"),
    sessionList: document.getElementById("session-list"),
    sessionNew: document.getElementById("session-new"),
    sessionUser: document.getElementById("session-user"),
    termTabs: document.getElementById("term-tabs"),
    termOutput: document.getElementById("term-output"),
    termMeta: document.getElementById("term-meta"),
    settingsBody: document.getElementById("settings-body"),
    thread: document.getElementById("thread"),
    form: document.getElementById("composer"),
    input: document.getElementById("composer-input"),
  };

  const json = async (url, options) => {
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || response.statusText || "request failed");
      error.status = response.status;
      error.body = data;
      throw error;
    }
    return data;
  };

  const avatarUrl = (agent, presentation) => {
    const binding = agent && agent.avatar;
    const style = (binding && binding.style) || "char-1";
    const key = presentation || "idle";
    const mapped = (binding && binding.states && binding.states[key]) || `preset:${style}/${key}`;
    if (String(mapped).startsWith("preset:")) {
      const rest = String(mapped).slice("preset:".length);
      return `/avatars/preset/${rest}.png`;
    }
    return mapped;
  };

  const displayName = (agent) => (agent && (agent.title || agent.name || agent.id)) || "Agent";
  const workplaceOf = (agent) =>
    (agent && (agent.stationed_terminal || agent.deployment_terminal || agent.home_terminal)) || "";
  const byId = (id) => state.agents.find((agent) => agent.id === id);
  const presentationOf = (agent) => (agent && agent.presentation) || "idle";
  const styleLabel = (style) => (state.presets.style_labels && state.presets.style_labels[style]) || style;
  const sessionTitle = () => {
    if (state.currentSession === "host") return "Host";
    return state.currentSession || "Session";
  };

  function setOpen(name) {
    state.open = name || null;
    const map = {
      team: els.teamPanel,
      session: els.sessionPanel,
      workspace: els.workspacePanel,
      settings: els.settingsPanel,
    };
    const any = Boolean(state.open);
    els.overlay.hidden = !any;
    Object.entries(map).forEach(([key, node]) => {
      node.hidden = state.open !== key;
    });
    els.teamTrigger.setAttribute("aria-expanded", String(state.open === "team"));
    els.sessionTrigger.setAttribute("aria-expanded", String(state.open === "session"));
    els.workspaceTrigger.setAttribute("aria-expanded", String(state.open === "workspace"));
    els.settingsTrigger.setAttribute("aria-expanded", String(state.open === "settings"));
    if (state.open === "workspace") refreshSnapshot();
    if (state.open === "session") loadSessions().then(renderSessions).catch(() => renderSessions());
  }

  function renderHeader() {
    const participants = state.agents.slice(0, 4);
    els.stack.innerHTML = "";
    participants.forEach((agent) => {
      const wrap = document.createElement("span");
      wrap.className = "av";
      const img = document.createElement("img");
      img.alt = displayName(agent);
      img.src = avatarUrl(agent, presentationOf(agent));
      wrap.appendChild(img);
      els.stack.appendChild(wrap);
    });
    els.sessionTitle.textContent = sessionTitle();

    const working = state.agents.filter((agent) => presentationOf(agent) === "working");
    if (working.length) {
      const lead = working[0];
      const place = workplaceOf(lead);
      els.cue.textContent = place
        ? `${displayName(lead)} is working in ${place}`
        : `${displayName(lead)} is working`;
    } else {
      const done = state.agents.find((agent) => presentationOf(agent) === "success");
      els.cue.textContent = done
        ? `${displayName(done)} just finished`
        : "Everyone is idle";
    }
  }

  function renderTeam() {
    els.teamList.innerHTML = "";
    if (!state.agents.length) {
      const li = document.createElement("li");
      li.className = "team-card";
      li.innerHTML = `<div class="role"></div>`;
      li.querySelector(".role").textContent = state.hostConfigured
        ? "No agents are visible in this session."
        : "The parent team is not connected. Restart com from the parent CLI so the host bridge can publish the existing roster.";
      els.teamList.appendChild(li);
      return;
    }
    state.agents.forEach((agent) => {
      const li = document.createElement("li");
      const status = presentationOf(agent);
      li.className = "team-card" + (status === "working" ? " active" : "");
      const place = workplaceOf(agent);
      li.innerHTML = `
        <div class="portrait"><img alt="" src="${avatarUrl(agent, status)}"></div>
        <div>
          <div class="name"></div>
          <div class="role"></div>
        </div>
        <span class="badge ${status}"></span>`;
      li.querySelector(".name").textContent = displayName(agent);
      const subtitle = agent.description
        ? agent.description
        : (place ? `Stationed in ${place}` : "No workplace assigned");
      li.querySelector(".role").textContent = subtitle;
      li.querySelector(".badge").textContent = LABELS[status] || status;
      li.addEventListener("click", () => {
        if (place) {
          state.activeTerminal = place;
          setOpen("workspace");
          renderWorkspace();
        }
      });
      els.teamList.appendChild(li);
    });
  }

  function renderSessions() {
    els.sessionList.innerHTML = "";
    (state.sessions || []).forEach((session) => {
      const li = document.createElement("li");
      li.className = "session-card" + (session.current ? " current" : "");
      li.innerHTML = `
        <div>
          <div class="name"></div>
          <div class="role"></div>
        </div>
        <div class="session-actions"></div>`;
      li.querySelector(".name").textContent = session.title || session.id;
      li.querySelector(".role").textContent = session.description || "";
      const actions = li.querySelector(".session-actions");
      if (!session.current) {
        const use = document.createElement("button");
        use.type = "button";
        use.className = "primary";
        use.textContent = "Switch";
        use.addEventListener("click", () => switchSession(session.id));
        actions.appendChild(use);
      }
      if (session.closeable) {
        const close = document.createElement("button");
        close.type = "button";
        close.textContent = "Close";
        close.addEventListener("click", () => closeSession(session.id));
        actions.appendChild(close);
      }
      els.sessionList.appendChild(li);
    });
  }

  function workplaceOwner(term) {
    return byId(term.stationed_agent_id) || state.agents.find((agent) => workplaceOf(agent) === term.name);
  }

  function renderWorkspace() {
    const terminals = state.terminals.slice();
    if (!state.activeTerminal && terminals.length) {
      const busy = terminals.find((term) => {
        const owner = workplaceOwner(term);
        return owner && presentationOf(owner) === "working";
      });
      state.activeTerminal = (busy || terminals[0]).name;
    }
    els.termTabs.innerHTML = "";
    terminals.forEach((term) => {
      const owner = workplaceOwner(term);
      const status = owner ? presentationOf(owner) : "idle";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "term-tab";
      button.setAttribute("aria-selected", String(term.name === state.activeTerminal));
      button.innerHTML = `<span></span><span class="badge ${status}"></span>`;
      button.querySelector("span").textContent = term.name;
      button.querySelector(".badge").textContent = LABELS[status] || status;
      button.addEventListener("click", () => {
        state.activeTerminal = term.name;
        renderWorkspace();
        refreshSnapshot();
      });
      els.termTabs.appendChild(button);
    });
    if (!terminals.length) {
      els.termOutput.textContent = "No terminals are visible in this session.";
      els.termMeta.textContent = "";
      return;
    }
    const current = terminals.find((term) => term.name === state.activeTerminal) || terminals[0];
    const owner = workplaceOwner(current);
    const cwd = current.last_cwd || "the current project folder";
    els.termMeta.innerHTML = `<span>CWD: ${escapeText(cwd)}</span><span>Owner: ${escapeText(owner ? displayName(owner) : "Unassigned")}</span>`;
  }

  function escapeText(value) {
    return String(value || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function snapshotText(data) {
    if (!data) return "";
    if (typeof data.output === "string") return data.output;
    if (typeof data.data === "string") return data.data;
    if (data.data && typeof data.data === "object") {
      return data.data.output || data.data.text || JSON.stringify(data.data, null, 2);
    }
    return "";
  }

  async function refreshSnapshot() {
    const name = state.activeTerminal;
    if (!name || state.open !== "workspace") return;
    els.termOutput.textContent = "Reading workplace output…";
    try {
      const data = await json(`/api/terminals/${encodeURIComponent(name)}/snapshot`);
      const text = snapshotText(data);
      els.termOutput.textContent = text.trim() || "(no recent output)";
    } catch (error) {
      els.termOutput.textContent = error.message || "Could not read this workplace.";
    }
  }

  function renderSettings() {
    const styles = state.presets.styles || [];
    els.settingsBody.innerHTML = "";
    if (!state.agents.length) {
      const empty = document.createElement("p");
      empty.className = "hint";
      empty.textContent = "Avatars will appear once the parent team is connected.";
      els.settingsBody.appendChild(empty);
      return;
    }
    state.agents.forEach((agent) => {
      const row = document.createElement("div");
      row.className = "settings-row";
      const current = (agent.avatar && agent.avatar.style) || "char-1";
      row.innerHTML = `
        <div class="mini"><img alt="" src="${avatarUrl(agent, presentationOf(agent))}"></div>
        <div>
          <div class="name"></div>
          <div class="style-picks"></div>
        </div>`;
      row.querySelector(".name").textContent = displayName(agent);
      const picks = row.querySelector(".style-picks");
      styles.forEach((style) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "portrait-pick";
        button.title = styleLabel(style);
        button.setAttribute("aria-label", styleLabel(style));
        button.setAttribute("aria-pressed", String(style === current));
        const img = document.createElement("img");
        img.alt = "";
        img.src = `/avatars/preset/${style}/idle.png`;
        button.appendChild(img);
        button.addEventListener("click", async () => {
          try {
            await json("/api/avatars/assign", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ agent_id: agent.id, style }),
            });
            await loadRoster();
            renderAll();
          } catch (error) {
            appendSystem(error.message);
          }
        });
        picks.appendChild(button);
      });
      els.settingsBody.appendChild(row);
    });
  }

  function ensureEmptyState() {
    if (els.thread.children.length) return;
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.id = "empty-state";
    empty.textContent = state.currentSession === "host"
      ? "This is the host team session. Message the parent CLI team to assign work."
      : `This is an isolated session for ${state.currentSession}.`;
    els.thread.appendChild(empty);
  }

  function clearEmpty() {
    const empty = document.getElementById("empty-state");
    if (empty) empty.remove();
  }

  function clearThread() {
    els.thread.innerHTML = "";
    state.streaming = null;
    state.seq = 0;
  }

  function appendMessage({ role, name, agent, text, time, pending, id }) {
    clearEmpty();
    const row = document.createElement("div");
    row.className = "msg " + (role === "user" ? "user" : "agent");
    if (pending) row.className += " pending";
    if (id) row.dataset.id = id;
    const when = time || new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    if (role === "user") {
      row.innerHTML = `<div><div class="bubble"></div></div>`;
      row.querySelector(".bubble").textContent = text;
    } else {
      const src = agent ? avatarUrl(agent, presentationOf(agent)) : "/avatars/preset/char-1/idle.png";
      row.innerHTML = `
        <div class="msg-av"><img alt="" src="${src}"></div>
        <div>
          <div class="meta"><strong></strong><span></span></div>
          <div class="bubble"></div>
        </div>`;
      row.querySelector("strong").textContent = name || "Team";
      row.querySelector(".meta span").textContent = when;
      row.querySelector(".bubble").textContent = text;
    }
    els.thread.appendChild(row);
    els.thread.parentElement.scrollTop = els.thread.parentElement.scrollHeight;
    return row;
  }

  function appendSystem(text) {
    clearEmpty();
    const row = document.createElement("div");
    row.className = "msg system";
    row.innerHTML = `<div class="bubble"></div>`;
    row.querySelector(".bubble").textContent = text;
    els.thread.appendChild(row);
  }

  function primaryAgent() {
    return state.agents.find((agent) => agent.role === "primary" || agent.id === "primary") || state.agents[0];
  }

  async function loadRoster() {
    const roster = await json("/api/roster");
    state.agents = roster.agents || [];
    state.terminals = roster.terminals || [];
    if (roster.presets) state.presets = roster.presets;
    if (roster.session) state.currentSession = roster.session;
  }

  async function loadSessions() {
    const data = await json("/api/sessions");
    state.sessions = data.sessions || [];
    state.currentSession = data.current || state.currentSession;
    state.hostConfigured = Boolean(data.host_configured);
    state.appConfigured = Boolean(data.app_configured);
    return data;
  }

  async function loadTranscript() {
    try {
      const data = await json("/api/transcript");
      const items = (data && (data.messages || data.items || data.transcript)) || [];
      items.forEach((item) => {
        if (!item || !item.content) return;
        const role = item.role === "user" ? "user" : "agent";
        const agent = role === "agent" ? primaryAgent() : null;
        appendMessage({
          role,
          name: role === "agent" ? displayName(agent || { name: "primary" }) : "You",
          agent,
          text: item.content,
        });
      });
    } catch (_) {
      // A missing transcript is fine on first boot.
    }
    ensureEmptyState();
  }

  async function switchSession(id) {
    try {
      await json("/api/sessions/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      clearThread();
      state.activeTerminal = null;
      await loadSessions();
      await loadRoster();
      renderAll();
      await loadTranscript();
    } catch (error) {
      appendSystem(error.message || "Could not switch session.");
    }
  }

  async function closeSession(id) {
    try {
      await json("/api/sessions/close", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
      const stayed = state.currentSession === id;
      await loadSessions();
      if (stayed || state.currentSession === "host") {
        clearThread();
        state.activeTerminal = null;
        await loadRoster();
        renderAll();
        await loadTranscript();
      } else {
        renderSessions();
        renderHeader();
      }
    } catch (error) {
      appendSystem(error.message || "Could not close that session.");
    }
  }

  function handleEvents(events) {
    (events || []).forEach((event) => {
      const type = event.type;
      if (type === "ai_stream") {
        if (!state.streaming) {
          const agent = primaryAgent();
          state.streaming = appendMessage({
            role: "agent",
            name: displayName(agent || { name: "primary" }),
            agent,
            text: "",
            id: event.reqId,
          });
        }
        state.streaming.querySelector(".bubble").textContent += event.content || "";
        els.thread.parentElement.scrollTop = els.thread.parentElement.scrollHeight;
      } else if (type === "ai_end") {
        state.streaming = null;
      } else if (type === "final") {
        const meta = event.meta || {};
        const text = (meta.summary || event.content || "").trim();
        if (state.streaming) {
          if (text && !state.streaming.querySelector(".bubble").textContent.trim()) {
            state.streaming.querySelector(".bubble").textContent = text;
          }
          state.streaming = null;
        } else if (text && meta.status && meta.status !== "success") {
          appendSystem(text);
        } else if (text) {
          const already = text && Array.from(els.thread.querySelectorAll(".bubble")).some((node) => node.textContent === text);
          if (!already) {
            const agent = primaryAgent();
            appendMessage({
              role: "agent",
              name: displayName(agent || { name: "primary" }),
              agent,
              text,
            });
          }
        }
      }
    });
  }

  async function poll() {
    try {
      const data = await json(`/api/updates?since=${state.seq}`);
      if (typeof data.seq === "number") state.seq = data.seq;
      handleEvents(data.events || []);
    } catch (_) {
      // Keep the UI usable if the bridge is briefly down.
    }
    try {
      await loadRoster();
      renderHeader();
      if (state.open === "team") renderTeam();
      if (state.open === "workspace") renderWorkspace();
      if (state.open === "settings") renderSettings();
    } catch (_) {}
  }

  function renderAll() {
    renderHeader();
    renderTeam();
    renderSessions();
    renderWorkspace();
    renderSettings();
  }

  const triggers = [
    [els.teamTrigger, "team", renderTeam],
    [els.sessionTrigger, "session", renderSessions],
    [els.workspaceTrigger, "workspace", renderWorkspace],
    [els.settingsTrigger, "settings", renderSettings],
  ];
  triggers.forEach(([node, name, render]) => {
    node.addEventListener("click", (event) => {
      event.stopPropagation();
      setOpen(state.open === name ? null : name);
      if (state.open === name) render();
    });
  });
  document.querySelectorAll(".close-panel").forEach((button) => {
    button.addEventListener("click", () => setOpen(null));
  });
  document.addEventListener("click", (event) => {
    if (!state.open) return;
    if (els.overlay.contains(event.target)) return;
    if (triggers.some(([node]) => node.contains(event.target))) return;
    setOpen(null);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setOpen(null);
  });

  els.sessionNew.addEventListener("submit", async (event) => {
    event.preventDefault();
    const user = els.sessionUser.value.trim();
    if (!user) return;
    try {
      await json("/api/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user }),
      });
      els.sessionUser.value = "";
      clearThread();
      state.activeTerminal = null;
      await loadSessions();
      await loadRoster();
      renderAll();
      await loadTranscript();
    } catch (error) {
      appendSystem(error.message || "Could not open that session.");
    }
  });

  els.form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = els.input.value.trim();
    if (!text) return;
    els.input.value = "";
    appendMessage({ role: "user", text });
    try {
      await json("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
    } catch (error) {
      appendSystem(error.message || "Could not send that message.");
    }
  });

  async function start() {
    try {
      const boot = await json("/api/bootstrap");
      if (boot.presets) state.presets = boot.presets;
      if (boot.session) state.currentSession = boot.session;
      state.hostConfigured = Boolean(boot.host_bridge_configured);
      state.appConfigured = Boolean(boot.app_bridge_configured);
      if (!boot.host_bridge_configured) {
        appendSystem("The parent team is not connected. Restart com from the parent CLI to publish primary, scout, foreman, and the existing terminal tree.");
      }
    } catch (_) {}
    try {
      await loadSessions();
    } catch (_) {}
    try {
      await loadRoster();
    } catch (error) {
      appendSystem(error.message || "Could not load the team.");
    }
    renderAll();
    await loadTranscript();
    setInterval(poll, 1200);
  }

  start();
})();
