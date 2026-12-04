(function () {
  "use strict";

  const prefix = "/pm_schedules";
  const request = (method, path, body) => window.LogbookAPI.shiftRequest(method, prefix + path, body);
  const escape = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
  const canWrite = () => window.LogbookV4.can("pm.write");
  const dateKey = (year, month, day = 1) =>
    new Date(Date.UTC(year, month, day)).toISOString().slice(0, 10);

  function button(label, action, id = "", extra = "") {
    return `<button type="button" class="btn btn-sm" data-pm-action="${action}" data-id="${escape(id)}" ${extra}>${escape(label)}</button>`;
  }

  function badges(row) {
    if (row.overdue) return '<span class="pill alert">Overdue</span>';
    if (row.status === "done") return '<span class="pill done">Done</span>';
    if (row.status === "skipped") return '<span class="pill hold">Skipped</span>';
    return row.due ? '<span class="pill open">Due</span>' : '<span class="pill review">Upcoming</span>';
  }

  function progress(plan) {
    if (plan.trigger === "calendar") return plan.next_due_local.slice(0, 10);
    const number = new Intl.NumberFormat(undefined, {maximumSignificantDigits: 15});
    const current = plan.meter_current == null ? "—" : number.format(plan.meter_current);
    return `${current} / ${number.format(plan.meter_next_due)}${plan.meter_unit ? " " + plan.meter_unit : ""}`;
  }

  function planList(plans) {
    if (!plans.length) return "<p>No preventive-maintenance plans yet.</p>";
    return `<div class="table-wrap"><table><thead><tr>
      <th>Plan</th><th>Equipment</th><th>Interval</th><th>Next due date or meter progress</th><th>Status</th>
    </tr></thead><tbody>${plans.map(plan => `<tr>
      <td>${button(plan.title, "view", plan.id)}</td><td>${escape(plan.equipment_tag || "Equipment removed")}</td>
      <td>${plan.trigger === "meter" ? `Every ${escape(plan.meter_interval)} ${escape(plan.meter_unit || "units")}`
        : `Every ${plan.interval_count} ${plan.interval_unit}${plan.interval_count === 1 ? "" : "s"} · ${plan.recurrence}`}</td>
      <td>${escape(progress(plan))}</td>
      <td>${plan.active ? "Active" : "Inactive"} ${plan.active || plan.overdue ? badges(plan) : ""}</td>
    </tr>`).join("")}</tbody></table></div>`;
  }

  function calendar(year, month, occurrences) {
    const items = new Map();
    for (const row of occurrences) {
      const day = Number(row.due_date.slice(-2));
      if (!items.has(day)) items.set(day, []);
      items.get(day).push(row);
    }
    const offset = new Date(Date.UTC(year, month, 1)).getUTCDay();
    const days = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
    const weeks = [];
    for (let start = 1 - offset; start <= days; start += 7) {
      const cells = [];
      for (let day = start; day < start + 7; day++) {
        const entries = (items.get(day) || []).map(row => `<li>
          ${button(`${row.equipment_tag || ""} ${row.plan_title}`.trim(), "view", row.plan_id)}
          <span class="print-only">${escape(`${row.equipment_tag || ""} ${row.plan_title}`.trim())}</span>
          ${row.due_meter == null ? "" : `<span>Meter ${escape(row.due_meter)}</span>`}
          ${badges(row)}
          ${row.work_order_id && window.LogbookV4.can("workorders.read")
            ? `<button type="button" class="btn btn-sm" data-act="wo-open" data-id="${escape(row.work_order_id)}">Work order</button>` : ""}
        </li>`).join("");
        cells.push(day < 1 || day > days ? "<td></td>" :
          `<td style="vertical-align:top;min-width:6rem"><strong>${day}</strong>${entries ? `<ul>${entries}</ul>` : ""}</td>`);
      }
      weeks.push("<tr>" + cells.join("") + "</tr>");
    }
    return `<div class="table-wrap"><table aria-label="PM calendar"><thead><tr>
      ${["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map(day => `<th scope="col">${day}</th>`).join("")}
      </tr></thead><tbody>${weeks.join("")}</tbody></table></div>
      ${occurrences.length ? "" : "<p>No occurrences this month.</p>"}`;
  }

  function select(field, choices, value, placeholder = "", disabled = false) {
    const options = choices.map(({id, label}) =>
      `<option value="${escape(id)}" ${value === id ? "selected" : ""}>${escape(label)}</option>`);
    return `<select id="pm-${field}" name="${field}" ${disabled ? "disabled" : ""}>
      ${placeholder ? `<option value="">${escape(placeholder)}</option>` : ""}${options.join("")}</select>`;
  }

  const choices = values => values.map(value => ({id: value, label: value}));

  function form(plan, options) {
    const due = plan.next_due_local?.slice(0, 10) || "";
    return `<form class="card" data-pm-form>
      <h3>${plan.id ? "Edit plan" : "New plan"}</h3>
      <div class="grid-2">
        <div><label for="pm-equipment_id">Equipment</label>
          ${select("equipment_id", options.equipment, plan.equipment_id, "Choose equipment", !!plan.id)}</div>
        <div><label for="pm-trigger">Trigger</label>
          ${select("trigger", [{id: "calendar", label: "Calendar"}, {id: "meter", label: "Meter"}], plan.trigger || "calendar", "", !!plan.id)}</div>
        <label>Title <input name="title" required maxlength="200" value="${escape(plan.title)}"></label>
        <label>Template ${select("template_id", options.templates, plan.template_id, "None")}</label>
        <label>Priority ${select("priority", choices(["low", "medium", "high", "urgent"]), plan.priority || "medium")}</label>
        <label>Assignee ${select("assignee_id", options.assignees, plan.assignee_id, "Unassigned")}</label>
        <label>Instructions <textarea name="instructions" maxlength="10000">${escape(plan.instructions)}</textarea></label>
      </div>
      <fieldset class="grid-2" data-pm-fields="calendar">
        <label>Interval count <input name="interval_count" type="number" min="1" max="3650" required value="${plan.interval_count || 1}"></label>
        <label>Interval unit ${select("interval_unit", choices(["day", "week", "month"]), plan.interval_unit || "month")}</label>
        <label>Recurrence ${select("recurrence", [{id: "fixed", label: "Fixed"}, {id: "floating", label: "Floating"}], plan.recurrence || "fixed")}</label>
        <label>Lead days <input name="lead_days" type="number" min="0" max="3650" required value="${plan.lead_days || 0}"></label>
        <label>Next due date <input name="next_due_at" type="date" required value="${escape(due)}"></label>
      </fieldset>
      <fieldset class="grid-2" data-pm-fields="meter">
        <div><label for="pm-meter_parameter">Meter parameter</label><select id="pm-meter_parameter" name="meter_parameter" required></select></div>
        <label>Meter interval <input name="meter_interval" type="number" min="${Number.MIN_VALUE}" step="any" required value="${escape(plan.meter_interval)}"></label>
        <label>Next due reading <input name="meter_next_due" type="number" step="any" required value="${escape(plan.meter_next_due)}"></label>
        <label>Meter lead <input name="meter_lead" type="number" min="0" step="any" required value="${escape(plan.meter_lead ?? 0)}"></label>
        <label>Rollover value <input name="meter_rollover" type="number" min="${Number.MIN_VALUE}" step="any" value="${escape(plan.meter_rollover)}"></label>
      </fieldset>
      <label><input name="active" type="checkbox" ${plan.active !== false ? "checked" : ""}> Active</label>
      <button type="submit" class="btn btn-primary">Save plan</button>
      ${button("Cancel", "cancel", plan.id)}
    </form>`;
  }

  function bindForm(formElement, plan, options) {
    const fields = formElement.elements;
    function showFields() {
      for (const group of formElement.querySelectorAll("[data-pm-fields]")) {
        group.disabled = group.dataset.pmFields !== fields.trigger.value;
        group.hidden = group.disabled;
        group.style.display = group.hidden ? "none" : "";
      }
    }
    function showParameters() {
      const select = fields.meter_parameter;
      select.replaceChildren(new Option("Choose parameter", ""));
      for (const point of options.parameters) {
        if (point.equipment_id === fields.equipment_id.value) {
          select.add(new Option(point.unit ? `${point.label} (${point.unit})` : point.label, point.key));
        }
      }
      select.value = plan.meter_parameter || "";
    }
    fields.trigger.addEventListener("change", showFields);
    fields.equipment_id.addEventListener("change", showParameters);
    showFields();
    showParameters();
  }

  function bodyFromForm(formElement, plan) {
    const data = Object.fromEntries(new FormData(formElement));
    if (!plan.id && !data.equipment_id) throw new Error("Choose equipment.");
    if ((plan.trigger || data.trigger) === "meter") {
      for (const name of ["meter_interval", "meter_next_due", "meter_lead"]) data[name] = Number(data[name]);
      data.meter_rollover = data.meter_rollover ? Number(data.meter_rollover) : null;
    } else {
      if (plan.id && data.next_due_at === plan.next_due_local.slice(0, 10)) delete data.next_due_at;
      data.interval_count = Number(data.interval_count);
      data.lead_days = Number(data.lead_days);
    }
    data.active = formElement.elements.active.checked;
    data.template_id ||= null;
    data.assignee_id ||= null;
    return data;
  }

  function mount(root) {
    const today = new Date();
    let year = today.getFullYear(), month = today.getMonth();
    let selected = null, editing = null, options = null, sequence = 0;
    const detail = root.querySelector("[data-pm-detail]");
    const report = root.querySelector("[data-pm-report]");
    const plans = root.querySelector("[data-pm-plans]");
    const grid = root.querySelector("[data-pm-calendar]");

    function showDetail() {
      if (editing) {
        detail.innerHTML = form(editing, options);
        bindForm(detail.querySelector("[data-pm-form]"), editing, options);
        return;
      }
      if (!selected) {
        detail.replaceChildren();
        return;
      }
      detail.innerHTML = `<div class="card">
        <h3>${escape(selected.title)}</h3><p>${escape(selected.instructions || "No instructions.")}</p>
        <p>${escape(selected.equipment_tag || "Equipment removed")} · ${escape(progress(selected))}</p>
        ${canWrite() ? button("Edit plan", "edit", selected.id) +
          (selected.active ? button("Deactivate", "deactivate", selected.id) : "") + button("Delete plan", "delete", selected.id) : ""}
        ${button("Close details", "cancel")}
      </div>`;
    }

    async function refresh() {
      const sequenceId = ++sequence;
      const from = dateKey(year, month), to = dateKey(year, month + 1);
      root.querySelector("[data-pm-month]").textContent =
        new Intl.DateTimeFormat(undefined, {month: "long", year: "numeric"}).format(new Date(year, month, 1));
      const [list, dates] = await Promise.all([
        request("GET", "/plans"), request("GET", `/calendar?from=${from}&to=${to}`),
      ]);
      if (sequenceId !== sequence || !root.isConnected) return;
      plans.innerHTML = planList(list.plans);
      grid.innerHTML = calendar(year, month, dates.occurrences);
    }

    async function action(name, id) {
      const path = "/plans/" + encodeURIComponent(id);
      if (name === "print") {
        window.print();
        return;
      }
      if (name === "previous" || name === "next") {
        const target = new Date(year, month + (name === "next" ? 1 : -1), 1);
        year = target.getFullYear();
        month = target.getMonth();
        await refresh();
        return;
      }
      if (name === "view") {
        selected = await request("GET", path);
        editing = null;
      } else if (name === "cancel") {
        if (!editing) selected = null;
        editing = null;
      } else if (canWrite()) {
        if (name === "edit" || name === "new") {
          options ||= await request("GET", "/options");
          editing = name === "edit" ? selected : {};
        } else if (name === "deactivate") {
          selected = await request("PATCH", path, {active: false});
          await refresh();
        } else if (name === "delete" && window.confirm("Delete this PM plan?")) {
          await request("DELETE", path);
          selected = null;
          await refresh();
        }
      }
      showDetail();
    }

    const handleError = error => { report.textContent = error.message; };
    root.addEventListener("click", event => {
      const item = event.target.closest("[data-pm-action]");
      if (item) {
        report.textContent = "";
        action(item.dataset.pmAction, item.dataset.id).catch(handleError);
      }
    });
    root.addEventListener("submit", async event => {
      if (!event.target.matches("[data-pm-form]") || !canWrite()) return;
      event.preventDefault();
      report.textContent = "";
      const submit = event.target.querySelector("button[type=submit]");
      submit.disabled = true;
      try {
        selected = await request(editing.id ? "PATCH" : "POST",
          editing.id ? "/plans/" + encodeURIComponent(editing.id) : "/plans", bodyFromForm(event.target, editing));
        editing = null;
        showDetail();
        await refresh();
      } catch (error) {
        handleError(error);
        submit.disabled = false;
      }
    });
    refresh().catch(handleError);
  }

  window.LogentraModules.register("pm_schedules.main", () => {
    queueMicrotask(() => {
      const root = document.querySelector("[data-pm-page]");
      if (root && !root.dataset.bound) {
        root.dataset.bound = "true";
        mount(root);
      }
    });
    return `<section data-pm-page>
      <div class="row spread"><h2>PM schedules</h2>${canWrite() ? button("New plan", "new") : ""}</div>
      <p role="status" data-pm-report></p>
      <div class="no-print" data-pm-detail></div><div class="no-print" data-pm-plans><p>Loading plans…</p></div>
      <div class="card">
        <div class="row spread">${button("Previous month", "previous")}<h3 data-pm-month>Calendar</h3>${button("Next month", "next")}${button("Print", "print")}</div>
        <div data-pm-calendar></div>
      </div>
    </section>`;
  });
})();
