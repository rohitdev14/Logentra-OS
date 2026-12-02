(function (global) {
  "use strict";

  const renderers = new Map();
  const scripts = new Map();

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

      const sameModule = typeof item.script === "string" && item.script.startsWith("/modules/" + item.name + "/");
      const validScript = sameModule && /^\/modules\/[a-z][a-z0-9_]*\/[a-zA-Z0-9_-]+(?:\/[a-zA-Z0-9_-]+)*\.js$/.test(item.script);
      const status = validScript ? loadScript(item.script, refresh) : "";
      views[item.view] = renderers.get(item.view) || (() => status === "loading"
        ? "<p>Loading page…</p>" : "<p>This page is unavailable.</p>");
    }
  }

  global.LogentraModules = { register, mount };
})(window);
