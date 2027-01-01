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
      host.close?.();
      host.replaceChildren();
      returnFocus?.focus();
    }));
    const payload = setup(grid);
    if (host instanceof HTMLDialogElement) {
      host.setAttribute("aria-label", title);
      host.showModal();
    }
    grid.querySelector("input, select, textarea").focus();
    form.onsubmit = async event => {
      event.preventDefault();
      submit.disabled = true;
      error.hidden = true;
      try {
        await save(payload());
        host.close?.();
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

  const lowChoices = [["", "All stock"], ["true", "Below minimum"]];
  const display = (row, key) => row[key] == null ? "–" : row[key].toFixed(row.decimals);
  const flags = row => [row.negative && "Negative", row.below_minimum && "Below minimum"].filter(Boolean).join(" · ");
  const movementColumns = ["Time (UTC)", "Part", "Storeroom", "Kind", "Quantity", "Balance after", "Reason", "Reference", "Note", "Actor"];
  const movementCells = row => [row.created_at, row.part_number, row.storeroom_code, row.kind,
    display(row, "quantity"), display(row, "balance_after"), row.reason, row.reference, row.note, row.actor];

  function scrollArea(label) {
    const host = node("div", null, "table-wrap");
    host.tabIndex = 0;
    host.setAttribute("aria-label", label);
    return host;
  }

  function equipmentChoices() {
    return (window.Logbook.getState().equipmentIndex || []).map(item => [item.id, item.tag]);
  }

  function exportControl(filename, filters, error) {
    const link = node("a", "Export CSV", "btn");
    function update() {
      const params = filters();
      params.delete("page");
      params.delete("page_size");
      link.href = "/api/spares/" + filename + (params.size ? "?" + params : "");
    }
    update();
    link.onclick = async event => {
      event.preventDefault();
      update();
      error.textContent = "";
      try {
        const response = await api("GET", link.getAttribute("href").slice("/api/spares".length));
        const url = URL.createObjectURL(await response.blob());
        const download = node("a");
        download.href = url;
        download.download = filename;
        download.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        if (response.headers.get("X-Logentra-Truncated") === "true") {
          error.textContent = "The export includes the newest 100,000 matching movements.";
        }
      } catch (failure) {
        error.textContent = failure.message;
      }
    };
    return {link, update};
  }

  function usedOnEquipment(host, part, initial) {
    const list = scrollArea("Linked equipment");
    const error = node("p");
    error.setAttribute("role", "alert");
    const dialog = node("dialog");
    dialog.style.maxWidth = "min(42rem, 94vw)";
    const controls = actions([]);
    host.append(node("h4", "Used on equipment"), controls, error, list, dialog);
    const partId = encodeURIComponent(part.id);
    let linked = initial;
    const path = eid => "/equipment/" + encodeURIComponent(eid) + "/parts/" + partId;

    async function reload() {
      ({equipment: linked} = await api("GET", "/parts/" + partId + "/equipment"));
      paint();
      controls.querySelector("button")?.focus();
    }

    function editLink(row, trigger) {
      const options = equipmentChoices().filter(([id]) => !linked.some(item => item.equipment_id === id));
      editor(dialog, row ? "Edit link note" : "Link equipment", fields => {
        const equipment = row ? null : field(fields, "equipment_id", "Equipment", {
          choices: [["", "Choose equipment"], ...options], required: true,
        });
        const note = field(fields, "note", "Note", {type: "textarea", maxLength: 500, value: row?.note});
        return () => ({equipmentId: row?.equipment_id ?? equipment.value, note: note.value});
      }, async ({equipmentId, note}) => {
        await api("PUT", path(equipmentId), {note});
        await reload();
      }, trigger);
    }

    function paint() {
      const editable = can("stock");
      const headers = ["Tag", "Name", "Note"];
      if (editable) headers.push("Actions");
      table(list, headers, linked.map(row => {
        const cells = [row.tag, row.name, row.note];
        if (editable) {
          const edit = button("Edit note", () => editLink(row, edit));
          const unlink = button("Unlink", async () => {
            error.textContent = "";
            unlink.disabled = true;
            try {
              await api("DELETE", path(row.equipment_id));
              await reload();
            } catch (failure) {
              error.textContent = failure.message;
              unlink.disabled = false;
            }
          });
          cells.push(actions([edit, unlink]));
        }
        return cells;
      }), "No equipment linked.");
    }
    if (can("stock")) {
      const add = button("Link equipment", () => editLink(null, add));
      controls.append(add);
    }
    paint();
  }

  async function details(host, part, trigger) {
    const [item, recent] = await Promise.all([api("GET", "/parts/" + encodeURIComponent(part.id)),
      api("GET", "/movements?" + new URLSearchParams({part_id: part.id, page_size: 10}))]);
    const stock = scrollArea("Stock by storeroom");
    const history = scrollArea("Recent movements");
    const close = button("Close details", () => { host.replaceChildren(); trigger.focus(); });
    host.replaceChildren(node("h3", part.part_number + " · " + part.name), close, stock, node("h4", "Recent movements"), history);
    table(stock, ["Storeroom", "On hand", "Minimum", "Reorder", "Flags"], item.stock.map(row =>
      [row.storeroom_code, display(row, "on_hand"), display(row, "minimum"), display(row, "reorder_quantity"), flags(row)]), "No stock yet.");
    table(history, movementColumns, recent.items.map(movementCells), "No movements yet.");
    usedOnEquipment(host, part, item.equipment);
    close.focus();
  }

  function amountField(host, name, label, decimals, value, signed = false) {
    const input = field(host, name, label, {type: "number", value});
    input.step = String(10 ** -decimals);
    if (!signed) input.min = "0";
    input.style.width = "9em";
    return input;
  }

  async function inventory(root, history) {
    const message = node("p");
    message.setAttribute("role", "alert");
    const edit = node("dialog");
    edit.style.maxWidth = "min(42rem, 94vw)";
    const filters = node("div");
    filters.innerHTML = window.LogentraAdmin.filters("");
    const grid = filters.querySelector(".form-grid");
    const host = scrollArea(history ? "Movement ledger" : "Stock levels");
    const pager = node("div");
    const toolbar = actions([]);
    root.replaceChildren(toolbar, edit, filters, message, host, pager);
    async function run(task) {
      message.textContent = "";
      try { await task(); }
      catch (failure) { message.textContent = failure.message; }
    }
    await run(async () => {
      const {storerooms} = await api("GET", "/storerooms");
      const rooms = storerooms.map(row => [row.id, row.code + " · " + row.name]);
      const room = field(grid, "storeroom_id", "Storeroom", {choices: [["", "All storerooms"], ...rooms]});
      const parts = [];
      if (history || can("stock")) {
        for (let page = 1; ; page++) {
          const result = await api("GET", "/parts?page_size=200&page=" + page);
          parts.push(...result.items);
          if (page >= result.pages) break;
        }
      }
      const options = parts.map(row => [row.id, row.part_number + " · " + row.name]);
      if (history) {
        field(grid, "part_id", "Part", {choices: [["", "All parts"], ...options]});
        const kinds = ["receipt", "adjustment", "transfer_out", "transfer_in", "issue", "return"];
        field(grid, "kind", "Kind", {choices: [["", "All kinds"], ...kinds.map(k => [k, k])]});
        field(grid, "from", "From", {type: "date"});
        field(grid, "to", "To", {type: "date"});
      } else {
        field(grid, "q", "Search stock");
        field(grid, "below_minimum", "Below minimum", {choices: lowChoices});
      }

      function open(title, kind, trigger) {
        const key = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
        editor(edit, title, fields => {
          const part = field(fields, "part_id", "Part", {choices: options, required: true, value: parts[0]?.id});
          field(fields, "storeroom_id", kind === "transfer" ? "From storeroom" : "Stock location",
            {choices: rooms, value: room.value || rooms[0]?.[0], required: true});
          if (kind === "transfer") field(fields, "to_storeroom_id", "To storeroom", {choices: rooms, required: true});
          const amount = amountField(fields, "quantity", kind === "count" ? "Counted quantity" : "Quantity", 0, "", kind === "adjustment");
          amount.required = true;
          part.onchange = () => { amount.step = String(10 ** -(parts[part.selectedIndex]?.decimals || 0)); };
          part.onchange();
          if (kind === "adjustment") field(fields, "reason", "Reason", {required: true, value: "correction",
            choices: ["count", "damage", "loss", "found", "correction", "opening", "other"].map(k => [k, k])});
          if (kind === "receipt") field(fields, "reference", "Reference", {maxLength: 80});
          field(fields, "note", "Note", {maxLength: 500});
          return () => ({...Object.fromEntries(new FormData(fields.closest("form"))), kind, idempotency_key: key});
        }, async payload => {
          const result = await api("POST", "/movements", payload);
          message.textContent = result.negative ? "Negative stock" : result.unchanged ? "Count unchanged" : "Stock updated";
          await load();
        }, trigger);
      }

      if (!history && can("stock")) {
        const add = button("Set levels", () => {
          editor(edit, "Set levels", fields => {
            const part = field(fields, "part_id", "Part", {choices: options, value: parts[0]?.id, required: true});
            field(fields, "storeroom_id", "Stock location", {choices: rooms, required: true, value: room.value || rooms[0]?.[0]});
            const min = amountField(fields, "minimum", "Minimum", 0);
            const reorder = amountField(fields, "reorder_quantity", "Reorder", 0);
            part.onchange = () => { min.step = reorder.step = String(10 ** -(parts[part.selectedIndex]?.decimals || 0)); };
            part.onchange();
            return () => {
              const payload = Object.fromEntries(new FormData(fields.closest("form")));
              if (!min.value) delete payload.minimum;
              if (!reorder.value) delete payload.reorder_quantity;
              return payload;
            };
          }, async payload => {
            await api("PUT", "/stock/levels", payload);
            await load();
          }, add);
        });
        toolbar.append(add);
        for (const [title, kind] of [["Receive", "receipt"], ["Adjust", "adjustment"], ["Transfer", "transfer"], ["Count", "count"]]) {
          const control = button(title, () => open(title, kind, control));
          toolbar.append(control);
        }
      }

      function stockCells(row) {
        const cells = [row.part_number, row.name, row.storeroom_code, display(row, "on_hand") + " " + row.unit];
        if (!can("stock")) return [...cells, display(row, "minimum"), display(row, "reorder_quantity"), flags(row)];
        const min = node("div"), reorder = node("div");
        const a = amountField(min, "minimum", "Minimum", row.decimals, row.minimum);
        const b = amountField(reorder, "reorder_quantity", "Reorder", row.decimals, row.reorder_quantity);
        const save = button("Save levels", () => run(async () => {
          if (!a.reportValidity() || !b.reportValidity()) return;
          await api("PUT", "/stock/levels", {part_id: row.part_id, storeroom_id: row.storeroom_id,
            minimum: a.value || null, reorder_quantity: b.value || null});
          await load(current);
        }));
        return [...cells, min, reorder, flags(row), save];
      }

      let current = 1;
      const form = filters.querySelector("form");
      function inventoryFilters() {
        const params = new URLSearchParams(new FormData(form));
        if (!params.get("below_minimum")) params.delete("below_minimum");
        return params;
      }
      const download = exportControl(history ? "movements.csv" : "stock.csv", inventoryFilters, message);
      toolbar.append(download.link);
      form.addEventListener("input", download.update);
      async function load(page = 1) {
        const params = inventoryFilters();
        download.update();
        params.set("page", page);
        const data = await api("GET", (history ? "/movements?" : "/stock?") + params);
        current = page;
        const columns = ["Part", "Name", "Storeroom", "On hand", "Minimum", "Reorder", "Flags"];
        if (can("stock")) columns.push("Actions");
        table(host, history ? movementColumns : columns, data.items.map(history ? movementCells : stockCells), "No matching rows.");
        pager.innerHTML = window.LogentraAdmin.pager("inventory-page", data);
        for (const control of pager.querySelectorAll("button")) control.onclick = () => run(() => load(Number(control.dataset.page)));
      }
      filters.querySelector("form").onsubmit = event => { event.preventDefault(); run(() => load()); };
      await load();
    });
  }

  function tabs(root) {
    const catalog = root.querySelector("[data-catalog]");
    const panel = node("div");
    const strip = actions([]);
    catalog.before(strip);
    root.append(panel);
    for (const title of ["Parts", "Stock", "Movements"]) {
      const control = button(title, () => {
        for (const tab of strip.children) tab.setAttribute("aria-pressed", String(tab === control));
        catalog.hidden = title !== "Parts";
        panel.hidden = !catalog.hidden;
        if (catalog.hidden) inventory(panel, title === "Movements");
        else catalog.querySelector("[data-filters] form").requestSubmit();
      });
      control.setAttribute("aria-pressed", String(title === "Parts"));
      strip.append(control);
    }
    mountParts(catalog);
  }

  async function stockSetup(root, alert) {
    const block = node("section");
    root.append(block);
    block.append(node("h3", "Stock policy and integrity"));
    const settings = await api("GET", "/settings");
    const policy = field(block, "negative_stock", "Negative stock", {value: settings.negative_stock,
      choices: [["allow", "Allow and flag"], ["block", "Block"]]});
    const report = node("div");
    async function check(rebuild) {
      try {
        const data = await api(rebuild ? "POST" : "GET", rebuild ? "/integrity/rebuild" : "/integrity");
        report.replaceChildren(node("p", data.ok ? "Balances match the ledger." : "Differences found"));
        for (const row of data.differences) report.append(node("p", row.part_id + " / " + row.storeroom_id +
          " · On hand " + (row.on_hand_milli == null ? "missing" : row.on_hand_milli / 1000) +
          " · Sum " + row.sum_milli / 1000 + " · Last balance " + row.balance_after_milli / 1000));
      } catch (failure) { alert.textContent = failure.message; }
    }
    block.append(actions([button("Save policy", async () => {
      try { await api("PATCH", "/settings", {negative_stock: policy.value}); alert.textContent = "Stock policy saved"; }
      catch (failure) { alert.textContent = failure.message; }
    }), button("Check integrity", () => check(false)), button("Rebuild", () => {
      if (window.LogentraAdmin.confirmAction("Rebuild balances from the ledger?")) check(true);
    })]), report);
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
    const low = field(grid, "below_minimum", "Below minimum", {choices: lowChoices});
    const activeFilter = field(grid, "active", "Status", {choices: activeChoices});
    const equipmentFilter = field(grid, "equipment_id", "Equipment filter", {
      choices: [["", "All equipment"], ...equipmentChoices()],
    });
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

    function catalogFilters() {
      const params = new URLSearchParams({q: query.value, category: category.value,
        unit: unitFilter.value, active: activeFilter.value, equipment_id: equipmentFilter.value});
      if (low.value) params.set("below_minimum", low.value);
      return params;
    }
    const download = exportControl("parts.csv", catalogFilters, alert);
    root.querySelector("[data-add]").append(download.link);
    filters.addEventListener("input", download.update);

    async function load(page) {
      const sequence = ++version;
      const params = catalogFilters();
      params.set("page", page);
      download.update();
      const data = await api("GET", "/parts?" + params);
      if (sequence !== version) return;
      if (data.total && page > data.pages) return load(data.pages);
      const categories = Array.from(new Set(data.items.map(row => row.category).filter(Boolean))).sort();
      choices.replaceChildren(...categories.map(value => new Option(value, value)));
      const headers = ["Part number", "Name", "Category", "Unit", "Status", "On hand", "Stock"];
      headers.push("Actions");
      const rows = data.items.map(row => {
        const cells = [row.part_number, row.name, row.category, row.unit_label, row.active ? "Active" : "Retired"];
        const path = "/parts/" + encodeURIComponent(row.id);
        cells.push(display(row, "on_hand_total"), row.below_minimum ? node("span", "Below minimum", "badge") : "");
        const detail = button("Details", () => act(detail, () => details(edit, row, detail)));
        const controls = [detail];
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
      table(host, headers, rows, data.total || query.value || category.value || unitFilter.value || activeFilter.value || equipmentFilter.value || low.value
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
      if (global) await stockSetup(root, alert);
      const sites = await window.LogbookAPI.listSites();
      await Promise.all([setup("storerooms", sites), setup("units", sites)]);
    } catch (failure) {
      alert.textContent = failure.message;
    }
  }

  window.LogentraModules.registerWorkOrderPanel("spares.parts", {
    render() {
      return '<section class="card" data-work-order-parts style="min-width:0"></section>';
    },
    async bind(root, order) {
      const panel = root.querySelector("[data-work-order-parts]");
      if (!panel || panel.dataset.bound) return;
      panel.dataset.bound = "true";
      const path = "/work-orders/" + encodeURIComponent(order.id) + "/parts";
      const status = node("p");
      status.setAttribute("role", "status");
      const error = node("p");
      error.setAttribute("role", "alert");
      const controls = actions([]);
      const host = scrollArea("Parts used");
      const dialog = node("dialog");
      dialog.style.maxWidth = "min(42rem, 94vw)";
      const history = scrollArea("Part history");
      const disclosure = node("details");
      disclosure.append(node("summary", "Part history"), history);
      panel.append(status, error, controls, host, disclosure, dialog);
      let data, parts, rooms;

      async function editPart(row, trigger) {
        error.textContent = "";
        trigger.disabled = true;
        try {
          if (!rooms) rooms = (await api("GET", "/storerooms?active=true")).storerooms;
          if (!row && !parts) {
            parts = [];
            for (let page = 1; ; page++) {
              const catalog = await api("GET", "/parts?active=true&page_size=200&page=" + page);
              parts.push(...catalog.items);
              if (page >= catalog.pages) break;
            }
            const rank = id => data.suggestions.includes(id) ? data.suggestions.indexOf(id) : Infinity;
            parts.sort((a, b) => rank(a.id) - rank(b.id));
          }
          let key, previous;
          editor(dialog, row ? "Return part" : "Add part", fields => {
            const part = row ? null : field(fields, "part_id", "Part", {
              choices: parts.map(item => [item.id, item.part_number + " · " + item.name]),
              value: parts[0]?.id, required: true,
            });
            const room = row ? null : field(fields, "storeroom_id", "Storeroom", {choices: [], required: true});
            if (row) fields.append(node("p", row.part_number + " · " + row.storeroom_code));
            const amount = amountField(fields, "quantity", "Quantity", row?.decimals ?? 0);
            amount.required = true;
            if (row) amount.max = row.net;
            field(fields, "note", "Note", {type: "textarea", maxLength: 500});
            async function stock() {
              const current = parts[part.selectedIndex];
              room.replaceChildren();
              if (!current) return;
              amount.step = String(10 ** -current.decimals);
              try {
                const balances = new Map();
                for (let page = 1; ; page++) {
                  const result = await api("GET", "/stock?" + new URLSearchParams({part_id: current.id, page_size: 200, page}));
                  for (const item of result.items) balances.set(item.storeroom_id, item.on_hand);
                  if (page >= result.pages) break;
                }
                if (part.value !== current.id) return;
                room.replaceChildren(...rooms.map(item => new Option(
                  item.code + " · " + (balances.get(item.id) ?? 0).toFixed(current.decimals) + " on hand", item.id)));
              } catch (failure) { error.textContent = failure.message; }
            }
            if (part) {
              part.onchange = stock;
              stock();
            }
            return () => {
              const payload = Object.fromEntries(new FormData(fields.closest("form")));
              if (row) Object.assign(payload, {part_id: row.part_id, storeroom_id: row.storeroom_id});
              const fingerprint = JSON.stringify(payload);
              if (fingerprint !== previous) key = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
              previous = fingerprint;
              return {...payload, idempotency_key: key};
            };
          }, async payload => {
            const result = await api("POST", path + (row ? "/return" : ""), payload);
            status.textContent = result.negative ? "Negative stock" : row ? "Part returned" : "Part added";
            await refresh();
          }, trigger);
        } catch (failure) { error.textContent = failure.message; }
        finally { trigger.disabled = false; }
      }

      async function refresh() {
        data = await api("GET", path);
        if (data.locked) status.textContent = "This work order is closed. Parts are read-only.";
        controls.replaceChildren();
        const columns = ["Part", "Name", "Storeroom", "Net used"];
        if (data.can_issue) {
          const add = button("Add part", () => editPart(null, add));
          controls.append(add);
          columns.push("Actions");
        }
        table(host, columns, data.items.map(row => {
          const cells = [row.part_number, row.name, row.storeroom_code, display(row, "net") + " " + row.unit];
          if (data.can_issue) {
            const giveBack = button("Return", () => editPart(row, giveBack));
            cells.push(row.net > 0 ? giveBack : "");
          }
          return cells;
        }), "No parts used.");
        table(history, ["Time (UTC)", "Kind", "Part", "Storeroom", "Quantity", "Actor", "Note"],
          data.history.map(row => [row.created_at, row.kind, row.part_number, row.storeroom_code,
            display(row, "quantity") + " " + row.unit, row.actor, row.note]), "No issues or returns.");
      }

      try { await refresh(); }
      catch (failure) { error.textContent = failure.message; }
    },
  });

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

  register("parts", tabs, `<section data-spares="parts" style="min-width:0">
    <h2>Spare parts</h2><div data-catalog>
    <div data-add></div><div data-editor></div>
    <div data-filters>${window.LogentraAdmin.filters("")}</div>
    <datalist id="spares-categories"></datalist><p role="alert"></p>
    <div class="table-wrap" tabindex="0" aria-label="Parts catalog" data-parts></div>
    <div data-pager></div></div>
  </section>`);
  register("setup", mountSetup, `<section data-spares="setup" style="min-width:0">
    <h2>Spare parts setup</h2><div data-editor></div><p role="alert"></p>
    <section data-section="storerooms"><h3>Storerooms</h3><div data-add></div>
      <div class="table-wrap" tabindex="0" aria-label="Storerooms"></div></section>
    <section data-section="units"><h3>Units</h3><div data-add></div>
      <div class="table-wrap" tabindex="0" aria-label="Units"></div></section>
  </section>`);
})();
