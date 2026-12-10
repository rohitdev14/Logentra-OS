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
      <section class="card"><h3>API keys</h3><div data-key-list></div></section>
      <section class="card"><h3>My notifications</h3><div data-notification-prefs></div></section>`, host => {
      bindPassword(host);
      bindNotificationPrefs(host.querySelector("[data-notification-prefs]"));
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

  async function bindNotificationPrefs(host) {
    try {
      const types = await api.notifications("GET", "prefs");
      const choice = (item, key, title) => label(title, `<input type="checkbox" name="${key}"
        value="${esc(item.key)}" ${item[key] ? "checked" : ""}>`);
      const fields = types.map(item => `<fieldset><legend>${esc(item.title)}</legend>${
        item.mandatory ? "<p>Always immediate</p>" :
          choice(item, "disabled", "Opt out") + (item.key !== "digest.daily"
            ? choice(item, "digest", "Include in my daily digest") : "")
      }</fieldset>`).join("");
      host.innerHTML = types.length ? form(fields, "Save preferences") : "<p>No notification preferences available.</p>";
      if (!types.length) return;
      const editor = host.querySelector("form");
      bindForm(editor, async () => {
        const choices = new FormData(editor);
        await api.notifications("PUT", "prefs", {disabled: choices.getAll("disabled"), digest: choices.getAll("digest")});
        global.Logbook._toast("Notification preferences saved.");
      });
    } catch (error) {
      host.textContent = error.message;
    }
  }

  function editNotificationChannel(channel, catalogue, refresh) {
    if (channel?.built_in) return;
    const kinds = catalogue.filter(kind => kind.creatable !== false);
    const panel = dialog(channel ? "Edit channel" : "Add channel", form(
      input("name", "Channel name", "text", channel?.name, "required") +
      select("kind", "Channel kind", kinds.map(kind => ({id: kind.key, name: kind.title})), channel?.kind) +
      '<div data-channel-config></div>' +
      label("Enabled", `<input type="checkbox" name="enabled" ${!channel || channel.enabled ? "checked" : ""}>`),
      channel ? "Save channel" : "Create channel"));
    const editor = panel.querySelector("form");
    const kind = editor.elements.kind;
    kind.disabled = Boolean(channel);
    const current = () => kinds.find(item => item.key === (channel?.kind || kind.value));
    function showFields() {
      const definition = current();
      const secretLabel = definition?.secret_label || "Password";
      const fields = (definition?.fields || []).map(field => {
        const value = channel?.config[field.key] ?? field.default;
        if (field.write_only) {
          return input("config_" + field.key, field.label, "password", "",
            channel ? 'autocomplete="new-password"' : 'required autocomplete="new-password"');
        }
        return field.options ? select("config_" + field.key, field.label,
          field.options.map(option => ({id: option, name: option})), value) :
          input("config_" + field.key, field.label, field.type || "text", value);
      }).join("");
      editor.querySelector("[data-channel-config]").innerHTML =
        (definition?.description ? `<p>${esc(definition.description)}</p>` : "") + fields +
        (channel?.secret_managed ? "<p>Managed by config</p>" :
          input("secret", secretLabel === "Password" ? (channel?.has_secret ? "New password (optional)" : "Password (optional)") : secretLabel, "password", "",
            'autocomplete="new-password"'));
    }
    kind.onchange = showFields;
    showFields();
    bindForm(editor, async data => {
      const config = Object.fromEntries(current().fields.filter(field => !field.write_only || data["config_" + field.key])
        .map(field => [field.key, data["config_" + field.key]]));
      const body = {name: data.name, kind: current().key, config, enabled: Boolean(data.enabled)};
      if (data.secret) body.secret = data.secret;
      await api.notifications(channel ? "PATCH" : "POST",
        channel ? "channels/" + encodeURIComponent(channel.id) : "channels", body);
      panel.close();
      await refresh();
    });
  }

  function testNotificationChannel(channel) {
    const panel = dialog("Send test notification", form(
      channel.scope === "room" ? "<p>Posts a sample message to the chat room.</p>" :
        input("address", "Test recipient (optional)", "email"), "Send test"));
    bindForm(panel.querySelector("form"), async ({address}) => {
      await api.notifications("POST", "channels/" + encodeURIComponent(channel.id) + "/test", address ? {address} : {});
      panel.close();
      global.Logbook._toast("Test notification sent.");
    });
  }

  async function loadNotificationChannels(host) {
    const [{items, catalogue}, digest] = await Promise.all([
      api.notifications("GET", "channels"), api.notifications("GET", "digest"),
    ]);
    host.innerHTML = `<section data-digest-settings>
      <h3>Daily digest</h3>
      <p>Digests are sent only while the server is running. If it was off at the digest time, one catch-up digest is sent when it starts.</p>
      <p>Last run: <span data-digest-last-run>${digest.last_run == null ? "Never" : esc(new Date(digest.last_run * 1000).toISOString())}</span></p>
      ${form(input("time", "Digest time", "time", digest.time, "required"), "Save digest time")}
    </section>` + '<button type="button" class="btn" data-add-channel>Add channel</button>' +
      table(["Name", "Kind", "Status", "Secret", "Destination", "Actions"], items.map(channel => [
        esc(channel.name), esc(catalogue.find(type => type.key === channel.kind)?.title || channel.kind),
        channel.enabled ? "Enabled" : "Disabled",
        channel.secret_managed ? "Managed by config" : channel.has_secret ? "Set" : "Unset",
        esc(channel.describe || "—"),
        channel.built_in ? "" : button("edit-channel", channel.id, "Edit channel") + " " +
        (channel.enabled ? button("test-channel", channel.id, "Send test") + " " : "") +
        button("remove-channel", channel.id, "Delete channel"),
      ]), "No notification channels.");
    const refresh = () => loadNotificationChannels(host);
    bindForm(host.querySelector("[data-digest-settings] form"), async ({time}) => {
      await api.notifications("PUT", "digest", {time});
      global.Logbook._toast("Digest time saved.");
      await refresh();
    });
    host.querySelector("[data-add-channel]").onclick = () => editNotificationChannel(null, catalogue, refresh);
    bindNotificationActions(host, items, {
      editChannel: row => editNotificationChannel(row, catalogue, refresh),
      testChannel: testNotificationChannel,
      removeChannel: row => removeNotification("channels", row, "Delete this notification channel?", refresh),
    });
  }

  function bindNotificationActions(host, rows, actions) {
    host.querySelectorAll("button").forEach(control => {
      for (const [action, run] of Object.entries(actions)) {
        const row = rows.find(item => item.id === control.dataset[action]);
        if (row) control.onclick = () => run(row);
      }
    });
  }

  async function removeNotification(resource, row, prompt, refresh) {
    if (!confirmAction(prompt)) return;
    try {
      await api.notifications("DELETE", resource + "/" + encodeURIComponent(row.id));
      await refresh();
    } catch (error) {
      global.Logbook._toast(error.message);
    }
  }

  const dynamicTargets = [{id: "assignee", name: "Assignee or shift lead"}, {id: "submitter", name: "Submitter"},
    {id: "escalation_role", name: "Escalation role"}];
  const ruleAudiences = [{id: "role", name: "Role"}, {id: "user", name: "User"}, {id: "dynamic", name: "Dynamic target"}];

  const digestModes = [{id: "immediate", name: "Immediately"}, {id: "digest", name: "In the daily digest"}];

  function editNotificationRule(rule, choices, types, sites, refresh) {
    const panel = dialog(rule ? "Edit notification rule" : "Add notification rule", form(
      select("type_key", "Notification type", [{id: "*", name: "All types"}, ...types], rule?.type_key, "Choose a type") +
      select("channel_id", "Channel", choices.channels, rule?.channel_id, "Choose a channel") +
      select("audience", "Audience", ruleAudiences, rule?.audience) +
      `<div data-rule-target>${select("target", "Target", [], "", "Choose a target")}</div>` +
      locationFields(sites, rule || {}) +
      '<div data-rule-mode></div>' +
      input("throttle_seconds", "Throttle (seconds, blank uses type default)", "number", rule?.throttle_seconds, 'min="0" max="2592000"') +
      label("Enabled", `<input type="checkbox" name="enabled" ${!rule || rule.enabled ? "checked" : ""}>`),
      rule ? "Save rule" : "Create rule"));
    const editor = panel.querySelector("form");
    bindLocation(editor, sites, "All areas");
    const audience = editor.elements.audience;
    const targets = {role: choices.roles, user: choices.users, dynamic: dynamicTargets};
    const roomAudience = [{id: "room", name: "Chat room"}];
    const targetHost = editor.querySelector("[data-rule-target]");
    const populate = (value, selected) => {
      const room = choices.channels.find(channel => channel.id === editor.elements.channel_id.value)?.scope === "room";
      const userAudiences = editor.elements.type_key.value === "digest.daily"
        ? ruleAudiences.filter(item => item.id !== "dynamic") : ruleAudiences;
      audience.innerHTML = options(room ? roomAudience : userAudiences, room ? "room" : selected);
      targetHost.innerHTML = room
        ? '<input type="hidden" name="target" value="-"><p>Everyone in the room can read what this rule sends.</p>'
        : select("target", "Target", targets[audience.value], value, "Choose a target");
    };
    audience.onchange = () => populate("", audience.value);
    editor.elements.channel_id.onchange = () => populate("", audience.value);
    const modeHost = editor.querySelector("[data-rule-mode]");
    function showMode(mode) {
      modeHost.innerHTML = editor.elements.type_key.value === "digest.daily"
        ? '<input type="hidden" name="mode" value="immediate">'
        : select("mode", "Mode", digestModes, mode);
    }
    editor.elements.type_key.onchange = () => {
      const target = editor.elements.target.value;
      const selected = audience.value;
      showMode(editor.elements.mode.value);
      populate(target, selected);
    };
    showMode(rule?.mode);
    populate(rule?.target, rule?.audience);
    bindForm(editor, async data => {
      data.site_id ||= null;
      data.area_id ||= null;
      data.throttle_seconds = data.throttle_seconds === "" ? null : Number(data.throttle_seconds);
      data.enabled = Boolean(data.enabled);
      await api.notifications(rule ? "PATCH" : "POST", rule ? "rules/" + encodeURIComponent(rule.id) : "rules", data);
      panel.close();
      await refresh();
    });
  }

  async function loadNotificationRules(host, page = 1) {
    const [choices, types, sites] = await Promise.all([
      api.notifications("GET", "rules", undefined, {page}), api.notifications("GET", "types"), api.listSites(),
    ]);
    if (!choices.items.length && page > 1) return loadNotificationRules(host, page - 1);
    const typeChoices = types.map(item => ({id: item.key, name: item.title}));
    const name = (options, id, fallback) => options.find(row => row.id === id)?.name || fallback;
    const targets = {role: choices.roles, user: choices.users, dynamic: dynamicTargets};
    const refresh = (next = page) => loadNotificationRules(host, next).catch(error => global.Logbook._toast(error.message));
    host.innerHTML = '<button type="button" class="btn" data-add-rule>Add rule</button>' +
      table(["Notification type", "Channel", "Audience", "Site", "Area", "Mode", "Status", "Actions"], choices.items.map(rule => {
        const site = sites.find(item => item.id === rule.site_id);
        return [
          esc(name(typeChoices, rule.type_key, rule.type_key === "*" ? "All types" : rule.type_key)) +
            (rule.preset_key ? ' <span class="pill">From preset</span>' : ""),
          esc(name(choices.channels, rule.channel_id, rule.channel_id)),
          esc(rule.audience === "room" ? "Chat room" : name(targets[rule.audience], rule.target, rule.target)), esc(site?.name || "All sites"),
          esc(name(site?.areas || [], rule.area_id, "All areas")), esc(name(digestModes, rule.mode, "Immediately")), rule.enabled ? "Enabled" : "Disabled",
          button("edit-rule", rule.id, "Edit rule") + " " + button("remove-rule", rule.id, "Delete rule"),
        ];
      }), "No notification rules.") + `<div class="pager">${pager("notice-rules-page", choices)}</div>`;
    host.querySelector("[data-add-rule]").onclick = () => editNotificationRule(null, choices, typeChoices, sites, refresh);
    bindNotificationActions(host, choices.items, {
      editRule: row => editNotificationRule(row, choices, typeChoices, sites, refresh),
      removeRule: row => removeNotification("rules", row, "Delete this notification rule?", refresh),
    });
    bindPages(host, "notice-rules-page", refresh);
  }

  async function loadNotificationPresets(host) {
    const [presets, types, choices, sites] = await Promise.all([
      api.notifications("GET", "presets"), api.notifications("GET", "types"),
      api.notifications("GET", "rules", undefined, {page_size: 1}), api.listSites(),
    ]);
    host.innerHTML = presets.map(preset => `<section class="card" data-preset="${esc(preset.key)}"
      aria-label="${esc(preset.title)}"><h3>${esc(preset.title)}</h3><p>${esc(preset.description)}</p>
      ${form(preset.slots.map(slot => select("slot_" + esc(slot.key), slot.title, slot.channels, "",
        slot.channels.length ? "Choose a channel" : "No eligible channels")).join("") + locationFields(sites), "Preview")}
      <button type="button" class="btn" data-apply-preset>Apply</button>
      <button type="button" class="btn" data-remove-preset>Remove</button>
      <p data-preset-status role="status"></p><div data-preset-result></div>
    </section>`).join("");
    for (const preset of presets) {
      const card = [...host.querySelectorAll("[data-preset]")].find(node => node.dataset.preset === preset.key);
      const editor = card.querySelector("form");
      const apply = card.querySelector("[data-apply-preset]");
      const remove = card.querySelector("[data-remove-preset]");
      const preview = editor.querySelector('button[type="submit"]');
      const status = card.querySelector("[data-preset-status]");
      const result = card.querySelector("[data-preset-result]");
      const endpoint = "presets/" + encodeURIComponent(preset.key);
      let count = preset.rule_count;
      let busy = false;
      function showCount() {
        remove.textContent = `Remove (${count})`;
        remove.disabled = busy || !count;
      }
      async function run(action) {
        if (busy) return;
        busy = true;
        preview.disabled = apply.disabled = true;
        showCount();
        const error = editor.querySelector(".form-error");
        report(error, "");
        try {
          await action();
        } catch (failure) {
          report(error, failure.message);
        } finally {
          busy = false;
          preview.disabled = apply.disabled = false;
          showCount();
        }
      }
      function expand(data, dry_run) {
        return run(async () => {
          const channels = Object.fromEntries(preset.slots.map(slot => [slot.key, data["slot_" + slot.key]]));
          const response = await api.notifications("POST", endpoint + "/apply", {
            channels, site_id: data.site_id || null, area_id: data.area_id || null, dry_run,
          });
          if (!dry_run) count += response.created.length;
          status.textContent = `${dry_run ? "Would create" : "Created"} ${response.created.length}, skipped ${response.skipped.length}.`;
          result.innerHTML = table(["Notification type", "Channel", "Audience", "Mode", "Result"],
            [...response.created, ...response.skipped].map(row => [
              types.find(type => type.key === row.type_key)?.title || row.type_key,
              choices.channels.find(channel => channel.id === row.channel_id)?.name || row.channel_id,
              row.audience === "room" ? "Chat room" :
                (row.audience === "role" ? choices.roles : dynamicTargets).find(item => item.id === row.target)?.name || row.target,
              digestModes.find(mode => mode.id === row.mode)?.name || row.mode,
              row.reason || (dry_run ? "Would create" : "Created"),
            ].map(esc)), "No rules.");
        });
      }
      bindLocation(editor, sites, "All areas");
      bindForm(editor, data => expand(data, true));
      apply.onclick = () => expand(entries(editor), false);
      remove.onclick = () => {
        if (!confirmAction(`Remove all ${count} rules from this preset?`)) return;
        run(async () => {
          const response = await api.notifications("DELETE", endpoint + "/rules");
          count = 0;
          result.replaceChildren();
          status.textContent = `Removed ${response.removed}.`;
        });
      };
      showCount();
    }
  }

  async function loadNotificationDeliveries(host) {
    const choices = await api.notifications("GET", "rules", undefined, {page_size: 1});
    const types = await api.notifications("GET", "types");
    host.innerHTML = filters(select("type_key", "Notification type", types.map(type => ({id: type.key, name: type.title})), "", "Any type") +
      select("state", "Delivery state", ["pending", "sending", "delivered", "dead", "skipped", "held", "digested"].map(state => ({id: state, name: state})), "", "Any state") +
      select("channel_id", "Channel", choices.channels, "", "Any channel") +
      select("user_id", "User", choices.users, "", "Any user")) + '<div data-notice-history></div>';
    const editor = host.querySelector("form");
    const results = host.querySelector("[data-notice-history]");
    let applied = {};
    let request = 0;
    async function load(page) {
      const current = ++request;
      try {
        const data = await api.notifications("GET", "deliveries", undefined, {...applied, page});
        if (current !== request) return;
        if (!data.items.length && page > 1) return load(page - 1);
        report(editor.querySelector(".form-error"), "");
        results.innerHTML = table(["Created (UTC)", "Subject", "Target", "State", "Reason", "Attempts", "Suppressed", ""],
          data.items.map(row => [
            ...[new Date(row.created_at * 1000).toISOString(), row.subject, (row.channel_name && [row.channel_name, row.describe].filter(Boolean).join(" · ")) || row.target || (row.user_id && choices.users.find(user => user.id === row.user_id)?.name) || "—", row.state, row.error,
              row.attempts, row.suppressed_count].map(esc),
            row.can_replay ? button("replay-notice", row.id, "Replay") : "",
          ]), "No notification deliveries.") + `<div class="pager">${pager("notice-history-page", data)}</div>`;
        bindNotificationActions(results, data.items, {replayNotice: row => {
          const panel = dialog("Replay notification", form(input("reason", "Reason", "text", "", 'required maxlength="500"'), "Queue replay"));
          bindForm(panel.querySelector("form"), async ({reason}) => {
            await api.notifications("POST", "deliveries/" + encodeURIComponent(row.id) + "/replay", {reason: reason.trim()});
            panel.close();
            await load(page);
          });
        }});
        bindPages(results, "notice-history-page", load);
      } catch (error) {
        if (current === request) report(editor.querySelector(".form-error"), error.message);
      }
    }
    bindForm(editor, () => { applied = entries(editor); return load(1); });
    await load(1);
  }

  function viewNotifications() {
    const me = global.Logbook.getState().me;
    const tabs = [];
    if (!me?.site_id && !me?.area_id) {
      if (global.LogbookV4.can("settings.manage")) tabs.push(["Channels", loadNotificationChannels]);
      if (global.LogbookV4.can("webhooks.manage")) {
        tabs.push(["Rules", loadNotificationRules], ["Presets", loadNotificationPresets], ["Delivery log", loadNotificationDeliveries]);
      }
    }
    if (!tabs.length) return "<h2>Notifications</h2><p>Notification administration requires installation-wide access.</p>";
    return mount("admin-notifications", `<h2>Notifications</h2><div class="row" aria-label="Notification settings">
      ${tabs.map(([name], index) => button("notice-tab", index, name)).join(" ")}</div>
      <section class="card" data-notice-tab-content></section>`, root => {
      const content = root.querySelector("[data-notice-tab-content]");
      function activate(index) {
        root.querySelectorAll("[data-notice-tab]").forEach((control, i) => {
          control.setAttribute("aria-pressed", String(i === index));
        });
        const host = document.createElement("div");
        host.textContent = "Loading…";
        content.replaceChildren(host);
        tabs[index][1](host).catch(error => { host.textContent = error.message; });
      }
      root.querySelectorAll("[data-notice-tab]").forEach(control => {
        control.onclick = () => activate(Number(control.dataset.noticeTab));
      });
      activate(0);
    });
  }

  global.LogentraAdmin = { table, pager, form, filters, locationFields, bindLocation, secretDialog, confirmAction,
    viewUsers, viewAudit, viewIntegrations, viewNotifications, bindAreas, editEquipmentLocation, profile, requirePasswordChange };
})(window);
