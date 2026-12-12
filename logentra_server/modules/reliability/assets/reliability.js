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

  function mount(root) {
    const admin = window.LogentraAdmin;
    const status = root.querySelector("[role=status]");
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
        <label class="fld"><span>Sort order</span><input name="sort_order" type="number"></label>`, async data => {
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
      <p role="status"></p><p role="alert"></p>
      <div data-editor></div>
      <label class="fld"><span>Category filter</span><input data-category list="rel-categories"></label>
      <datalist id="rel-categories"></datalist>
      <div data-codes></div>
    </section>`;
  });
})();
