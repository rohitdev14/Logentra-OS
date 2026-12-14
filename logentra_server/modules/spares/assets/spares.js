(function () {
  "use strict";

  const api = (method, path, body) => window.LogbookAPI.shiftRequest(method, "/spares" + path, body);
  const can = permission => window.LogbookV4.can("spares." + permission);

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function button(text, onClick) {
    const control = node("button", text, "btn");
    control.type = "button";
    control.onclick = onClick;
    return control;
  }

  function field(form, name, label, {value, choices, type = "text", maxLength, required = false} = {}) {
    const wrapper = node("label", null, "fld");
    const input = node(choices ? "select" : type === "textarea" ? "textarea" : "input");
    if (choices) {
      input.setAttribute("aria-label", label);
      input.append(...choices.map(([key, text]) => new Option(text, key)));
    } else if (type !== "textarea") {
      input.type = type;
    }
    input.name = name;
    input.value = value ?? "";
    input.required = required;
    if (maxLength) input.maxLength = maxLength;
    wrapper.append(node("span", label), input);
    form.append(wrapper);
    return input;
  }

  function table(host, headings, rows, empty) {
    if (!rows.length) {
      host.replaceChildren(node("p", empty, "empty"));
      return;
    }
    const grid = node("table", null, "sheet");
    const head = grid.createTHead().insertRow();
    for (const title of headings) {
      const cell = node("th", title);
      cell.scope = "col";
      head.append(cell);
    }
    const body = grid.createTBody();
    for (const values of rows) {
      const row = body.insertRow();
      for (const value of values) {
        const cell = row.insertCell();
        if (value instanceof Node) cell.append(value);
        else cell.textContent = value ?? "–";
      }
    }
    host.replaceChildren(grid);
  }

  function actions(controls) {
    const container = node("div", null, "row");
    container.style.flexWrap = "wrap";
    container.append(...controls);
    return container;
  }

  const active = row => row.active ? "Active" : "Inactive";
  const activeChoices = [["", "Any status"], ["true", "Active"], ["false", "Inactive"]];
  const unitChoices = units => units.map(unit => [unit.code, unit.label + " (" + unit.code + ")"]);

  function editor(host, title, setup, save, returnFocus) {
    host.innerHTML = window.LogentraAdmin.form("", "Save");
    const form = host.querySelector("form");
    const grid = form.querySelector(".form-grid");
    const error = form.querySelector("[role=alert]");
    const submit = form.querySelector("[type=submit]");
    host.prepend(node("h3", title));
    submit.after(button("Cancel", () => {
      host.replaceChildren();
      returnFocus?.focus();
    }));
    const payload = setup(grid);
    grid.querySelector("input, select").focus();
    form.onsubmit = async event => {
      event.preventDefault();
      submit.disabled = true;
      error.hidden = true;
      try {
        await save(payload());
        host.replaceChildren();
        returnFocus?.focus();
      } catch (failure) {
        error.textContent = failure.message;
        error.hidden = false;
      } finally {
        submit.disabled = false;
      }
    };
  }

  function partFields(grid, row, units) {
    const number = field(grid, "part_number", "Part number", {value: row?.part_number, required: true, maxLength: 40});
    const name = field(grid, "name", "Name", {value: row?.name, required: true, maxLength: 120});
    const category = field(grid, "category", "Category", {value: row?.category, maxLength: 60});
    const options = unitChoices(units.filter(unit => unit.active || unit.code === row?.unit_code));
    const unit = field(grid, "unit_code", "Unit", {value: row?.unit_code || options[0]?.[0], choices: options, required: true});
    const description = field(grid, "description", "Description", {value: row?.description, type: "textarea", maxLength: 2000});
    const manufacturer = field(grid, "manufacturer", "Manufacturer", {value: row?.manufacturer, maxLength: 80});
    const manufacturerNumber = field(grid, "manufacturer_part_number", "Manufacturer part number",
      {value: row?.manufacturer_part_number, maxLength: 60});
    return () => {
      const result = {part_number: number.value, name: name.value, category: category.value,
        description: description.value, manufacturer: manufacturer.value, manufacturer_part_number: manufacturerNumber.value};
      if (unit.value !== row?.unit_code) result.unit_code = unit.value;
      return result;
    };
  }

  async function mountParts(root) {
    const me = window.Logbook.getState().me;
    const editable = can("stock") && !me?.site_id && !me?.area_id;
    const deletable = can("manage") && !me?.site_id && !me?.area_id;
    const edit = root.querySelector("[data-editor]");
    const alert = root.querySelector("[role=alert]");
    const filters = root.querySelector("[data-filters] form");
    const grid = filters.querySelector(".form-grid");
    const query = field(grid, "q", "Search parts");
    const category = field(grid, "category", "Category");
    const choices = root.querySelector("datalist");
    category.setAttribute("list", choices.id);
    const unitFilter = field(grid, "unit", "Unit filter", {choices: [["", "Any unit"]]});
    const activeFilter = field(grid, "active", "Status", {choices: activeChoices});
    const pager = root.querySelector("[data-pager]");
    const host = root.querySelector("[data-parts]");
    let units = [];
    let version = 0;

    async function change(method, path, body, page) {
      alert.textContent = "";
      await api(method, path, body);
      await refresh(page);
    }

    function open(row, page, trigger) {
      editor(edit, row ? "Edit part" : "New part", grid => partFields(grid, row, units),
        payload => change(row ? "PATCH" : "POST", row ? "/parts/" + encodeURIComponent(row.id) : "/parts", payload, page),
        trigger);
    }

    async function act(control, task) {
      control.disabled = true;
      try { await task(); }
      catch (failure) { alert.textContent = failure.message; }
      finally { control.disabled = false; }
    }

    async function load(page) {
      const sequence = ++version;
      const params = new URLSearchParams({q: query.value, category: category.value,
        unit: unitFilter.value, active: activeFilter.value, page});
      const data = await api("GET", "/parts?" + params);
      if (sequence !== version) return;
      if (data.total && page > data.pages) return load(data.pages);
      const categories = Array.from(new Set(data.items.map(row => row.category).filter(Boolean))).sort();
      choices.replaceChildren(...categories.map(value => new Option(value, value)));
      const headers = ["Part number", "Name", "Category", "Unit", "Status"];
      if (editable || deletable) headers.push("Actions");
      const rows = data.items.map(row => {
        const cells = [row.part_number, row.name, row.category, row.unit_label, row.active ? "Active" : "Retired"];
        const path = "/parts/" + encodeURIComponent(row.id);
        const controls = [];
        if (editable) {
          const editButton = button("Edit", () => open(row, page, editButton));
          const toggle = button(row.active ? "Retire" : "Reactivate",
            () => act(toggle, () => change("PATCH", path, {active: !row.active}, page)));
          controls.push(editButton, toggle);
        }
        if (deletable) {
          const remove = button("Delete", () => {
            if (window.LogentraAdmin.confirmAction("Delete " + row.part_number + "?")) {
              act(remove, () => change("DELETE", path, undefined, page));
            }
          });
          controls.push(remove);
        }
        if (controls.length) cells.push(actions(controls));
        return cells;
      });
      table(host, headers, rows, data.total || query.value || category.value || unitFilter.value || activeFilter.value
        ? "No parts match these filters." : "The parts catalog is empty.");
      pager.innerHTML = window.LogentraAdmin.pager("spares-page", data);
      for (const control of pager.querySelectorAll("button")) {
        control.onclick = () => refresh(Number(control.dataset.page));
      }
    }

    async function refresh(page = 1) {
      try { await load(page); }
      catch (failure) { alert.textContent = failure.message; }
    }

    filters.onsubmit = event => { event.preventDefault(); alert.textContent = ""; refresh(); };
    try {
      ({units} = await api("GET", "/units"));
      unitFilter.append(...unitChoices(units).map(([key, text]) => new Option(text, key)));
      if (editable) {
        const add = button("New part", () => open(null, 1, add));
        root.querySelector("[data-add]").append(add);
      }
      await refresh();
    } catch (failure) {
      alert.textContent = failure.message;
    }
  }

  function setupFields(grid, row, section, sites, me) {
    const unit = section === "units";
    const valueField = (key, label, maxLength, required = false) =>
      field(grid, key, label, {value: row?.[key], maxLength, required});
    const code = row ? null : valueField("code", unit ? "Unit code" : "Storeroom code", unit ? 12 : 20, true);
    const name = valueField(unit ? "label" : "name", unit ? "Label" : "Name", unit ? 40 : 80, true);
    const status = field(grid, "active", "Status", {value: String(row?.active ?? true), choices: activeChoices.slice(1)});
    if (unit) {
      const decimals = field(grid, "decimals", "Decimals", {value: row?.decimals ?? 0, type: "number", required: true});
      decimals.min = 0;
      decimals.max = 3;
      decimals.step = 1;
      return () => ({...(code && {code: code.value}), label: name.value, decimals: decimals.valueAsNumber,
        active: status.value === "true"});
    }
    const originalSite = row?.site_id ?? me?.site_id ?? "";
    const site = field(grid, "site_id", "Site",
      {value: originalSite, choices: [["", "No site"], ...sites.map(item => [item.id, item.name])]});
    const select = field(grid, "area_id", "Area", {choices: []});
    function setAreas(value) {
      const available = sites.find(item => item.id === site.value)?.areas || [];
      select.replaceChildren(new Option("No area", ""), ...available.map(item => new Option(item.name, item.id)));
      select.value = value ?? "";
      select.disabled = !available.length;
    }
    setAreas(row?.area_id ?? me?.area_id);
    site.onchange = () => setAreas("");
    const note = valueField("note", "Note", 500);
    return () => ({...(code && {code: code.value}), name: name.value, active: status.value === "true",
      site_id: site.value || null, area_id: select.value || null, note: note.value});
  }

  async function mountSetup(root) {
    const me = window.Logbook.getState().me;
    const global = !me?.site_id && !me?.area_id;
    const alert = root.querySelector("[role=alert]");
    const edit = root.querySelector("[data-editor]");
    const setup = (section, sites) => {
      const unit = section === "units";
      const writable = !unit || global;
      const block = root.querySelector("[data-section=" + section + "]");
      const singular = unit ? "unit" : "storeroom";
      async function refresh() {
        const result = await api("GET", "/" + section);
        const headings = unit ? ["Code", "Label", "Decimals", "Status"] : ["Code", "Name", "Site", "Area", "Status"];
        if (writable) headings.push("Actions");
        const rows = result[section].map(row => {
          const site = sites.find(item => item.id === row.site_id);
          const area = site?.areas.find(item => item.id === row.area_id);
          const cells = unit ? [row.code, row.label, row.decimals, active(row)]
            : [row.code, row.name, site?.name, area?.name, active(row)];
          if (writable) {
            const editButton = button("Edit", () => open(row, editButton));
            const toggle = button(row.active ? "Deactivate" : "Reactivate", async () => {
              toggle.disabled = true;
              alert.textContent = "";
              try { await save(row, {active: !row.active}); }
              catch (failure) { alert.textContent = failure.message; }
              finally { toggle.disabled = false; }
            });
            cells.push(actions([editButton, toggle]));
          }
          return cells;
        });
        table(block.querySelector(".table-wrap"), headings, rows, "No " + section + " yet.");
      }
      async function save(row, body) {
        const key = unit ? row?.code : row?.id;
        await api(row ? "PATCH" : "POST", "/" + section + (row ? "/" + encodeURIComponent(key) : ""), body);
        await refresh();
      }
      function open(row, trigger) {
        editor(edit, (row ? "Edit " : "Add ") + singular,
          grid => setupFields(grid, row, section, sites, me), body => save(row, body), trigger);
      }
      if (writable) {
        const add = button(unit ? "Add unit" : "Add storeroom", () => open(null, add));
        block.querySelector("[data-add]").append(add);
      }
      return refresh();
    };
    try {
      const sites = await window.LogbookAPI.listSites();
      await Promise.all([setup("storerooms", sites), setup("units", sites)]);
    } catch (failure) {
      alert.textContent = failure.message;
    }
  }

  function register(name, mount, html) {
    window.LogentraModules.register("spares." + name, () => {
      queueMicrotask(() => {
        const root = document.querySelector("[data-spares=" + name + "]");
        if (root && !root.dataset.bound) {
          root.dataset.bound = "true";
          mount(root);
        }
      });
      return html;
    });
  }

  register("parts", mountParts, `<section data-spares="parts" style="min-width:0">
    <h2>Spare parts</h2>
    <div data-add></div><div data-editor></div>
    <div data-filters>${window.LogentraAdmin.filters("")}</div>
    <datalist id="spares-categories"></datalist><p role="alert"></p>
    <div class="table-wrap" tabindex="0" aria-label="Parts catalog" data-parts></div>
    <div data-pager></div>
  </section>`);
  register("setup", mountSetup, `<section data-spares="setup" style="min-width:0">
    <h2>Spare parts setup</h2><div data-editor></div><p role="alert"></p>
    <section data-section="storerooms"><h3>Storerooms</h3><div data-add></div>
      <div class="table-wrap" tabindex="0" aria-label="Storerooms"></div></section>
    <section data-section="units"><h3>Units</h3><div data-add></div>
      <div class="table-wrap" tabindex="0" aria-label="Units"></div></section>
  </section>`);
})();
