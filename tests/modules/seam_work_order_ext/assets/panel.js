window.LogentraModules.registerWorkOrderPanel("seam_work_order_ext.comments", {
  render(order, ctx) {
    return '<p>Comments recorded: ' + ctx.esc(order.extensions["seam_work_order_ext.comments"].comments) +
      '</p><button type="button" class="btn" data-refresh-comment-check>Refresh count</button>';
  },
  bind(root, order, ctx) {
    root.querySelector("[data-refresh-comment-check]").onclick = ctx.reload;
  }
});
