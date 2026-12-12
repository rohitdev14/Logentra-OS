(function () {
  "use strict";

  const request = (method, path, body) => window.LogbookAPI.shiftRequest(method, "/reliability" + path, body);

  function node(tag, text) {
    const result = document.createElement(tag);
    if (text != null) result.textContent = text;
    return result;
  }

  function button(label, click) {
    const control = node("button", label);
    control.type = "button";
    control.className = "btn";
    control.onclick = click;
    return control;
  }

  function option(label, value) {
    return new Option(label, value);
  }

  function fillCategories(root) {
    const state = window.Logbook.getState();
    const field = state.equipmentFields.find(item => item.key === "category");
    const categories = new Set((state.equipment || []).map(item => String(item.values?.[field?.id] ?? "").trim()));
    categories.delete("");
    root.querySelector("datalist").replaceChildren(...Array.from(categories).sort().map(value => option(value, value)));
  }

  function utcValue(value) {
    return value ? value.replace(/Z$/, "") : "";
  }

  async function bindCloseOut(root) {
    const form = root.querySelector("[data-close-out]");
    const status = form.querySelector("[role=status]");
    const error = form.querySelector("[role=alert]");
    function show(settings) {
      form.elements.require_at.value = settings.require_at;
      form.elements.tracking_start.value = utcValue(settings.tracking_start);
    }
    async function save(body) {
      const buttons = [...form.querySelectorAll("button")];
      buttons.forEach(button => { button.disabled = true; });
      error.textContent = "";
      try {
        show(await request("PATCH", "/settings", body));
        status.textContent = "Close-out settings saved.";
      } catch (failure) {
        error.textContent = failure.message;
      } finally {
        buttons.forEach(button => { button.disabled = false; });
      }
    }
    try {
      show(await request("GET", "/settings"));
      form.onsubmit = event => {
        event.preventDefault();
        save({require_at: form.elements.require_at.value, tracking_start: form.elements.tracking_start.value + "Z"});
      };
      form.querySelector("[data-require-done]").onclick = () => save({require_at: "done"});
    } catch (failure) {
      error.textContent = failure.message;
    }
  }

  function mount(root) {
    const admin = window.LogentraAdmin;
    const status = root.querySelector("[data-library-status]");
    const failure = root.querySelector("[role=alert]");
    const tabs = root.querySelector("[data-dimensions]");
    const list = root.querySelector("[data-codes]");
    const editor = root.querySelector("[data-editor]");
    const category = root.querySelector("[data-category]");
    let dimensions = [];
    let selected = "";
    let codes = [];
    let busy = false;
    let filterVersion = 0;

    async function run(action) {
      if (busy) return;
      busy = true;
      failure.textContent = "";
      try { await action(); }
      catch (error) { failure.textContent = error.message; }
      finally { busy = false; }
    }

    function showTabs() {
      tabs.replaceChildren(...dimensions.map(dimension => {
        const control = button(dimension.label, () => run(async () => {
          selected = dimension.key;
          editor.replaceChildren();
          await refresh();
          tabs.querySelector('[aria-pressed="true"]')?.focus();
        }));
        control.setAttribute("aria-pressed", String(selected === dimension.key));
        return control;
      }));
    }

    async function paint() {
      const version = ++filterVersion;
      const filter = category.value.trim();
      const path = "/codes?dimension=" + encodeURIComponent(selected);
      const visible = filter ? (await request("GET", path + "&category=" + encodeURIComponent(filter))).codes : codes;
      if (version !== filterVersion) return;
      const children = new Map();
      for (const code of visible) {
        const siblings = children.get(code.parent_id) || [];
        siblings.push(code);
        children.set(code.parent_id, siblings);
      }
      const byId = new Map(visible.map(code => [code.id, code]));
      const tree = node("ul");
      tree.className = "plain-list";
      function item(code) {
        const row = node("li");
        row.dataset.relCode = code.code;
        const name = node("strong", code.code + " · " + code.label);
        if (!code.active) name.className = "tiny";
        const description = code.children ? "Group" : code.selectable ? "Selectable" : "Unavailable for selection";
        row.append(name, node("p", [description, code.active ? "Active" : "Inactive", code.equipment_category].filter(Boolean).join(" · ")));
        const actions = node("div");
        actions.className = "row";
        actions.append(button("Edit", () => editCode(code)),
          button(code.active ? "Deactivate" : "Activate", () => run(async () => {
            await request("PATCH", "/codes/" + encodeURIComponent(code.id), {active: !code.active});
            status.textContent = code.active ? "Code deactivated." : "Code activated.";
            await refresh();
          })),
          button("Delete", () => {
            if (!admin.confirmAction("Delete " + code.code + "?")) return;
            run(async () => {
              await request("DELETE", "/codes/" + encodeURIComponent(code.id));
              status.textContent = "Code deleted.";
              await refresh();
            });
          }));
        row.append(actions);
        if (children.has(code.id)) {
          const nested = node("ul");
          nested.append(...children.get(code.id).map(item));
          row.append(nested);
        }
        return row;
      }
      tree.append(...visible.filter(code => !byId.has(code.parent_id)).map(item));
      list.replaceChildren(tree.childElementCount ? tree : node("p", "No codes found."));
    }

    async function refresh() {
      dimensions = (await request("GET", "/dimensions")).dimensions;
      selected ||= dimensions[0]?.key || "";
      codes = (await request("GET", "/codes?dimension=" + encodeURIComponent(selected))).codes;
      showTabs();
      await paint();
    }

    function bindEditor(title, fields, save) {
      editor.innerHTML = admin.form(fields, "Save");
      editor.prepend(node("h3", title));
      editor.append(button("Cancel", () => editor.replaceChildren()));
      const form = editor.querySelector("form");
      form.onsubmit = event => {
        event.preventDefault();
        run(async () => {
          await save(Object.fromEntries(new FormData(form)));
          editor.replaceChildren();
          await refresh();
        });
      };
      return form;
    }

    function editCode(code) {
      const form = bindEditor(code ? "Edit code" : "Add code", `
        <label class="fld"><span>Code</span><input name="code" maxlength="32" required></label>
        <label class="fld"><span>Label</span><input name="label" maxlength="80" required></label>
        <label class="fld"><span>Equipment category</span><input name="category" list="rel-categories" maxlength="80"></label>
        <label class="fld"><span>Parent group</span><select name="parent"></select></label>
        <label class="fld"><span>Sort order</span><input name="sort_order" type="number" min="0" max="9999"></label>`, async data => {
        const body = {label: data.label, equipment_category: data.category, parent_id: data.parent || null};
        if (data.sort_order !== "") body.sort_order = Number(data.sort_order);
        const path = code ? "/codes/" + encodeURIComponent(code.id) : "/codes";
        if (!code) Object.assign(body, {dimension_key: selected, code: data.code});
        await request(code ? "PATCH" : "POST", path, body);
        status.textContent = "Code saved.";
      });
      const fields = form.elements;
      fields.code.value = code?.code || "";
      fields.code.disabled = Boolean(code);
      fields.label.value = code?.label || "";
      fields.category.value = code?.equipment_category || "";
      fields.sort_order.value = code?.sort_order ?? "";
      fields.parent.replaceChildren(option("Top level", ""),
        ...codes.filter(item => !item.parent_id && item.id !== code?.id).map(item => option(item.code + " · " + item.label, item.id)));
      fields.parent.value = code?.parent_id || "";
      fields.parent.disabled = Boolean(code?.children);
      (code ? fields.label : fields.code).focus();
    }

    root.querySelector("[data-add]").onclick = () => editCode(null);
    root.querySelector("[data-settings]").onclick = () => {
      const dimension = dimensions.find(item => item.key === selected);
      if (!dimension) return;
      const form = bindEditor("Edit dimension", `
        <label class="fld"><span>Label</span><input name="label" maxlength="80" required></label>
        <label class="fld"><span>Required</span><input name="required" type="checkbox"></label>
        <label class="fld"><span>Active</span><input name="active" type="checkbox"></label>`, async data => {
        await request("PATCH", "/dimensions/" + encodeURIComponent(dimension.key),
          {label: data.label, required: Boolean(data.required), active: Boolean(data.active)});
        status.textContent = "Dimension saved.";
      });
      form.elements.label.value = dimension.label;
      form.elements.required.checked = dimension.required;
      form.elements.active.checked = dimension.active;
      form.elements.label.focus();
    };
    root.querySelector("[data-starter]").onclick = () => run(async () => {
      const {created, skipped} = await request("POST", "/codes/starter");
      status.textContent = `Created ${created}, skipped ${skipped}.`;
      await refresh();
    });
    category.onchange = () => run(paint);
    fillCategories(root);
    bindCloseOut(root);
    run(refresh);
  }

  window.LogentraModules.register("reliability.codes", () => {
    queueMicrotask(() => {
      const root = document.querySelector("[data-rel-library]");
      if (root && !root.dataset.bound) {
        root.dataset.bound = "true";
        mount(root);
      }
    });
    return `<section data-rel-library>
      <h2>Failure codes</h2>
      <div class="row" role="group" aria-label="Failure dimensions" data-dimensions></div>
      <div class="row">
        <button class="btn" type="button" data-add>Add code</button>
        <button class="btn" type="button" data-settings>Edit dimension</button>
        <button class="btn" type="button" data-starter>Load starter codes</button>
      </div>
      <p role="status" data-library-status></p><p role="alert"></p>
      <div data-editor></div>
      <label class="fld"><span>Category filter</span><input data-category list="rel-categories"></label>
      <datalist id="rel-categories"></datalist>
      <div data-codes></div>
      <section class="card">
        <h3>Close-out</h3>
        <form class="admin-form" data-close-out>
          <div class="form-grid">
            <label class="fld"><span>Require failure details</span>
              <select name="require_at"><option value="off">Off</option><option value="done">At completion</option>
                <option value="closed">At closure</option></select>
            </label>
            <label class="fld"><span>Tracking start (UTC)</span>
              <input type="datetime-local" name="tracking_start" step="1" required>
            </label>
          </div>
          <p class="tiny">Tracking start records when the installation began collecting failure details.</p>
          <button class="btn btn-primary" type="submit">Save close-out settings</button>
          <button class="btn" type="button" data-require-done>Require at completion</button>
          <p role="status"></p><p role="alert"></p>
        </form>
      </section>
    </section>`;
  });
  window.LogentraModules.registerWorkOrderPanel("reliability.failure", {
    render(_order, ctx) {
      const requirements = ctx.requirements.length
        ? `<ul class="wo-requirements">${ctx.requirements.map(item => `<li>${ctx.esc(item.message)}</li>`).join("")}</ul>`
        : "";
      return `<section class="card" data-failure-details><h3>Failure details</h3>${requirements}
        <p role="status">Loading failure details…</p><p role="alert" data-failure-error></p><div data-failure-form></div>
      </section>`;
    },

    async bind(root, order, ctx) {
      const section = root.querySelector("[data-failure-details]");
      if (!section || section.dataset.bound) return;
      section.dataset.bound = "true";
      const status = section.querySelector("[role=status]");
      const error = section.querySelector("[data-failure-error]");
      const path = "/work-orders/" + encodeURIComponent(order.id);
      try {
        const record = await request("GET", path);
        const category = record.equipment_category || "";
        const {codes} = await request("GET", "/codes?active=true&category=" + encodeURIComponent(category));
        if (!section.isConnected) return;
        const host = section.querySelector("[data-failure-form]");
        host.innerHTML = window.LogentraAdmin.form(`
          <label class="fld"><span>Did the equipment stop or lose its function?</span>
            <select name="answer"><option value="">Not answered</option><option value="yes">Yes</option><option value="no">No</option></select>
          </label>
          <label class="fld"><span>Failed at (UTC)</span><input name="failed_at" type="datetime-local" step="any">
            <small data-failed-default></small></label>
          <label class="fld"><span>Restored at (UTC)</span><input name="restored_at" type="datetime-local" step="any">
            <small data-restored-default></small></label>
          <div data-failure-codes></div>
          <label class="fld"><span>Note</span><textarea name="note" maxlength="2000"></textarea></label>`, "Save failure details");
        const form = host.querySelector("form");
        const fields = form.elements;
        fields.answer.value = record.is_failure === true ? "yes" : record.is_failure === false ? "no" : "";
        fields.failed_at.value = utcValue(record.failed_at);
        fields.restored_at.value = utcValue(record.restored_at);
        fields.note.value = record.note || "";
        const defaultHint = value => "Resolved time: " + (value || "—");
        form.querySelector("[data-failed-default]").textContent = defaultHint(record.failed_at_effective);
        form.querySelector("[data-restored-default]").textContent = defaultHint(record.restored_at_effective);
        const selects = new Map();
        for (const dimension of record.dimensions.filter(item => item.active)) {
          const label = node("label");
          label.className = "fld";
          const select = node("select");
          const saved = record.codes[dimension.key];
          select.append(option("No code selected", ""));
          const groups = new Map();
          const candidates = codes.filter(item => item.dimension_key === dimension.key && item.selectable &&
            (category || !item.equipment_category));
          for (const code of candidates) {
            const choice = option(code.code + " · " + code.label, code.id);
            if (!code.parent_id) {
              select.append(choice);
              continue;
            }
            if (!groups.has(code.parent_id)) {
              const group = node("optgroup");
              group.label = codes.find(item => item.id === code.parent_id)?.label || "Group";
              groups.set(code.parent_id, group);
              select.append(group);
            }
            groups.get(code.parent_id).append(choice);
          }
          if (saved && !candidates.some(item => item.id === saved.id)) {
            select.append(option(saved.code + " · " + saved.label + " (saved)", saved.id));
          }
          select.value = saved?.id || "";
          label.append(node("span", dimension.label + (dimension.required ? " (required at close-out)" : "")), select);
          form.querySelector("[data-failure-codes]").append(label);
          selects.set(dimension.key, select);
        }
        const editable = ctx.can("reliability.record") && (ctx.can("workorders.create") || ctx.can("workorders.assign"));
        fields.answer.disabled = fields.failed_at.disabled = fields.restored_at.disabled = fields.note.disabled = !editable;
        const toggleCodes = () => selects.forEach(select => { select.disabled = !editable || fields.answer.value !== "yes"; });
        fields.answer.onchange = toggleCodes;
        toggleCodes();
        const submit = form.querySelector("button");
        submit.hidden = !editable;
        status.textContent = "";
        form.onsubmit = async event => {
          event.preventDefault();
          if (!editable || submit.disabled) return;
          submit.disabled = true;
          error.textContent = "";
          try {
            const answer = fields.answer.value;
            const iso = field => field.value ? field.value + "Z" : null;
            await request("PUT", path, {
              is_failure: answer ? answer === "yes" : null,
              failed_at: iso(fields.failed_at), restored_at: iso(fields.restored_at),
              codes: answer === "yes" ? Object.fromEntries([...selects].map(([key, select]) => [key, select.value || null])) : {},
              note: fields.note.value,
            });
            await ctx.reload();
          } catch (failure) {
            error.textContent = failure.message;
          } finally {
            submit.disabled = false;
          }
        };
      } catch (failure) {
        status.textContent = "";
        error.textContent = failure.message;
      }
    },
  });
})();
