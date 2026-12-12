"""Explicit contract for every mounted method and route.

Object resolution and permission enforcement live in authz and the route dependencies.
Conditional policies describe request-specific checks that are evaluated by the handler.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class RoutePolicy:
    kind: str
    permissions: tuple[str, ...] = ()
    scoped: bool = True
    object_kind: str = ""
    action: str = ""
    parameter: str = ""
    any_of: tuple[str, ...] = ()
    condition: str = ""


def authenticated(*permissions, **options):
    return RoutePolicy("authenticated", permissions, **options)


def object_policy(kind, action, parameter, *permissions, **options):
    return RoutePolicy("object", permissions, object_kind=kind, action=action, parameter=parameter, **options)


PUBLIC = RoutePolicy("public")
PUBLIC_ROUTES = frozenset({
    ('GET', '/'),
    ('POST', '/api/auth/login'),
    ('GET', '/api/health'),
    ('GET', '/api/ready'),
    ('GET', '/apple-touch-icon.png'),
    ('GET', '/docs'),
    ('HEAD', '/docs'),
    ('GET', '/docs/oauth2-redirect'),
    ('HEAD', '/docs/oauth2-redirect'),
    ('GET', '/favicon.ico'),
    ('GET', '/openapi.json'),
    ('HEAD', '/openapi.json'),
    ('POST', '/q/login'),
    ('POST', '/q/logout'),
    ('GET', '/q/{code}'),
    ('GET', '/redoc'),
    ('HEAD', '/redoc'),
    ('GET', '/static'),
    ('HEAD', '/static'),
})


ROUTE_POLICIES = {
    **dict.fromkeys(PUBLIC_ROUTES, PUBLIC),
    ("GET", "/q/{code}"): RoutePolicy("public", condition="qr_login_page"),
    ('DELETE', '/api/annotations/{aid}'): object_policy('reading', 'delete_annotation', 'aid', 'annotations.write'),
    ('GET', '/api/approval-routes'): authenticated('documents.read'),
    ('POST', '/api/approval-routes'): authenticated('routes.manage', scoped=False),
    ('DELETE', '/api/approval-routes/{rid}'): authenticated('routes.manage', scoped=False),
    ('GET', '/api/approval-routes/{rid}'): authenticated('documents.read', scoped=False),
    ('PATCH', '/api/approval-routes/{rid}'): authenticated('routes.manage', scoped=False),
    ('GET', '/api/audit'): authenticated('audit.read', scoped=True),
    ('POST', '/api/auth/change-password'): authenticated(condition='password_change'),
    ('POST', '/api/auth/logout'): authenticated(),
    ('GET', '/api/auth/me'): authenticated(),
    ('GET', '/api/auth/permissions'): authenticated(),
    ('GET', '/api/auth/sessions'): authenticated(condition='user_session'),
    ('DELETE', '/api/auth/sessions/{sid}'): authenticated(condition='user_session'),
    ('GET', '/api/bootstrap'): authenticated('equipment.read'),
    ('GET', '/api/crews'): authenticated('shifts.manage'),
    ('POST', '/api/crews'): authenticated('shifts.manage'),
    ('PATCH', '/api/crews/{identifier}'): authenticated('shifts.manage'),
    ('GET', '/api/crews/{identifier}/members'): authenticated('shifts.manage'),
    ('PATCH', '/api/crews/{identifier}/members'): authenticated('shifts.manage'),
    ('POST', '/api/crews/{identifier}/members'): authenticated('shifts.manage'),
    ('DELETE', '/api/crews/{identifier}/members/{user_id}'): authenticated('shifts.manage'),
    ('GET', '/api/dashboard'): authenticated('equipment.read', 'readings.read', 'workorders.read', 'documents.read'),
    ('DELETE', '/api/data'): authenticated('settings.manage', scoped=False),
    ('POST', '/api/demo'): authenticated('settings.manage', scoped=False),
    ('GET', '/api/documents'): authenticated('documents.read'),
    ('POST', '/api/documents'): authenticated('documents.upload', condition='document_links'),
    ('GET', '/api/documents/queue'): authenticated('documents.read'),
    ('GET', '/api/documents/{did}'): object_policy('document', 'access', 'did', 'documents.read'),
    ('PATCH', '/api/documents/{did}'): object_policy('document', 'access', 'did', 'documents.upload', condition='document_links'),
    ('POST', '/api/documents/{did}/approve'): object_policy('document', 'approve', 'did', 'documents.approve'),
    ('POST', '/api/documents/{did}/comments'): object_policy('document', 'access', 'did', 'documents.read'),
    ('GET', '/api/documents/{did}/file'): object_policy('document', 'access', 'did', 'documents.read'),
    ('POST', '/api/documents/{did}/reject'): object_policy('document', 'reject', 'did', 'documents.approve'),
    ('POST', '/api/documents/{did}/return'): object_policy('document', 'return_for_changes', 'did', 'documents.approve'),
    ('POST', '/api/documents/{did}/submit'): object_policy('document', 'access', 'did', 'documents.upload'),
    ('POST', '/api/documents/{did}/versions'): object_policy('document', 'access', 'did', 'documents.upload'),
    ('GET', '/api/equipment'): authenticated('equipment.read'),
    ('POST', '/api/equipment'): authenticated('equipment.write'),
    ('POST', '/api/equipment/bulk'): authenticated('equipment.write'),
    ('POST', '/api/equipment/qr-codes'): authenticated('equipment.write'),
    ('GET', '/api/equipment/qr-labels'): authenticated('equipment.read'),
    ('DELETE', '/api/equipment/{eid}'): object_policy('equipment', 'delete', 'eid', 'equipment.write'),
    ('GET', '/api/equipment/{eid}'): object_policy('equipment', 'get', 'eid', 'equipment.read'),
    ('PATCH', '/api/equipment/{eid}'): object_policy('equipment', 'patch', 'eid', 'equipment.write'),
    ('POST', '/api/equipment/{eid}/qr-code/rotate'): object_policy('equipment', 'qr_access', 'eid', 'equipment.write'),
    ('GET', '/api/events/out-of-range'): authenticated('readings.read'),
    ('GET', '/api/export/equipment.csv'): authenticated('equipment.read'),
    ('GET', '/api/export/json'): authenticated('readings.read', 'equipment.read', 'records.read', 'templates.read', scoped=False),
    ('GET', '/api/export/readings.csv'): authenticated('readings.read'),
    ('GET', '/api/fields'): authenticated('equipment.read'),
    ('POST', '/api/handover-comments/{comment_id}/answer'): object_policy('handover', 'outgoing', 'comment_id', 'shiftlog.read'),
    ('GET', '/api/handovers'): authenticated('shiftlog.read'),
    ('GET', '/api/handovers/export.csv'): authenticated('shiftlog.read'),
    ('GET', '/api/handovers/notifications'): authenticated('shiftlog.read'),
    ('GET', '/api/handovers/{identifier}'): object_policy('handover', 'access', 'identifier', 'shiftlog.read'),
    ('PATCH', '/api/handovers/{identifier}'): object_policy('handover', 'outgoing', 'identifier', 'shiftlog.read'),
    ('POST', '/api/handovers/{identifier}/acknowledge'): object_policy('handover', 'incoming', 'identifier', 'shiftlog.read'),
    ('POST', '/api/handovers/{identifier}/items'): object_policy('handover', 'outgoing', 'identifier', 'shiftlog.read'),
    ('DELETE', '/api/handovers/{identifier}/items/{item_id}'): object_policy('handover', 'outgoing', 'identifier', 'shiftlog.read'),
    ('POST', '/api/handovers/{identifier}/items/{item_id}/questions'): object_policy('handover', 'incoming', 'identifier', 'shiftlog.read'),
    ('POST', '/api/handovers/{identifier}/items/{item_id}/seen'): object_policy('handover', 'incoming', 'identifier', 'shiftlog.read'),
    ('GET', '/api/handovers/{identifier}/report'): object_policy('handover', 'access', 'identifier', 'shiftlog.read'),
    ('POST', '/api/handovers/{identifier}/return'): object_policy('handover', 'return', 'identifier', 'shiftlog.read'),
    ('POST', '/api/handovers/{identifier}/sign-off'): object_policy('handover', 'outgoing', 'identifier', 'shiftlog.read'),
    ('POST', '/api/ingest/file'): authenticated('readings.write', condition='table_import'),
    ('POST', '/api/ingest/readings'): authenticated('readings.write', condition='optional_equipment_creation'),
    ('GET', '/api/notifications/types'): authenticated(),
    ('GET', '/api/notifications/channels'): authenticated('settings.manage', scoped=False),
    ('POST', '/api/notifications/channels'): authenticated('settings.manage', scoped=False),
    ('GET', '/api/notifications/channels/{cid}'): authenticated('settings.manage', scoped=False),
    ('PATCH', '/api/notifications/channels/{cid}'): authenticated('settings.manage', scoped=False),
    ('DELETE', '/api/notifications/channels/{cid}'): authenticated('settings.manage', scoped=False),
    ('POST', '/api/notifications/channels/{cid}/test'): authenticated('settings.manage', scoped=False),
    ('GET', '/api/notifications/presets'): authenticated('webhooks.manage', scoped=False),
    ('POST', '/api/notifications/presets/{key}/apply'): authenticated('webhooks.manage', scoped=False),
    ('DELETE', '/api/notifications/presets/{key}/rules'): authenticated('webhooks.manage', scoped=False),
    ('GET', '/api/notifications/rules'): authenticated('webhooks.manage', scoped=False),
    ('POST', '/api/notifications/rules'): authenticated('webhooks.manage', scoped=False),
    ('GET', '/api/notifications/rules/{rid}'): authenticated('webhooks.manage', scoped=False),
    ('PATCH', '/api/notifications/rules/{rid}'): authenticated('webhooks.manage', scoped=False),
    ('DELETE', '/api/notifications/rules/{rid}'): authenticated('webhooks.manage', scoped=False),
    ('GET', '/api/notifications/deliveries'): authenticated('webhooks.manage', scoped=False),
    ('POST', '/api/notifications/deliveries/{did}/replay'): authenticated('webhooks.manage', scoped=False),
    ('GET', '/api/notifications/inbox'): authenticated(condition='user_session'),
    ('GET', '/api/notifications/inbox/unread-count'): authenticated(condition='user_session'),
    ('POST', '/api/notifications/inbox/read'): authenticated(condition='user_session'),
    ('POST', '/api/notifications/inbox/{iid}/read'): authenticated(condition='user_session'),
    ('POST', '/api/notifications/inbox/{iid}/unread'): authenticated(condition='user_session'),
    ('DELETE', '/api/notifications/inbox/{iid}'): authenticated(condition='user_session'),
    ('GET', '/api/notifications/digest'): authenticated('settings.manage', scoped=False),
    ('PUT', '/api/notifications/digest'): authenticated('settings.manage', scoped=False),
    ('GET', '/api/notifications/prefs'): authenticated(condition='user_session'),
    ('PUT', '/api/notifications/prefs'): authenticated(condition='user_session'),
    ('GET', '/api/integrations/health'): authenticated('webhooks.manage', scoped=False),
    ('GET', '/api/logs'): authenticated('readings.read'),
    ('DELETE', '/api/logs/{entry_id}/annotations/{parameter}'): object_policy('reading', 'delete_log_annotation', 'entry_id', 'annotations.write'),
    ('PUT', '/api/logs/{entry_id}/annotations/{parameter}'): object_policy('reading', 'put_log_annotation', 'entry_id', 'annotations.write'),
    ('POST', '/api/migrate/v2'): authenticated('settings.manage', scoped=False),
    ('POST', '/api/migrate/v2/file'): authenticated('settings.manage', scoped=False),
    ('GET', '/api/qr/{code}'): object_policy('equipment', 'summary', 'code', 'readings.read'),
    ('POST', '/api/qr/{code}/entry'): object_policy('equipment', 'entry', 'code', 'readings.write'),
    ('POST', '/api/qr/{code}/work-order'): object_policy('qr_entry', 'raise_work_order', 'code', 'workorders.create'),
    ('GET', '/api/readings'): authenticated('readings.read'),
    ('POST', '/api/readings'): authenticated('readings.write'),
    ('POST', '/api/readings/bulk'): authenticated('readings.write', condition='optional_equipment_creation'),
    ('GET', '/api/readings/photos/{pid}'): object_policy('equipment', 'photo', 'pid', 'readings.read'),
    ('DELETE', '/api/readings/{rid}'): object_policy('reading', 'delete_reading', 'rid', 'readings.write'),
    ('PUT', '/api/readings/{rid}/annotation'): object_policy('reading', 'put_annotation', 'rid', 'annotations.write'),
    ('GET', '/api/records'): authenticated('records.read'),
    ('POST', '/api/records'): authenticated('records.write'),
    ('DELETE', '/api/records/{rid}'): object_policy('record', 'delete', 'rid', 'records.write'),
    ('GET', '/api/records/{rid}'): object_policy('record', 'get', 'rid', 'records.read'),
    ('POST', '/api/records/{rid}/approve'): object_policy('record', 'approve', 'rid', 'records.approve'),
    ('GET', '/api/records/{rid}/audit'): object_policy('record', 'audit', 'rid', 'records.read'),
    ('POST', '/api/records/{rid}/return'): object_policy('record', 'return', 'rid', 'records.approve'),
    ('POST', '/api/records/{rid}/submit'): object_policy('record', 'submit', 'rid', 'records.write'),
    ('GET', '/api/roles'): authenticated('users.manage', scoped=False),
    ('POST', '/api/roles'): authenticated('users.manage', scoped=False),
    ('DELETE', '/api/roles/{rid}'): object_policy('role', 'manage', 'rid', 'users.manage', scoped=False),
    ('PATCH', '/api/roles/{rid}'): object_policy('role', 'manage', 'rid', 'users.manage', scoped=False),
    ('GET', '/api/roster'): authenticated('shiftlog.read'),
    ('PUT', '/api/roster'): authenticated('shifts.manage'),
    ('POST', '/api/roster/repeat'): authenticated('shifts.manage'),
    ('GET', '/api/settings/public-url'): authenticated('settings.manage', scoped=False),
    ('PUT', '/api/settings/public-url'): authenticated('settings.manage', scoped=False),
    ('GET', '/api/shift-escalation-roles'): authenticated('shifts.manage'),
    ('GET', '/api/shift-log-attachments/{identifier}'): object_policy('shift_log_entry', 'attachment', 'identifier', 'shiftlog.read'),
    ('GET', '/api/shift-log-categories'): authenticated('shiftlog.read'),
    ('POST', '/api/shift-log-categories'): authenticated('shifts.manage', condition='category_site'),
    ('PATCH', '/api/shift-log-categories/{identifier}'): authenticated('shifts.manage', condition='category_site'),
    ('GET', '/api/shift-log-entries'): authenticated('shiftlog.read'),
    ('POST', '/api/shift-log-entries/{entry_id}/amend'): object_policy('shift_log_entry', 'amend', 'entry_id', 'shiftlog.write'),
    ('POST', '/api/shift-log-entries/{entry_id}/attachments'): object_policy('shift_log_entry', 'add_attachment', 'entry_id', 'shiftlog.write'),
    ('POST', '/api/shift-log-entries/{entry_id}/comments'): object_policy('shift_log_entry', 'comment', 'entry_id', 'shiftlog.write'),
    ('POST', '/api/shift-log-entries/{entry_id}/void'): object_policy('shift_log_entry', 'void', 'entry_id', 'shiftlog.write'),
    ('GET', '/api/shift-patterns'): authenticated('shiftlog.read'),
    ('POST', '/api/shift-patterns'): authenticated('shifts.manage'),
    ('PATCH', '/api/shift-patterns/{identifier}'): authenticated('shifts.manage'),
    ('GET', '/api/shift-patterns/{identifier}/definitions'): authenticated('shiftlog.read'),
    ('POST', '/api/shift-patterns/{identifier}/definitions'): authenticated('shifts.manage'),
    ('PATCH', '/api/shift-patterns/{identifier}/definitions/{definition_id}'): authenticated('shifts.manage'),
    ('GET', '/api/shift-roster-users'): authenticated('shifts.manage'),
    ('GET', '/api/shifts/current'): authenticated('shiftlog.read'),
    ('GET', '/api/shifts/{shift_id}/entries'): object_policy('shift', 'access', 'shift_id', 'shiftlog.read'),
    ('POST', '/api/shifts/{shift_id}/entries'): object_policy('shift', 'access', 'shift_id', 'shiftlog.write'),
    ('GET', '/api/shifts/{shift_id}/handover'): object_policy('shift', 'access', 'shift_id', 'shiftlog.read'),
    ('GET', '/api/sites'): authenticated(any_of=('equipment.read', 'users.manage')),
    ('POST', '/api/sites'): authenticated('users.manage', scoped=False),
    ('GET', '/api/sites/{identifier}/handover-settings'): object_policy('site', 'access', 'identifier', 'shifts.manage'),
    ('PUT', '/api/sites/{identifier}/handover-settings'): object_policy('site', 'access', 'identifier', 'shifts.manage'),
    ('DELETE', '/api/sites/{sid}'): object_policy('site', 'manage', 'sid', 'users.manage', scoped=False),
    ('PATCH', '/api/sites/{sid}'): object_policy('site', 'manage', 'sid', 'users.manage', scoped=False),
    ('POST', '/api/sites/{sid}/areas'): object_policy('site', 'manage', 'sid', 'users.manage', scoped=False),
    ('PATCH', '/api/sites/{sid}/areas/{aid}'): object_policy('site', 'manage', 'sid', 'users.manage', scoped=False),
    ('DELETE', '/api/sites/{sid}/areas/{aid}'): object_policy('site', 'manage', 'sid', 'users.manage', scoped=False),
    ('GET', '/api/storage'): authenticated('settings.manage', scoped=False),
    ('PUT', '/api/sync'): authenticated(condition='catalog_fields'),
    ('GET', '/api/templates'): authenticated('templates.read'),
    ('POST', '/api/templates'): authenticated('templates.write', scoped=False),
    ('DELETE', '/api/templates/{tid}'): authenticated('templates.write', scoped=False),
    ('GET', '/api/users'): authenticated('users.manage', scoped=False),
    ('POST', '/api/users'): authenticated('users.manage', scoped=False),
    ('DELETE', '/api/users/{uid_}'): object_policy('user', 'manage', 'uid_', 'users.manage', scoped=False),
    ('GET', '/api/users/{uid_}'): object_policy('user', 'self_or_manage', 'uid_', condition='self_or_manage'),
    ('PATCH', '/api/users/{uid_}'): object_policy('user', 'manage', 'uid_', 'users.manage', scoped=False),
    ('GET', '/api/users/{uid_}/api-keys'): object_policy('user', 'self_or_manage', 'uid_', condition='self_or_manage'),
    ('POST', '/api/users/{uid_}/reset-password'): object_policy('user', 'manage', 'uid_', 'users.manage', scoped=False),
    ('POST', '/api/users/{uid_}/api-keys'): object_policy('user', 'manage', 'uid_', 'users.manage', scoped=False),
    ('DELETE', '/api/users/{uid_}/api-keys/{kid}'): object_policy('user', 'self_or_manage', 'uid_', condition='self_or_manage'),
    ('GET', '/api/users/{user_id}/sessions'): object_policy('user', 'manage', 'user_id', 'users.manage', scoped=False),
    ('DELETE', '/api/users/{user_id}/sessions/{sid}'): object_policy('user', 'manage', 'user_id', 'users.manage', scoped=False),
    ('GET', '/api/webhooks'): authenticated('webhooks.manage', scoped=False),
    ('POST', '/api/webhooks'): authenticated('webhooks.manage', scoped=False),
    ('GET', '/api/webhooks/deliveries'): authenticated('webhooks.manage', scoped=False),
    ('POST', '/api/webhooks/deliveries/{delivery_id}/replay'): authenticated('webhooks.manage', scoped=False),
    ('DELETE', '/api/webhooks/{wid}'): authenticated('webhooks.manage', scoped=False),
    ('GET', '/api/webhooks/{wid}'): authenticated('webhooks.manage', scoped=False),
    ('PATCH', '/api/webhooks/{wid}'): authenticated('webhooks.manage', scoped=False),
    ('GET', '/api/work-order-rules'): authenticated('workorders.read', scoped=False),
    ('POST', '/api/work-order-rules'): authenticated('workorders.assign', scoped=False),
    ('DELETE', '/api/work-order-rules/{rid}'): authenticated('workorders.assign', scoped=False),
    ('PATCH', '/api/work-order-rules/{rid}'): authenticated('workorders.assign', scoped=False),
    ('GET', '/api/work-orders'): authenticated('workorders.read'),
    ('POST', '/api/work-orders'): authenticated('workorders.create'),
    ('DELETE', '/api/work-orders/{wid}'): object_policy('work_order', 'delete', 'wid', any_of=('users.manage', 'workorders.assign', 'workorders.create')),
    ('GET', '/api/work-orders/{wid}'): object_policy('work_order', 'get_work_order', 'wid', 'workorders.read'),
    ('PATCH', '/api/work-orders/{wid}'): object_policy('work_order', 'edit', 'wid', any_of=('workorders.create', 'workorders.assign'), condition='work_order_patch_fields'),
    ('POST', '/api/work-orders/{wid}/assign'): object_policy('work_order', 'assign', 'wid', 'workorders.assign'),
    ('POST', '/api/work-orders/{wid}/attachments'): object_policy('work_order', 'add_attachment', 'wid', any_of=('workorders.create', 'workorders.assign')),
    ('POST', '/api/work-orders/{wid}/comments'): object_policy('work_order', 'add_comment', 'wid', any_of=('workorders.create', 'workorders.assign', 'workorders.close')),
    ('POST', '/api/work-orders/{wid}/labour'): object_policy('work_order', 'add_labour', 'wid', any_of=('workorders.create', 'workorders.assign')),
    ('POST', '/api/work-orders/{wid}/transition'): object_policy('work_order', 'transition', 'wid', any_of=('workorders.create', 'workorders.assign', 'workorders.close'), condition='work_order_fields'),
    ('GET', '/tags/print'): authenticated('equipment.read'),
}


def policy_for(method: str, path: str) -> RoutePolicy | None:
    from logentra_server import modules

    key = method, path
    if key in ROUTE_POLICIES:
        return ROUTE_POLICIES[key]
    for manifest in modules.current():
        if key in manifest.route_policies:
            return manifest.route_policies[key]
        if manifest.assets_path and key in _asset_policies(manifest):
            return PUBLIC
    return None


def all_route_policies() -> dict[tuple[str, str], RoutePolicy]:
    from logentra_server import modules

    policies = dict(ROUTE_POLICIES)
    for manifest in modules.current():
        policies.update(manifest.route_policies)
        if manifest.assets_path:
            policies.update(_asset_policies(manifest))
    return policies


def _asset_policies(manifest):
    return {(method, manifest.assets_prefix): PUBLIC for method in ("GET", "HEAD")}
