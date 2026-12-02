(() => {
  const root = document.getElementById("jetpack-app");
  if (!root) return;

  const catalog = JSON.parse(root.dataset.catalog || "{}");
  const services = Object.fromEntries((catalog.services || []).map((item) => [item.type, item]));
  const state = {
    workspaceId: null,
    name: "New stack",
    graph: { nodes: [], edges: [] },
    files: {},
    syncMode: "canvas",
    selectedId: null,
    activeFile: "main.tf",
    linkFrom: null,
    dragging: null,
  };

  const els = {
    workspace: document.getElementById("jp-workspace"),
    name: document.getElementById("jp-name"),
    status: document.getElementById("jp-status"),
    palette: document.getElementById("jp-palette-list"),
    canvas: document.getElementById("jp-canvas"),
    wires: document.getElementById("jp-wires"),
    hint: document.getElementById("jp-hint"),
    inspector: document.getElementById("jp-inspector-body"),
    fileList: document.getElementById("jp-file-list"),
    editor: document.getElementById("jp-editor"),
    activeFile: document.getElementById("jp-active-file"),
    runOutput: document.getElementById("jp-run-output"),
    runList: document.getElementById("jp-run-list"),
  };

  function csrfHeaders() {
    return {
      "Content-Type": "application/json",
      "X-CSRF-Token": window.CSRF || "",
    };
  }

  function scopeBody(extra = {}) {
    const app = window.APP || {};
    const selection = app.selection || {};
    return {
      account_pk: selection.account_pk || null,
      region: selection.region || null,
      ...extra,
    };
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      credentials: "same-origin",
      ...options,
      headers: { ...csrfHeaders(), ...(options.headers || {}) },
    });
    const text = await response.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch (_error) {
      data = { error: text || "Unexpected response." };
    }
    if (!response.ok) {
      throw new Error(data.error || "The request failed.");
    }
    return data;
  }

  function setStatus(message, isError = false) {
    if (!message) {
      els.status.hidden = true;
      els.status.textContent = "";
      return;
    }
    els.status.hidden = false;
    els.status.textContent = message;
    els.status.classList.toggle("error", isError);
  }

  function uid(prefix) {
    return `${prefix}_${Math.random().toString(36).slice(2, 9)}`;
  }

  function renderPalette() {
    const frag = document.createDocumentFragment();
    (catalog.categories || []).forEach((category) => {
      const heading = document.createElement("div");
      heading.className = "jp-cat";
      heading.textContent = category.label;
      frag.appendChild(heading);
      (catalog.services || [])
        .filter((service) => service.category === category.id)
        .forEach((service) => {
          const card = document.createElement("div");
          card.className = "jp-service";
          card.draggable = true;
          card.style.setProperty("--tone", service.tone);
          card.dataset.type = service.type;
          card.innerHTML = `
            <div class="jp-service-icon">${service.icon}</div>
            <div>
              <strong>${service.label}</strong>
              <span>${service.description}</span>
            </div>`;
          card.addEventListener("dragstart", (event) => {
            event.dataTransfer.setData("application/jetpack-type", service.type);
            event.dataTransfer.effectAllowed = "copy";
          });
          frag.appendChild(card);
        });
    });
    els.palette.replaceChildren(frag);
  }

  function nodeById(id) {
    return state.graph.nodes.find((node) => node.id === id);
  }

  function renderCanvas() {
    els.hint.hidden = state.graph.nodes.length > 0;
    [...els.canvas.querySelectorAll(".jp-node")].forEach((node) => node.remove());
    state.graph.nodes.forEach((node) => {
      const spec = services[node.type] || { label: node.type, icon: "•", tone: "#64748b" };
      const el = document.createElement("div");
      el.className = `jp-node${state.selectedId === node.id ? " selected" : ""}`;
      el.style.left = `${node.x}px`;
      el.style.top = `${node.y}px`;
      el.dataset.id = node.id;
      el.innerHTML = `
        <button type="button" class="jp-node-remove" title="Remove">×</button>
        <div class="jp-node-head">
          <div class="jp-service-icon" style="--tone:${spec.tone};background:${spec.tone}">${spec.icon}</div>
          <div>
            <strong>${node.name || spec.label}</strong>
            <small>${spec.label}</small>
          </div>
        </div>
        <div class="jp-node-meta">${Object.entries(node.props || {})
          .slice(0, 2)
          .map(([key, value]) => `${key}: ${value}`)
          .join(" · ") || "Configure in inspector"}</div>
        <div class="jp-ports">
          <span class="jp-port in" data-port="in" title="Connect in"></span>
          <span class="jp-port out" data-port="out" title="Connect out"></span>
        </div>`;
      el.addEventListener("mousedown", (event) => {
        if (event.target.closest(".jp-port") || event.target.closest(".jp-node-remove")) return;
        selectNode(node.id);
        state.dragging = {
          id: node.id,
          ox: event.clientX - node.x,
          oy: event.clientY - node.y,
        };
      });
      el.querySelector(".jp-node-remove").addEventListener("click", (event) => {
        event.stopPropagation();
        removeNode(node.id);
      });
      el.querySelectorAll(".jp-port").forEach((port) => {
        port.addEventListener("mousedown", (event) => {
          event.stopPropagation();
          if (port.dataset.port === "out") {
            state.linkFrom = node.id;
            setStatus("Click an input port on another service to connect.");
          } else if (state.linkFrom && state.linkFrom !== node.id) {
            addEdge(state.linkFrom, node.id);
            state.linkFrom = null;
            setStatus("Connected.");
          }
        });
      });
      els.canvas.appendChild(el);
    });
    drawWires();
    renderInspector();
  }

  function drawWires() {
    const svg = els.wires;
    const rect = els.canvas.getBoundingClientRect();
    svg.setAttribute("viewBox", `0 0 ${els.canvas.scrollWidth || rect.width} ${els.canvas.scrollHeight || rect.height}`);
    svg.innerHTML = "";
    state.graph.edges.forEach((edge) => {
      const from = nodeById(edge.from);
      const to = nodeById(edge.to);
      if (!from || !to) return;
      const x1 = from.x + 180;
      const y1 = from.y + 54;
      const x2 = to.x;
      const y2 = to.y + 54;
      const mid = (x1 + x2) / 2;
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`);
      path.setAttribute("stroke", "#14b8a6");
      path.setAttribute("stroke-width", "2.4");
      path.setAttribute("fill", "none");
      path.setAttribute("opacity", "0.9");
      svg.appendChild(path);
      const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      dot.setAttribute("cx", String(x2));
      dot.setAttribute("cy", String(y2));
      dot.setAttribute("r", "3.5");
      dot.setAttribute("fill", "#ff9900");
      svg.appendChild(dot);
    });
  }

  function selectNode(id) {
    state.selectedId = id;
    renderCanvas();
  }

  function removeNode(id) {
    state.graph.nodes = state.graph.nodes.filter((node) => node.id !== id);
    state.graph.edges = state.graph.edges.filter((edge) => edge.from !== id && edge.to !== id);
    if (state.selectedId === id) state.selectedId = null;
    renderCanvas();
  }

  function addEdge(from, to) {
    if (state.graph.edges.some((edge) => edge.from === from && edge.to === to)) return;
    state.graph.edges.push({ id: uid("e"), from, to });
    renderCanvas();
  }

  function addNode(type, x, y) {
    const spec = services[type];
    if (!spec) return;
    const node = {
      id: uid(type),
      type,
      name: spec.defaults?.name || spec.label,
      x: Math.max(24, x),
      y: Math.max(24, y),
      props: { ...(spec.defaults || {}) },
    };
    state.graph.nodes.push(node);
    state.selectedId = node.id;
    renderCanvas();
  }

  function renderInspector() {
    const node = nodeById(state.selectedId);
    if (!node) {
      els.inspector.innerHTML = `<p class="jp-empty">Select a node on the canvas.</p>`;
      return;
    }
    const spec = services[node.type] || { label: node.type, defaults: {} };
    const fields = Object.keys({ ...(spec.defaults || {}), ...(node.props || {}) });
    els.inspector.innerHTML = `
      <p><strong>${spec.label}</strong></p>
      <label>Display name<input data-field="name" value="${escapeAttr(node.name || "")}"></label>
      ${fields
        .map((key) => {
          const value = node.props?.[key] ?? "";
          if (typeof value === "boolean") {
            return `<label>${key}<select data-prop="${escapeAttr(key)}">
              <option value="true" ${value ? "selected" : ""}>true</option>
              <option value="false" ${!value ? "selected" : ""}>false</option>
            </select></label>`;
          }
          return `<label>${key}<input data-prop="${escapeAttr(key)}" value="${escapeAttr(String(value))}"></label>`;
        })
        .join("")}
      <button type="button" class="jp-btn ghost" id="jp-unlink">Remove links</button>`;
    els.inspector.querySelector('[data-field="name"]').addEventListener("input", (event) => {
      node.name = event.target.value;
      renderCanvas();
    });
    els.inspector.querySelectorAll("[data-prop]").forEach((input) => {
      input.addEventListener("change", () => {
        let value = input.value;
        if (value === "true" || value === "false") value = value === "true";
        else if (/^-?\d+$/.test(value)) value = Number(value);
        node.props[input.dataset.prop] = value;
        renderCanvas();
      });
    });
    els.inspector.querySelector("#jp-unlink").addEventListener("click", () => {
      state.graph.edges = state.graph.edges.filter(
        (edge) => edge.from !== node.id && edge.to !== node.id,
      );
      renderCanvas();
    });
  }

  function escapeAttr(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll('"', "&quot;")
      .replaceAll("<", "&lt;");
  }

  function renderFiles() {
    const names = Object.keys(state.files || {}).sort((a, b) => a.localeCompare(b));
    if (!names.includes(state.activeFile) && names.length) state.activeFile = names[0];
    els.fileList.replaceChildren(
      ...names.map((name) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `jp-file${name === state.activeFile ? " active" : ""}`;
        button.textContent = name;
        button.addEventListener("click", () => {
          persistEditor();
          state.activeFile = name;
          renderFiles();
          els.editor.value = state.files[name] || "";
          els.activeFile.textContent = name;
        });
        return button;
      }),
    );
    els.activeFile.textContent = state.activeFile;
    els.editor.value = state.files[state.activeFile] || "";
  }

  function persistEditor() {
    if (state.activeFile) state.files[state.activeFile] = els.editor.value;
  }

  function applyWorkspace(payload) {
    state.workspaceId = payload.id;
    state.name = payload.name;
    state.graph = payload.graph || { nodes: [], edges: [] };
    state.files = payload.files || {};
    state.syncMode = payload.syncMode || payload.sync_mode || "canvas";
    els.name.value = state.name;
    document.querySelectorAll('input[name="jp-sync"]').forEach((input) => {
      input.checked = input.value === state.syncMode;
    });
    if (els.workspace.value !== String(payload.id)) {
      els.workspace.value = String(payload.id);
    }
    renderCanvas();
    renderFiles();
  }

  async function refreshWorkspaces(selectId = null) {
    const app = window.APP || {};
    const accountPk = app.selection?.account_pk;
    const query = accountPk ? `?account_pk=${accountPk}` : "";
    const data = await api(`/api/jetpack/workspaces${query}`);
    const current = els.workspace.value;
    els.workspace.innerHTML = `<option value="">Select workspace</option>`;
    (data.workspaces || []).forEach((row) => {
      const option = document.createElement("option");
      option.value = row.id;
      option.textContent = `${row.name} · ${row.region}`;
      els.workspace.appendChild(option);
    });
    const target = selectId || current;
    if (target) els.workspace.value = String(target);
  }

  async function loadWorkspace(id) {
    const data = await api(`/api/jetpack/workspaces/${id}`);
    applyWorkspace(data);
    await refreshRuns();
    setStatus(`Loaded ${data.name}.`);
  }

  async function saveWorkspace(create = false) {
    persistEditor();
    state.name = els.name.value.trim() || "New stack";
    state.syncMode = document.querySelector('input[name="jp-sync"]:checked')?.value || "canvas";
    const body = scopeBody({
      name: state.name,
      graph: state.graph,
      files: state.files,
      sync_mode: state.syncMode,
    });
    let data;
    if (create || !state.workspaceId) {
      data = await api("/api/jetpack/workspaces", { method: "POST", body: JSON.stringify(body) });
    } else {
      data = await api(`/api/jetpack/workspaces/${state.workspaceId}`, {
        method: "POST",
        body: JSON.stringify(body),
      });
    }
    applyWorkspace(data);
    await refreshWorkspaces(data.id);
    setStatus(`Saved ${data.name}. Terraform updated.`);
    return data;
  }

  async function refreshRuns() {
    if (!state.workspaceId) {
      els.runList.replaceChildren();
      els.runOutput.textContent = "Save a workspace, then validate or plan.";
      return;
    }
    const data = await api(`/api/jetpack/workspaces/${state.workspaceId}/runs`);
    els.runList.replaceChildren(
      ...(data.runs || []).map((run) => {
        const item = document.createElement("button");
        item.type = "button";
        item.className = "jp-run-item";
        item.innerHTML = `<strong>${run.action} · ${run.status}</strong><small>${run.created_at || ""} · ${run.actor || ""}</small>`;
        item.addEventListener("click", () => {
          els.runOutput.textContent = run.output_text || "No output.";
        });
        return item;
      }),
    );
    if (data.runs?.[0]) els.runOutput.textContent = data.runs[0].output_text || "No output.";
  }

  async function runAction(action) {
    if (!state.workspaceId) await saveWorkspace(true);
    else await saveWorkspace(false);
    setStatus(`${action} running…`);
    document.querySelectorAll(".jp-ops .jp-btn").forEach((button) => {
      button.disabled = true;
    });
    try {
      const data = await api("/api/jetpack/run", {
        method: "POST",
        body: JSON.stringify(scopeBody({ workspace_id: state.workspaceId, action })),
      });
      els.runOutput.textContent = data.output || data.status;
      await refreshRuns();
      setStatus(data.ok ? `${action} finished.` : `${action} finished with ${data.status}.`, !data.ok);
      showView("runs");
    } catch (error) {
      setStatus(error.message, true);
    } finally {
      document.querySelectorAll(".jp-ops .jp-btn").forEach((button) => {
        button.disabled = false;
      });
    }
  }

  function showView(view) {
    document.querySelectorAll(".jp-tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.view === view);
    });
    document.querySelectorAll(".jp-stage").forEach((panel) => {
      panel.hidden = panel.dataset.panel !== view;
    });
    if (view === "code") renderFiles();
    if (view === "runs") refreshRuns();
  }

  els.canvas.addEventListener("dragover", (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  });
  els.canvas.addEventListener("drop", (event) => {
    event.preventDefault();
    const type = event.dataTransfer.getData("application/jetpack-type");
    const bounds = els.canvas.getBoundingClientRect();
    addNode(type, event.clientX - bounds.left + els.canvas.scrollLeft - 90, event.clientY - bounds.top + els.canvas.scrollTop - 40);
  });

  window.addEventListener("mousemove", (event) => {
    if (!state.dragging) return;
    const node = nodeById(state.dragging.id);
    if (!node) return;
    node.x = Math.max(8, event.clientX - state.dragging.ox);
    node.y = Math.max(8, event.clientY - state.dragging.oy);
    const el = els.canvas.querySelector(`[data-id="${node.id}"]`);
    if (el) {
      el.style.left = `${node.x}px`;
      el.style.top = `${node.y}px`;
    }
    drawWires();
  });
  window.addEventListener("mouseup", () => {
    state.dragging = null;
  });

  document.querySelectorAll(".jp-tab").forEach((tab) => {
    tab.addEventListener("click", () => showView(tab.dataset.view));
  });
  document.getElementById("jp-new").addEventListener("click", () => {
    state.workspaceId = null;
    state.name = "New stack";
    state.graph = { nodes: [], edges: [] };
    state.files = {};
    state.selectedId = null;
    els.name.value = state.name;
    els.workspace.value = "";
    renderCanvas();
    renderFiles();
    setStatus("Blank JetPack workspace.");
  });
  document.getElementById("jp-save").addEventListener("click", () => {
    saveWorkspace(false).catch((error) => setStatus(error.message, true));
  });
  document.getElementById("jp-clear").addEventListener("click", () => {
    state.graph = { nodes: [], edges: [] };
    state.selectedId = null;
    renderCanvas();
  });
  document.getElementById("jp-fit").addEventListener("click", () => {
    els.canvas.scrollTo({ left: 0, top: 0, behavior: "smooth" });
  });
  document.getElementById("jp-validate").addEventListener("click", () => runAction("validate"));
  document.getElementById("jp-plan").addEventListener("click", () => runAction("plan"));
  document.getElementById("jp-apply").addEventListener("click", () => {
    if (confirm("Apply this Terraform stack to the selected AWS account?")) runAction("apply");
  });
  document.getElementById("jp-destroy").addEventListener("click", () => {
    if (confirm("Destroy resources managed by this JetPack stack?")) runAction("destroy");
  });
  document.getElementById("jp-regen").addEventListener("click", async () => {
    state.syncMode = "canvas";
    document.querySelector('input[name="jp-sync"][value="canvas"]').checked = true;
    try {
      await saveWorkspace(false);
      showView("code");
      setStatus("Regenerated Terraform from the canvas.");
    } catch (error) {
      setStatus(error.message, true);
    }
  });
  els.workspace.addEventListener("change", () => {
    if (els.workspace.value) loadWorkspace(els.workspace.value).catch((error) => setStatus(error.message, true));
  });
  els.editor.addEventListener("input", () => {
    state.syncMode = "manual";
    document.querySelector('input[name="jp-sync"][value="manual"]').checked = true;
    persistEditor();
  });

  renderPalette();
  renderCanvas();
  renderFiles();
  refreshWorkspaces().catch((error) => setStatus(error.message, true));
})();
