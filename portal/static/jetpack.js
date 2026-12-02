(() => {
  const root = document.getElementById("jetpack-app");
  if (!root) return;

  const catalog = JSON.parse(root.dataset.catalog || "{}");
  const wizards = JSON.parse(root.dataset.wizards || "{}");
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
    inventory: null,
    wizard: null,
  };

  const els = {
    workspace: document.getElementById("jp-workspace"),
    name: document.getElementById("jp-name"),
    status: document.getElementById("jp-status"),
    palette: document.getElementById("jp-palette-list"),
    inventory: document.getElementById("jp-inventory-list"),
    canvas: document.getElementById("jp-canvas"),
    wires: document.getElementById("jp-wires"),
    hint: document.getElementById("jp-hint"),
    inspector: document.getElementById("jp-inspector-body"),
    fileList: document.getElementById("jp-file-list"),
    editor: document.getElementById("jp-editor"),
    activeFile: document.getElementById("jp-active-file"),
    runOutput: document.getElementById("jp-run-output"),
    runList: document.getElementById("jp-run-list"),
    dialog: document.getElementById("jp-wizard"),
    wizardTitle: document.getElementById("jp-wizard-title"),
    wizardLede: document.getElementById("jp-wizard-lede"),
    wizardSecurity: document.getElementById("jp-wizard-security"),
    wizardSteps: document.getElementById("jp-wizard-steps"),
    wizardBody: document.getElementById("jp-wizard-body"),
    wizardBack: document.getElementById("jp-wizard-back"),
    wizardNext: document.getElementById("jp-wizard-next"),
    wizardFinish: document.getElementById("jp-wizard-finish"),
  };

  function csrfHeaders() {
    return { "Content-Type": "application/json", "X-CSRF-Token": window.CSRF || "" };
  }

  function scopeBody(extra = {}) {
    const selection = (window.APP || {}).selection || {};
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
    if (!response.ok) throw new Error(data.error || "The request failed.");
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

  function escapeAttr(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll('"', "&quot;")
      .replaceAll("<", "&lt;");
  }

  function wizardSpec(type) {
    return wizards[type] || {
      title: `${services[type]?.label || type} wizard`,
      lede: "Confirm secure defaults before placing this service.",
      security: ["Prefer private networking and least-privilege access."],
      steps: [{
        id: "basics",
        label: "Basics",
        fields: Object.entries(services[type]?.defaults || { name: type }).map(([key, value]) => ({
          key,
          label: key,
          type: typeof value === "boolean" ? "bool" : typeof value === "number" ? "number" : "text",
          default: value,
        })),
      }],
    };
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

  function renderInventory() {
    if (!state.inventory) {
      els.inventory.innerHTML = `<p class="jp-empty">Choose an account, then refresh inventory.</p>`;
      return;
    }
    const groups = state.inventory.groups || {};
    const frag = document.createDocumentFragment();
    if (state.inventory.notes?.length) {
      const note = document.createElement("p");
      note.className = "jp-empty";
      note.textContent = state.inventory.notes.slice(0, 2).join(" · ");
      frag.appendChild(note);
    }
    const order = ["vpc", "subnet", "igw", "nat", "tgw", "security_group", "ec2", "asg", "alb", "eks", "ecs", "s3", "efs", "rds", "iam_role"];
    order.forEach((kind) => {
      const items = groups[kind] || [];
      if (!items.length) return;
      const heading = document.createElement("div");
      heading.className = "jp-inv-group";
      heading.textContent = `${services[kind]?.label || kind} (${items.length})`;
      frag.appendChild(heading);
      items.slice(0, 12).forEach((item) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "jp-inv-item";
        button.innerHTML = `<strong>${escapeAttr(item.name || item.id)}</strong><small>${escapeAttr(item.summary || item.id)}</small>`;
        button.addEventListener("click", () => addExisting(item));
        frag.appendChild(button);
      });
    });
    if (!frag.childNodes.length) {
      els.inventory.innerHTML = `<p class="jp-empty">No resources returned for this account/region.</p>`;
      return;
    }
    els.inventory.replaceChildren(frag);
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
      el.className = `jp-node${state.selectedId === node.id ? " selected" : ""}${node.mode === "existing" ? " existing" : ""}`;
      el.style.left = `${node.x}px`;
      el.style.top = `${node.y}px`;
      el.dataset.id = node.id;
      const badge = node.mode === "existing" ? `<span class="jp-badge">existing</span>` : "";
      el.innerHTML = `
        <button type="button" class="jp-node-remove" title="Remove">×</button>
        <div class="jp-node-head">
          <div class="jp-service-icon" style="background:${spec.tone}">${spec.icon}</div>
          <div>
            <strong>${escapeAttr(node.name || spec.label)}${badge}</strong>
            <small>${spec.label}</small>
          </div>
        </div>
        <div class="jp-node-meta">${node.mode === "existing"
          ? escapeAttr(node.resource_id || "")
          : Object.entries(node.props || {}).slice(0, 2).map(([key, value]) => `${key}: ${value}`).join(" · ") || "Configured by wizard"}</div>
        <div class="jp-ports">
          <span class="jp-port in" data-port="in" title="Connect in"></span>
          <span class="jp-port out" data-port="out" title="Connect out"></span>
        </div>`;
      el.addEventListener("mousedown", (event) => {
        if (event.target.closest(".jp-port") || event.target.closest(".jp-node-remove")) return;
        selectNode(node.id);
        state.dragging = { id: node.id, ox: event.clientX - node.x, oy: event.clientY - node.y };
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
    svg.setAttribute("viewBox", `0 0 ${els.canvas.scrollWidth || 1200} ${els.canvas.scrollHeight || 800}`);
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
      svg.appendChild(path);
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

  function mergeGraph(graph, { replaceRelated = false } = {}) {
    const incoming = graph?.nodes || [];
    const incomingEdges = graph?.edges || [];
    if (!incoming.length) return null;
    if (replaceRelated) {
      const keep = state.graph.nodes.filter((node) => node.mode !== "existing");
      const keepIds = new Set(keep.map((node) => node.id));
      state.graph.nodes = keep;
      state.graph.edges = state.graph.edges.filter((edge) => keepIds.has(edge.from) && keepIds.has(edge.to));
    }
    const byResource = new Map(
      state.graph.nodes.filter((node) => node.resource_id).map((node) => [node.resource_id, node]),
    );
    const idMap = {};
    incoming.forEach((node) => {
      const existing = node.resource_id ? byResource.get(node.resource_id) : null;
      if (existing) {
        idMap[node.id] = existing.id;
        Object.assign(existing, {
          name: node.name || existing.name,
          props: { ...(existing.props || {}), ...(node.props || {}) },
          mode: "existing",
          resource_id: node.resource_id,
        });
        return;
      }
      const next = { ...node, id: node.id || uid(node.type || "node") };
      idMap[node.id] = next.id;
      state.graph.nodes.push(next);
      if (next.resource_id) byResource.set(next.resource_id, next);
    });
    incomingEdges.forEach((edge) => {
      const from = idMap[edge.from] || edge.from;
      const to = idMap[edge.to] || edge.to;
      if (!from || !to) return;
      if (state.graph.edges.some((item) => item.from === from && item.to === to)) return;
      state.graph.edges.push({ id: edge.id || uid("e"), from, to, kind: edge.kind || "uses" });
    });
    return idMap[graph.primary_id] || graph.primary_id || incoming[0]?.id;
  }

  async function mapExisting(type, resourceId, { replaceRelated = false } = {}) {
    setStatus(`Mapping ${services[type]?.label || type} topology from AWS…`);
    const graph = await api("/api/jetpack/topology", {
      method: "POST",
      body: JSON.stringify(scopeBody({ type, resource_id: resourceId })),
    });
    const primary = mergeGraph(graph, { replaceRelated });
    state.selectedId = primary;
    renderCanvas();
    const summary = graph.summary
      ? Object.entries(graph.summary).map(([key, value]) => `${key} ${value}`).join(" · ")
      : `${(graph.nodes || []).length} resources`;
    setStatus(`Wired diagram ready · ${summary}. Terraform will reference existing IDs.`);
    return graph;
  }

  function addExisting(item) {
    const type = item.type;
    if (!services[type] && !["vpc_peering", "flow_logs"].includes(type)) {
      setStatus(`JetPack does not map ${type} onto the canvas yet.`, true);
      return;
    }
    mapExisting(type, item.id).catch((error) => setStatus(error.message, true));
  }

  function openWizard(type, x, y, preset = {}) {
    const spec = wizardSpec(type);
    const answers = { deploy_mode: preset.mode || "create", existing_id: preset.existing_id || "" };
    spec.steps.forEach((step) => {
      (step.fields || []).forEach((field) => {
        answers[field.key] = field.default;
      });
    });
    state.wizard = { type, x, y, spec, answers, step: 0, mode: preset.mode || "create" };
    document.querySelectorAll(".jp-mode").forEach((button) => {
      button.classList.toggle("active", button.dataset.mode === state.wizard.mode);
    });
    renderWizard();
    if (typeof els.dialog.showModal === "function") els.dialog.showModal();
    else els.dialog.setAttribute("open", "open");
  }

  function closeWizard() {
    state.wizard = null;
    if (els.dialog.open) els.dialog.close();
  }

  function existingOptions(type) {
    const items = state.inventory?.groups?.[type] || [];
    if (!items.length) return `<option value="">No ${services[type]?.label || type} found — refresh inventory</option>`;
    return `<option value="">Select existing ${services[type]?.label || type}</option>` + items.map((item) =>
      `<option value="${escapeAttr(item.id)}">${escapeAttr(item.name || item.id)} — ${escapeAttr(item.summary || item.id)}</option>`
    ).join("");
  }

  function renderWizard() {
    const wizard = state.wizard;
    if (!wizard) return;
    const { spec, step, answers, mode } = wizard;
    els.wizardTitle.textContent = spec.title;
    els.wizardLede.textContent = mode === "existing"
      ? "Choose a live resource. JetPack maps related infrastructure onto the canvas with wired links and generates Terraform data sources."
      : (spec.lede || "");
    els.wizardSecurity.innerHTML = `<strong>Security & compliance</strong><ul>${(spec.security || [])
      .map((item) => `<li>${escapeAttr(item)}</li>`)
      .join("")}</ul>`;

    if (mode === "existing") {
      els.wizardSteps.innerHTML = `<span class="jp-step-pill active">1. Existing resource</span><span class="jp-step-pill">2. Auto-wire diagram</span>`;
      els.wizardBody.innerHTML = `
        <label>Existing ${escapeAttr(services[wizard.type]?.label || wizard.type)}
          <select data-key="existing_id">${existingOptions(wizard.type)}</select>
        </label>
        <p class="jp-empty">For VPC this pulls subnets, IGW, NAT, security groups, peering, flow logs, CloudWatch, and related EC2, then wires them on the canvas.</p>`;
      const select = els.wizardBody.querySelector('[data-key="existing_id"]');
      if (answers.existing_id) select.value = answers.existing_id;
      select.addEventListener("change", () => { answers.existing_id = select.value; });
      els.wizardBack.disabled = true;
      els.wizardNext.hidden = true;
      els.wizardFinish.hidden = false;
      els.wizardFinish.textContent = "Map & wire on canvas";
      return;
    }

    const current = spec.steps[step];
    els.wizardSteps.innerHTML = spec.steps
      .map((item, index) => `<span class="jp-step-pill${index === step ? " active" : ""}${index < step ? " done" : ""}">${index + 1}. ${escapeAttr(item.label)}</span>`)
      .join("");
    els.wizardBody.innerHTML = (current.fields || [])
      .map((field) => {
        const value = answers[field.key];
        if (field.type === "bool") {
          return `<label>${escapeAttr(field.label)}
            <select data-key="${escapeAttr(field.key)}">
              <option value="true" ${value ? "selected" : ""}>Yes</option>
              <option value="false" ${!value ? "selected" : ""}>No</option>
            </select></label>`;
        }
        if (field.type === "select") {
          return `<label>${escapeAttr(field.label)}
            <select data-key="${escapeAttr(field.key)}">
              ${(field.options || []).map((option) => `<option value="${escapeAttr(option.value)}" ${String(option.value) === String(value) ? "selected" : ""}>${escapeAttr(option.label)}</option>`).join("")}
            </select></label>`;
        }
        return `<label>${escapeAttr(field.label)}
          <input data-key="${escapeAttr(field.key)}" type="${field.type === "number" ? "number" : "text"}" value="${escapeAttr(value ?? "")}">
        </label>`;
      })
      .join("");
    els.wizardBody.querySelectorAll("[data-key]").forEach((input) => {
      input.addEventListener("change", () => {
        let value = input.value;
        const field = current.fields.find((item) => item.key === input.dataset.key);
        if (field?.type === "bool") value = value === "true";
        else if (field?.type === "number" || (field?.type === "select" && typeof field.default === "number")) value = Number(value);
        answers[input.dataset.key] = value;
      });
    });
    els.wizardBack.disabled = step === 0;
    const last = step >= spec.steps.length - 1;
    els.wizardNext.hidden = last;
    els.wizardFinish.hidden = !last;
    els.wizardFinish.textContent = "Place on canvas";
  }

  function collectWizardAnswers() {
    const wizard = state.wizard;
    if (!wizard) return {};
    els.wizardBody.querySelectorAll("[data-key]").forEach((input) => {
      let value = input.value;
      const field = wizard.spec.steps[wizard.step].fields.find((item) => item.key === input.dataset.key);
      if (field?.type === "bool") value = value === "true";
      else if (field?.type === "number") value = Number(value);
      else if (field?.type === "select" && typeof field.default === "number") value = Number(value);
      wizard.answers[input.dataset.key] = value;
    });
    return wizard.answers;
  }

  async function finishWizard() {
    const wizard = state.wizard;
    if (!wizard) return;
    collectWizardAnswers();
    try {
      if (wizard.mode === "existing") {
        const resourceId = wizard.answers.existing_id;
        if (!resourceId) {
          setStatus("Choose an existing resource from the list.", true);
          return;
        }
        closeWizard();
        await mapExisting(wizard.type, resourceId);
        return;
      }
      const expanded = await api("/api/jetpack/expand", {
        method: "POST",
        body: JSON.stringify({
          type: wizard.type,
          mode: "create",
          answers: { ...wizard.answers, deploy_mode: "create" },
          x: wizard.x,
          y: wizard.y,
        }),
      });
      const primary = mergeGraph(expanded);
      state.selectedId = primary;
      closeWizard();
      renderCanvas();
      setStatus(wizard.type === "vpc"
        ? "New VPC pack placed with wired subnets and gateways. Save to generate Terraform."
        : `${services[wizard.type]?.label || wizard.type} placed with secure defaults.`);
    } catch (error) {
      setStatus(error.message, true);
    }
  }

  function renderInspector() {
    const node = nodeById(state.selectedId);
    if (!node) {
      els.inspector.innerHTML = `<p class="jp-empty">Select a node on the canvas.</p>`;
      return;
    }
    const spec = services[node.type] || { label: node.type, defaults: {} };
    if (node.mode === "existing") {
      els.inspector.innerHTML = `
        <p><strong>${spec.label}</strong> <span class="jp-badge">existing</span></p>
        <p class="jp-empty">Referenced as ${escapeAttr(node.resource_id || "")}. JetPack emits Terraform that points at the live AWS resource.</p>
        <button type="button" class="jp-btn" id="jp-remap">Refresh wired topology</button>
        <button type="button" class="jp-btn ghost" id="jp-unlink">Remove links</button>`;
      els.inspector.querySelector("#jp-remap")?.addEventListener("click", () => {
        mapExisting(node.type, node.resource_id).catch((error) => setStatus(error.message, true));
      });
    } else {
      const fields = Object.keys({ ...(spec.defaults || {}), ...(node.props || {}) });
      els.inspector.innerHTML = `
        <p><strong>${spec.label}</strong></p>
        <button type="button" class="jp-btn ghost" id="jp-rewizard">Open wizard again</button>
        <label>Display name<input data-field="name" value="${escapeAttr(node.name || "")}"></label>
        ${fields.map((key) => {
          const value = node.props?.[key] ?? "";
          if (typeof value === "boolean") {
            return `<label>${key}<select data-prop="${escapeAttr(key)}">
              <option value="true" ${value ? "selected" : ""}>true</option>
              <option value="false" ${!value ? "selected" : ""}>false</option>
            </select></label>`;
          }
          return `<label>${key}<input data-prop="${escapeAttr(key)}" value="${escapeAttr(String(value))}"></label>`;
        }).join("")}
        <button type="button" class="jp-btn ghost" id="jp-unlink">Remove links</button>`;
      els.inspector.querySelector("#jp-rewizard")?.addEventListener("click", () => {
        openWizard(node.type, node.x, node.y);
      });
      els.inspector.querySelector('[data-field="name"]')?.addEventListener("input", (event) => {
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
    }
    els.inspector.querySelector("#jp-unlink")?.addEventListener("click", () => {
      state.graph.edges = state.graph.edges.filter((edge) => edge.from !== node.id && edge.to !== node.id);
      renderCanvas();
    });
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
    if (els.workspace.value !== String(payload.id)) els.workspace.value = String(payload.id);
    renderCanvas();
    renderFiles();
  }

  async function refreshWorkspaces(selectId = null) {
    const accountPk = (window.APP || {}).selection?.account_pk;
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
    const data = create || !state.workspaceId
      ? await api("/api/jetpack/workspaces", { method: "POST", body: JSON.stringify(body) })
      : await api(`/api/jetpack/workspaces/${state.workspaceId}`, { method: "POST", body: JSON.stringify(body) });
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

  async function refreshInventory() {
    setStatus("Reading existing resources with the selected account credentials…");
    try {
      const data = await api("/api/jetpack/inventory", {
        method: "POST",
        body: JSON.stringify(scopeBody()),
      });
      state.inventory = data;
      renderInventory();
      setStatus(`Inventory loaded · ${data.total || 0} resources in ${data.region}.`);
    } catch (error) {
      setStatus(error.message, true);
    }
  }

  async function runAction(action) {
    if (!state.workspaceId) await saveWorkspace(true);
    else await saveWorkspace(false);
    setStatus(`${action} running…`);
    document.querySelectorAll(".jp-ops .jp-btn").forEach((button) => { button.disabled = true; });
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
      document.querySelectorAll(".jp-ops .jp-btn").forEach((button) => { button.disabled = false; });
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
    if (!type) return;
    const bounds = els.canvas.getBoundingClientRect();
    openWizard(
      type,
      event.clientX - bounds.left + els.canvas.scrollLeft - 40,
      event.clientY - bounds.top + els.canvas.scrollTop - 20,
    );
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
  window.addEventListener("mouseup", () => { state.dragging = null; });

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
  document.getElementById("jp-refresh-inventory").addEventListener("click", () => refreshInventory());
  document.getElementById("jp-validate").addEventListener("click", () => runAction("validate"));
  document.getElementById("jp-plan").addEventListener("click", () => runAction("plan"));
  document.getElementById("jp-apply").addEventListener("click", () => {
    if (confirm("Apply this Terraform stack to the selected AWS account?")) runAction("apply");
  });
  document.getElementById("jp-destroy").addEventListener("click", () => {
    if (confirm("Destroy resources managed by this JetPack stack? Existing referenced resources are not destroyed.")) runAction("destroy");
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
  document.querySelectorAll(".jp-mode").forEach((button) => {
    button.addEventListener("click", async () => {
      if (!state.wizard) return;
      state.wizard.mode = button.dataset.mode;
      state.wizard.answers.deploy_mode = state.wizard.mode;
      state.wizard.step = 0;
      document.querySelectorAll(".jp-mode").forEach((item) => {
        item.classList.toggle("active", item.dataset.mode === state.wizard.mode);
      });
      if (state.wizard.mode === "existing" && !state.inventory) {
        try { await refreshInventory(); } catch (_error) { /* wizard still opens */ }
      }
      renderWizard();
    });
  });
  document.getElementById("jp-wizard-close").addEventListener("click", closeWizard);
  document.getElementById("jp-wizard-cancel").addEventListener("click", closeWizard);
  els.wizardBack.addEventListener("click", () => {
    collectWizardAnswers();
    if (state.wizard.step > 0) {
      state.wizard.step -= 1;
      renderWizard();
    }
  });
  els.wizardNext.addEventListener("click", () => {
    collectWizardAnswers();
    if (state.wizard.step < state.wizard.spec.steps.length - 1) {
      state.wizard.step += 1;
      renderWizard();
    }
  });
  document.getElementById("jp-wizard-form").addEventListener("submit", (event) => {
    event.preventDefault();
    finishWizard();
  });

  renderPalette();
  renderCanvas();
  renderFiles();
  renderInventory();
  refreshWorkspaces().catch((error) => setStatus(error.message, true));
  if ((window.APP || {}).selection?.account_pk) {
    refreshInventory().catch(() => {});
  }
})();
