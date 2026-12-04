/* Shared controls and screens for account administration. */
(function (global) {
  "use strict";

  const api = global.LogbookAPI;
  const esc = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
  const entries = form => Object.fromEntries(new FormData(form));
  const label = (title, control) => `<label class="fld"><span>${esc(title)}</span>${control}</label>`;
  const input = (name, title, type = "text", value = "", attributes = "") =>
    label(title, `<input name="${name}" type="${type}" value="${esc(value)}" ${attributes}>`);
  function select(name, title, rows, value, placeholder) {
    return label(title, `<select name="${name}" aria-label="${esc(title)}">${options(rows, value, placeholder)}</select>`);
  }
  function options(rows, value, placeholder) {
    return (placeholder ? `<option value="">${esc(placeholder)}</option>` : "") +
      rows.map(row => `<option value="${esc(row.id)}" ${row.id === value ? "selected" : ""}>${esc(row.name)}</option>`).join("");
  }
  function table(headers, rows, empty) {
    if (!rows.length) return `<p class="empty">${esc(empty)}</p>`;
    return `<div class="table-wrap"><table class="sheet"><thead><tr>${headers.map(h => `<th scope="col">${esc(h)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map(row => `<tr>${row.map(cell => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  }
  function pager(act, data) {
    const page = data.page || 1, pages = data.pages || 1;
    if (pages <= 1) return "";
    return '<button class="btn btn-sm" data-act="' + act + '" data-page="' + (page - 1) + '" ' + (page <= 1 ? "disabled" : "") + ">Previous</button> " +
      "<span class='tiny'>Page " + page + " of " + pages + "</span> " +
      '<button class="btn btn-sm" data-act="' + act + '" data-page="' + (page + 1) + '" ' + (page >= pages ? "disabled" : "") + ">Next</button>";
  }

  function form(fields, submit) {
    return `<form class="admin-form"><div class="form-grid">${fields}</div>
      <button class="btn btn-primary" type="submit">${esc(submit)}</button><p class="form-error" role="alert" hidden></p></form>`;
  }
  function filters(fields) {
    return form(fields, "Apply filters");
  }
  function locationFields(sites, values = {}, filtering = false) {
    const areas = sites.find(site => site.id === values.site_id)?.areas || [];
    return select("site_id", "Site", sites, values.site_id, "All sites") +
      select("area_id", "Area", areas, values.area_id, filtering ? "Any area" : "All areas");
  }
  function bindLocation(formElement, sites, placeholder) {
    const site = formElement.elements.site_id;
    const area = formElement.elements.area_id;
    function update(value) {
      const areas = sites.find(row => row.id === site.value)?.areas || [];
      area.innerHTML = options(areas, value, placeholder);
      area.disabled = !areas.length;
    }
    update(area.value);
    site.addEventListener("change", () => update(""));
  }
  function report(node, message) {
    node.textContent = message;
    node.hidden = !message;
  }
  function bindForm(element, submit) {
    element.addEventListener("submit", async event => {
      event.preventDefault();
      const button = element.querySelector('button[type="submit"]');
      const error = element.querySelector(".form-error");
      button.disabled = true;
      report(error, "");
      try {
        await submit(entries(element));
      } catch (failure) {
        report(error, failure.message);
      } finally {
        button.disabled = false;
      }
    });
  }
  function dialog(title, body) {
    const element = document.createElement("dialog");
    element.className = "admin-dialog";
    element.setAttribute("aria-label", title);
    element.innerHTML = `<h3>${esc(title)}</h3>${body}<form method="dialog"><button class="btn">Close</button></form>`;
    document.body.append(element);
    element.addEventListener("close", () => element.remove(), { once: true });
    element.showModal();
    return element;
  }
  function secretDialog(title, secret) {
    const element = dialog(title, `<p>Copy this secret before closing. It is shown only once.</p>
      ${input("secret", "Secret", "text", "", "readonly")}
      <button class="btn" data-copy>Copy</button> <span role="status"></span>`);
    const value = element.querySelector('input[name="secret"]');
    value.value = secret;
    value.select();
    element.querySelector("[data-copy]").onclick = async () => {
      const status = element.querySelector('[role="status"]');
      try {
        await navigator.clipboard.writeText(value.value);
        status.textContent = "Copied.";
      } catch (error) {
        value.select();
        status.textContent = "Secret selected. Use your browser’s copy shortcut.";
      }
    };
    return new Promise(resolve => element.addEventListener("close", resolve, { once: true }));
  }
  function confirmAction(message) {
    return global.confirm(message);
  }
  function mount(id, markup, bind) {
    queueMicrotask(() => {
      const element = document.getElementById(id);
      if (element && !element.dataset.bound) {
        element.dataset.bound = "true";
        bind(element);
      }
    });
    return `<section id="${id}">${markup}</section>`;
  }
  function bindPages(host, action, load) {
    host.querySelectorAll(`[data-act="${action}"]`).forEach(button => {
      button.onclick = () => load(Number(button.dataset.page));
    });
  }
  function button(action, id, title) {
    return `<button class="btn btn-sm" type="button" data-${action}="${esc(id)}">${esc(title)}</button>`;
  }
  async function showKeys(host, userId) {
    const rows = await api.listApiKeys(userId);
    host.innerHTML = table(["Name", "Prefix", "Role", "Expires", "Last used", "Status", ""], rows.map(key => [
      ...[key.name, key.prefix, key.role, key.expires_at, key.last_used_at].map(value => esc(value || "—")),
      key.revoked ? "Revoked" : key.expires_at && Date.parse(key.expires_at) <= Date.now() ? "Expired" : "Active",
      key.revoked ? "" : button("revoke", key.id, "Revoke key"),
    ]), "No API keys.");
    host.querySelectorAll("[data-revoke]").forEach(control => {
      control.onclick = async () => {
        if (!confirmAction("Revoke this API key? Calls using it will stop working.")) return;
        control.disabled = true;
        try {
          await api.revokeApiKey(userId, control.dataset.revoke);
          await showKeys(host, userId);
        } catch (error) {
          global.Logbook._toast(error.message);
          control.disabled = false;
        }
      };
    });
  }

  function signInAgain(message) {
    api.setToken("");
    global.Logbook._ui.view = "dashboard";
    global.LogbookV4.showLogin(message);
  }
  function passwordForm(required) {
    return form(
      input("current_password", required ? "Temporary password" : "Current password", "password", "",
        'required maxlength="1024" autocomplete="current-password"') +
      input("new_password", "New password", "password", "", 'required minlength="8" maxlength="1024" autocomplete="new-password"') +
      input("confirm_password", "Confirm new password", "password", "", 'required minlength="8" maxlength="1024" autocomplete="new-password"'),
      "Change password");
  }
  function bindPassword(host) {
    bindForm(host.querySelector("form"), async ({ current_password, new_password, confirm_password }) => {
      if (new_password !== confirm_password) throw new Error("The new passwords do not match.");
      await api.changePassword({ current_password, new_password });
      host.querySelector("form").reset();
      signInAgain("Password changed. Sign in again.");
    });
  }
  function requirePasswordChange() {
    global.LogbookV4.showLogin();
    document.getElementById("login-form").hidden = true;
    const host = document.getElementById("required-password");
    host.hidden = false;
    host.innerHTML = `<h2>Change your temporary password</h2>${passwordForm(true)}
      <button type="button" class="btn" data-sign-out>Sign out</button>`;
    bindPassword(host);
    host.querySelector("[data-sign-out]").onclick = async () => {
      await api.logout();
      signInAgain("Signed out.");
    };
    host.querySelector("input").focus();
  }
  function profile() {
    return mount("admin-profile", `<section class="card"><h3>Change password</h3>${passwordForm(false)}</section>
      <section class="card"><h3>API keys</h3><div data-key-list></div></section>`, host => {
      bindPassword(host);
      const list = host.querySelector("[data-key-list]");
      showKeys(list, global.Logbook.getState().me.id).catch(error => { list.textContent = error.message; });
    });
  }

  function editUser(user, roles, sites, refresh) {
    const adding = !user;
    const values = user || { role_id: roles.find(role => role.name === "technician")?.id, is_active: true };
    const panel = dialog(adding ? "Add user" : "Edit user", form(
      (adding ? input("username", "Username", "text", "", "required") : `<p>${esc(user.username)}</p>`) +
      input("display_name", "Display name", "text", values.display_name) +
      input("email", "Email", "email", values.email) +
      (adding ? input("password", "Password", "password", "", 'required minlength="8" maxlength="1024" autocomplete="new-password"') : "") +
      select("role_id", "Role", roles, values.role_id) + locationFields(sites, values) +
      label("Active", `<input name="is_active" type="checkbox" ${values.is_active ? "checked" : ""}>`),
      adding ? "Create user" : "Save user"));
    const editor = panel.querySelector("form");
    bindLocation(editor, sites, "All areas");
    bindForm(editor, async data => {
      data.is_active = Boolean(data.is_active);
      data.site_id ||= null;
      data.area_id ||= null;
      if (!adding && user.is_active && !data.is_active && !confirmAction(`Deactivate ${user.username}?`)) return;
      const updated = adding ? await api.createUser(data) : await api.patchUser(user.id, data);
      panel.close();
      if (updated.id === global.Logbook.getState().me?.id) {
        if (!updated.is_active) {
          signInAgain("Account deactivated.");
          return;
        }
        const me = await api.me();
        if (!me.permissions.includes("users.manage")) global.Logbook._ui.view = "dashboard";
        await global.Logbook.resumeAfterLogin(me);
        global.Logbook.render();
      } else {
        await refresh();
      }
    });
  }

  function resetUser(user, refresh) {
    const panel = dialog(`Reset password for ${user.username}`, form(
      input("password", "Temporary password (leave blank to generate)", "password", "",
        'minlength="8" maxlength="1024" autocomplete="new-password"'), "Reset password"));
    bindForm(panel.querySelector("form"), async ({ password }) => {
      const result = await api.resetPassword(user.id, password ? { password } : {});
      panel.close();
      await secretDialog("Temporary password", result.temporary_password);
      if (user.id === global.Logbook.getState().me?.id) signInAgain("Password reset. Sign in again.");
      else await refresh();
    });
  }

  function manageKeys(user, roles) {
    const role = roles.find(row => row.id === user.role_id);
    const eligible = roles.filter(row => row.permissions.every(permission => role?.permissions.includes(permission)));
    const panel = dialog(`API keys for ${user.username}`, `<div data-key-list>Loading…</div>
      ${form(input("name", "Key name", "text", "", "required") +
        select("role_id", "Key role", eligible, "", "User’s role"), "Create key")}`);
    const host = panel.querySelector("[data-key-list]");
    showKeys(host, user.id).catch(error => { host.textContent = error.message; });
    const editor = panel.querySelector("form");
    bindForm(editor, async ({ name, role_id }) => {
      const result = await api.createApiKey(user.id, role_id ? { name, role_id } : { name });
      editor.reset();
      await secretDialog("New API key", result.key);
      await showKeys(host, user.id);
    });
  }

  function editRole(role, permissions, refresh) {
    const selected = role?.permissions || [];
    const readOnly = role?.built_in;
    const fields = input("name", "Role name", "text", role?.name, readOnly ? "readonly" : "required") +
      input("description", "Description", "text", role?.description, readOnly ? "readonly" : "") +
      `<fieldset class="admin-permissions"><legend>Permissions</legend>${permissions.map(permission =>
        `<label><input type="checkbox" name="permissions" value="${esc(permission)}"
          ${selected.includes(permission) ? "checked" : ""} ${readOnly ? "disabled" : ""}> ${esc(permission)}</label>`).join("")}</fieldset>`;
    const panel = dialog(readOnly ? "View built-in role" : role ? "Edit role" : "Add role",
      readOnly ? fields : form(fields, "Save role"));
    if (readOnly) return;
    const editor = panel.querySelector("form");
    bindForm(editor, async ({ name, description }) => {
      const data = { name, description, permissions: new FormData(editor).getAll("permissions") };
      if (role) await api.patchRole(role.id, data);
      else await api.createRole(data);
      panel.close();
      if (role?.id === global.Logbook.getState().me?.role_id) {
        const me = await api.me();
        if (!me.permissions.includes("users.manage")) global.Logbook._ui.view = "dashboard";
        await global.Logbook.resumeAfterLogin(me);
        global.Logbook.render();
      } else {
        await refresh();
      }
    });
    if (role) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "btn btn-danger";
      remove.textContent = "Delete role";
      editor.after(remove);
      remove.onclick = async () => {
        if (!confirmAction(`Delete the ${role.name} role?`)) return;
        remove.disabled = true;
        try {
          await api.deleteRole(role.id);
          panel.close();
          await refresh();
        } catch (error) {
          report(editor.querySelector(".form-error"), error.message);
          remove.disabled = false;
        }
      };
    }
  }

  async function bindUsers(root) {
    const userCard = root.querySelector("[data-users]");
    const roleCard = root.querySelector("[data-roles]");
    const errorBox = root.querySelector(".admin-error");
    try {
      const [sites, catalog] = await Promise.all([api.listSites(), api.listPermissions()]);
      let roles = await api.listRoles();
      userCard.innerHTML = `<button class="btn" type="button" data-add-user>Add user</button>
        ${filters(input("q", "Search users") + select("role_id", "Role", roles, "", "Any role") +
          locationFields(sites, {}, true) +
          select("active", "Status", [{ id: "true", name: "Active" }, { id: "false", name: "Inactive" }], "", "Any status"))}
        <div data-user-list></div>`;
      const editor = userCard.querySelector("form");
      const host = userCard.querySelector("[data-user-list]");
      bindLocation(editor, sites, "Any area");
      let page = 1;
      let request = 0;
      async function load(next = page) {
        const current = ++request;
        report(errorBox, "");
        try {
          const data = await api.listUsers({ ...entries(editor), page: next, page_size: 20 });
          if (current !== request) return;
          if (!data.items.length && next > 1) return load(next - 1);
          page = data.page;
          host.innerHTML = table(["Username", "Display name", "Email", "Role", "Site", "Area", "Status", "Actions"],
            data.items.map(user => {
              const site = sites.find(row => row.id === user.site_id);
              return [
                ...[user.username, user.display_name, user.email, user.role, site?.name || "All sites",
                  site?.areas.find(area => area.id === user.area_id)?.name || "All areas",
                  user.is_active ? "Active" : "Inactive"].map(esc),
                button("edit-user", user.id, "Edit user") + button("reset-user", user.id, "Reset password") +
                  button("user-keys", user.id, "API keys") + button("user-sessions", user.id, "Phone sessions"),
              ];
            }), "No users match these filters.") + `<div class="pager">${pager("admin-users-page", data)}</div>`;
          const actions = {
            editUser: user => editUser(user, roles, sites, load),
            resetUser: user => resetUser(user, load),
            userKeys: user => manageKeys(user, roles),
            userSessions: user => global.LogentraQR.openUserSessions(user.id),
          };
          host.querySelectorAll("button").forEach(control => {
            for (const [action, run] of Object.entries(actions)) {
              if (control.dataset[action]) {
                control.onclick = () => run(data.items.find(user => user.id === control.dataset[action]));
              }
            }
          });
          bindPages(host, "admin-users-page", load);
        } catch (error) {
          if (current === request) report(errorBox, error.message);
        }
      }
      function showRoles() {
        roleCard.innerHTML = `<h3>Roles</h3><button class="btn" data-add-role>Add role</button>` +
          table(["Role", "Description", "Type", ""], roles.map(role => [
            esc(role.name), esc(role.description), role.built_in ? "Built-in" : "Custom",
            button("edit-role", role.id, role.built_in ? "View role" : "Edit role"),
          ]), "No roles.");
        roleCard.querySelector("[data-add-role]").onclick = () => editRole(null, catalog.permissions, refreshRoles);
        roleCard.querySelectorAll("[data-edit-role]").forEach(control => {
          control.onclick = () => editRole(roles.find(role => role.id === control.dataset.editRole), catalog.permissions, refreshRoles);
        });
      }
      async function refreshRoles() {
        try {
          roles = await api.listRoles();
          const filter = editor.elements.role_id;
          filter.innerHTML = options(roles, filter.value, "Any role");
          showRoles();
          await load(1);
        } catch (error) {
          report(errorBox, error.message);
        }
      }
      userCard.querySelector("[data-add-user]").onclick = () => editUser(null, roles, sites, load);
      bindForm(editor, () => load(1));
      showRoles();
      await load();
    } catch (error) {
      report(errorBox, error.message);
    }
  }

  function viewUsers() {
    return mount("admin-users", `<h2>Users and roles</h2><p role="alert" class="form-error admin-error" hidden></p>
      <section class="card" data-users>Loading users…</section><section class="card" data-roles></section>`, bindUsers);
  }

  function viewAudit() {
    return mount("admin-audit", `<h2>Audit log</h2><section class="card">
      ${filters(input("actor", "Actor") + input("action", "Action") + input("entity_type", "Entity type") +
        input("entity_id", "Entity ID") + input("since", "From date (UTC)", "date") + input("until", "To date (UTC)", "date"))}
      <div data-audit-results></div></section>`, root => {
      const editor = root.querySelector("form");
      const host = root.querySelector("[data-audit-results]");
      const errorBox = editor.querySelector(".form-error");
      let request = 0;
      async function load(page) {
        const current = ++request;
        report(errorBox, "");
        try {
          const data = await api.listAudit({ ...entries(editor), page, page_size: 20 });
          if (current !== request) return;
          host.innerHTML = table(["Time (UTC)", "Actor", "Action", "Entity type", "Entity ID", "Details"],
            data.items.map(row => [row.ts, row.actor, row.action, row.entity_type, row.entity_id,
              row.detail && Object.keys(row.detail).length ? JSON.stringify(row.detail) : ""].map(esc)),
            "No audit entries match these filters.") + `<div class="pager">${pager("admin-audit-page", data)}</div>`;
          bindPages(host, "admin-audit-page", load);
        } catch (error) {
          if (current === request) report(errorBox, error.message);
        }
      }
      bindForm(editor, () => load(1));
      load(1);
    });
  }

  function bindAreas(host, site, refresh) {
    host.innerHTML = `<h3>Areas</h3><button type="button" class="btn" data-add-area>Add area</button>
      <p class="form-error" role="alert" hidden></p>` +
      table(["Area", "Code", "Actions"], site.areas.map(area => [
        esc(area.name), esc(area.code), button("edit-area", area.id, "Edit area") + " " +
          button("delete-area", area.id, "Delete area"),
      ]), "No areas for this site.");
    function edit(area) {
      const panel = dialog(area ? "Edit area" : "Add area", form(
        input("name", "Area name", "text", area?.name, "required") +
        input("code", "Area code", "text", area?.code), area ? "Save area" : "Create area"));
      bindForm(panel.querySelector("form"), async data => {
        if (area) await api.patchArea(site.id, area.id, data);
        else await api.createArea(site.id, data);
        panel.close();
        await refresh();
      });
    }
    host.querySelector("[data-add-area]").onclick = () => edit();
    const areas = new Map(site.areas.map(area => [area.id, area]));
    host.querySelectorAll("[data-edit-area]").forEach(control => {
      control.onclick = () => edit(areas.get(control.dataset.editArea));
    });
    host.querySelectorAll("[data-delete-area]").forEach(remove => {
      const area = areas.get(remove.dataset.deleteArea);
      remove.onclick = async () => {
        if (!confirmAction(`Delete the area ${area.name}?`)) return;
        remove.disabled = true;
        try {
          await api.deleteArea(site.id, area.id);
          await refresh();
        } catch (error) {
          report(host.querySelector(".form-error"), error.message);
          remove.disabled = false;
        }
      };
    });
  }

  async function editEquipmentLocation(equipment, save) {
    const sites = await api.listSites();
    const panel = dialog("Edit equipment location", form(locationFields(sites, equipment), "Save location"));
    const editor = panel.querySelector("form");
    bindLocation(editor, sites, "All areas");
    bindForm(editor, async ({site_id, area_id}) => {
      await save({ site_id: site_id || null, area_id: area_id || null });
      panel.close();
    });
  }

  function editWebhook(hook, catalogue, refresh) {
    const selected = hook?.events ?? ["out_of_range"];
    const fields = input("url", "Destination URL", "url", hook?.url, "required") +
      `<fieldset class="admin-permissions"><legend>Events</legend>${catalogue.map(event =>
        label(event === "*" ? "All events (*)" : event,
          `<input type="checkbox" name="events" value="${esc(event)}" ${selected.includes(event) ? "checked" : ""}>`)
      ).join("")}</fieldset>` +
      label("Enabled", `<input type="checkbox" name="enabled" ${!hook || hook.enabled ? "checked" : ""}>`) +
      input("secret", hook?.has_secret ? "New signing secret (optional)" : "Signing secret (optional)", "password", "",
        'autocomplete="new-password"') +
      label("Generate a signing secret", '<input type="checkbox" name="generate_secret">') +
      (hook?.has_secret ? "<p>A signing secret is set. Leave both secret controls empty to keep it.</p>" : "");
    const panel = dialog(hook ? "Edit webhook" : "Add webhook", form(fields, hook ? "Save webhook" : "Create webhook"));
    const editor = panel.querySelector("form");
    bindForm(editor, async ({url, enabled, secret, generate_secret}) => {
      const data = { enabled: Boolean(enabled), events: new FormData(editor).getAll("events") };
      if (!hook || url !== hook.url) data.url = url;
      if (secret) data.secret = secret;
      if (generate_secret) data.generate_secret = true;
      const saved = await (hook ? api.patchWebhook(hook.id, data) : api.createWebhook(data));
      panel.close();
      if (saved.secret) await secretDialog("Webhook signing secret", saved.secret);
      await refresh();
    });
  }

  function replayDelivery(delivery, refresh) {
    const panel = dialog("Replay delivery", form(input("reason", "Reason", "text", "", 'required maxlength="500"'),
      "Queue replay"));
    bindForm(panel.querySelector("form"), async ({reason}) => {
      if (!reason.trim()) throw new Error("Enter a reason for replay.");
      await api.replayDelivery(delivery.id, reason.trim());
      panel.close();
      global.Logbook._toast("Delivery queued for replay.");
      await refresh();
    });
  }

  function viewIntegrations() {
    const me = global.Logbook.getState().me;
    if (!global.LogbookV4.can("webhooks.manage") || me?.site_id || me?.area_id) {
      return '<h2>Integrations</h2><p>Integrations requires installation-wide webhooks access.</p>';
    }
    return mount("admin-integrations", `<h2>Integrations</h2>
      <section class="card"><h3>Webhooks</h3><button type="button" class="btn" data-add-webhook disabled>Add webhook</button>
        <p data-hook-error class="form-error" role="alert" hidden></p><div data-hook-list></div></section>
      <section class="card"><h3>Deliveries and health</h3><div data-health role="status">Loading integration health…</div>
        ${filters(input("webhook_id", "Webhook ID") + select("state", "Delivery state",
          ["pending", "sending", "delivered", "dead", "historical"].map(state => ({ id: state, name: state })), "", "Any state"))}
        <div data-deliveries></div></section>`, bindIntegrations);
  }

  function bindIntegrations(root) {
    const hooks = root.querySelector("[data-hook-list]");
    const hookError = root.querySelector("[data-hook-error]");
    const add = root.querySelector("[data-add-webhook]");
    const health = root.querySelector("[data-health]");
    const editor = root.querySelector("form");
    const deliveries = root.querySelector("[data-deliveries]");
    const deliveryError = editor.querySelector(".form-error");
    let hooksPage = 1;
    let deliveryPage = 1;
    let hookRequest = 0;
    let deliveryRequest = 0;
    let healthRequest = 0;
    let deliveryFilters = {};
    async function loadHealth() {
      const request = ++healthRequest;
      try {
        const result = await api.integrationHealth();
        if (request !== healthRequest) return;
        const mqtt = !result.mqtt_enabled ? "Disabled" : result.mqtt_connected ? "Connected" : "Disconnected";
        const counts = Object.entries(result.deliveries).map(([state, count]) => `${state}: ${count}`).join(", ");
        health.innerHTML = `<p>MQTT: ${mqtt} · Delivery worker: ${result.delivery_worker ? "Running" : "Stopped"}</p>
          <p>${esc(counts || "No deliveries recorded.")}</p>`;
      } catch (error) {
        if (request === healthRequest) health.textContent = error.message;
      }
    }
    async function loadHooks(page = hooksPage) {
      const request = ++hookRequest;
      report(hookError, "");
      try {
        const result = await api.listWebhooks({page, page_size: 20});
        if (request !== hookRequest) return;
        if (page > result.pages && page > 1) return loadHooks(Math.max(1, result.pages));
        hooksPage = result.page;
        add.disabled = false;
        add.onclick = () => editWebhook(null, result.event_catalogue, refresh);
        hooks.innerHTML = table(["URL", "Events", "Status", "Created (UTC)", "Actions"], result.items.map(hook => [
          esc(hook.url), esc(hook.events.join(", ")), hook.enabled ? "Enabled" : "Disabled", esc(hook.created_at),
          button("edit-hook", hook.id, "Edit webhook") + " " + button("hook-deliveries", hook.id, "View deliveries") + " " +
          button("remove-hook", hook.id, "Delete webhook"),
        ]), "No webhooks.") + `<div class="pager">${pager("admin-hooks-page", result)}</div>`;
        for (const control of hooks.querySelectorAll("[data-edit-hook], [data-remove-hook], [data-hook-deliveries]")) {
          const hookId = control.dataset.editHook || control.dataset.removeHook || control.dataset.hookDeliveries;
          const hook = result.items.find(item => item.id === hookId);
          control.onclick = async () => {
            if (control.dataset.editHook) {
              editWebhook(hook, result.event_catalogue, refresh);
            } else if (control.dataset.hookDeliveries) {
              editor.elements.webhook_id.value = hookId;
              deliveryFilters = entries(editor);
              await loadDeliveries(1);
              editor.scrollIntoView({block: "nearest"});
            } else if (confirmAction("Delete this webhook?")) {
              control.disabled = true;
              try {
                await api.deleteWebhook(hookId);
                await refresh();
              } catch (error) {
                report(hookError, error.message);
                control.disabled = false;
              }
            }
          };
        }
        bindPages(hooks, "admin-hooks-page", loadHooks);
      } catch (error) {
        if (request === hookRequest) report(hookError, error.message);
      }
    }
    async function loadDeliveries(page = deliveryPage) {
      const request = ++deliveryRequest;
      report(deliveryError, "");
      try {
        const result = await api.listDeliveries({...deliveryFilters, page, page_size: 20});
        if (request !== deliveryRequest) return;
        if (page > result.pages && page > 1) return loadDeliveries(Math.max(1, result.pages));
        deliveryPage = result.page;
        deliveries.innerHTML = table(["Time (UTC)", "Webhook ID", "Event", "State", "Attempts", "Replays", "Result", ""],
          result.items.map(delivery => [
            ...[delivery.created_at, delivery.webhook_id || "Deleted", delivery.event, delivery.state,
              delivery.attempts, delivery.replays, [delivery.status_code, delivery.error].filter(Boolean).join(" · ")].map(esc),
            delivery.can_replay ? button("replay", delivery.id, "Replay") : "",
          ]), "No deliveries match these filters.") + `<div class="pager">${pager("admin-deliveries-page", result)}</div>`;
        deliveries.querySelectorAll("[data-replay]").forEach(control => {
          control.onclick = () => replayDelivery(result.items.find(row => row.id === control.dataset.replay), refresh);
        });
        bindPages(deliveries, "admin-deliveries-page", loadDeliveries);
      } catch (error) {
        if (request === deliveryRequest) report(deliveryError, error.message);
      }
    }
    function refresh() {
      return Promise.all([loadHooks(), loadDeliveries(), loadHealth()]);
    }
    bindForm(editor, () => {
      deliveryFilters = entries(editor);
      return loadDeliveries(1);
    });
    refresh();
  }

  global.LogentraAdmin = { table, pager, form, filters, locationFields, bindLocation, secretDialog, confirmAction,
    viewUsers, viewAudit, viewIntegrations, bindAreas, editEquipmentLocation, profile, requirePasswordChange };
})(window);
