(function (global) {
  "use strict";

  const renderers = new Map();
  const scripts = new Map();
  const panelSpecs = new Map();
  const panelScripts = new Map();

  function register(view, renderFn) {
    if (typeof renderFn !== "function" || renderers.has(view)) {
      throw new Error("Invalid or duplicate module view: " + view);
    }
    renderers.set(view, renderFn);
  }

  function loadScript(src, refresh) {
    if (!scripts.has(src)) {
      const script = document.createElement("script");
      script.src = src;
      scripts.set(src, "loading");
      script.onload = () => {
        scripts.set(src, "loaded");
        refresh();
      };
      script.onerror = () => {
        scripts.set(src, "failed");
        refresh();
      };
      document.head.append(script);
    }
    return scripts.get(src);
  }

  function registerWorkOrderPanel(key, spec) {
    if (typeof key !== "string" || !/^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$/.test(key) ||
        typeof spec?.render !== "function" || (spec.bind != null && typeof spec.bind !== "function") ||
        panelSpecs.has(key)) {
      throw new Error("Invalid or duplicate work order panel: " + key);
    }
    panelSpecs.set(key, spec);
  }

  function moduleScript(item) {
    return typeof item.script === "string" && item.script.startsWith("/modules/" + item.name + "/") &&
      /^\/modules\/[a-z][a-z0-9_]*\/[a-zA-Z0-9_-]+(?:\/[a-zA-Z0-9_-]+)*\.js$/.test(item.script);
  }

  function mountPanels(panels, refresh) {
    panelScripts.clear();
    for (const item of panels || []) {
      if (!moduleScript(item)) continue;
      panelScripts.set(item.key, item.script);
      loadScript(item.script, refresh);
    }
  }

  function workOrderPanel(key) {
    const script = panelScripts.get(key);
    const spec = script ? panelSpecs.get(key) : undefined;
    const status = scripts.get(script);
    return {spec, status: status === "loading" ? "loading" : status === "loaded" && spec ? "loaded" : "failed"};
  }

  function mount(items, views, refresh) {
    const operations = document.getElementById("module-nav-operations");
    const admin = document.getElementById("module-nav-admin");
    operations.replaceChildren();
    admin.replaceChildren();

    for (const item of items || []) {
      if (Object.hasOwn(views, item.view) || (item.slot !== "operations" && item.slot !== "admin")) continue;
      const slot = item.slot === "operations" ? operations : admin;
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.act = "goto";
      button.dataset.view = item.view;
      button.dataset.needPerm = item.permission;
      button.textContent = item.label;
      slot.append(button);

      const status = moduleScript(item) ? loadScript(item.script, refresh) : "";
      views[item.view] = renderers.get(item.view) || (() => status === "loading"
        ? "<p>Loading page…</p>" : "<p>This page is unavailable.</p>");
    }
  }

  global.LogentraModules = { register, mount, registerWorkOrderPanel, mountPanels, workOrderPanel };
})(window);
