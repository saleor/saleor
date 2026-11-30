# Staff management is limited to the requestor's own permission scope

**Tags:** security, permissions

Holding `MANAGE_STAFF` does not let a requestor manage every staff member. A
requestor (a staff user or an app) can only act on a staff user whose permissions
are all permissions the requestor also holds. For permission groups, the
requestor must also have access to the group's channels. Superusers are exempt,
because they implicitly hold every permission.

Without this rule, anyone with `MANAGE_STAFF` could act against a more privileged
admin, superusers included: change their account, delete it, or lock them out of
it. They could also give themselves permissions they don't have by editing groups.
That would make `MANAGE_STAFF` equivalent to every permission in the system.

The check is `get_out_of_scope_users` (and `can_user_manage_group` for groups) in
`saleor/graphql/account/utils.py`. It fails with `OUT_OF_SCOPE_USER` (or the
group/permission/channel variants). It is applied in `staffUpdate`,
`staffDelete`, `staffBulkDelete`, the permission-group mutations and
`staffForcePasswordReset`.

## Superusers

A stricter rule sits on top of the scope rule: no one can deactivate a superuser,
not even another superuser (`staffUpdate`, `userBulkSetActive`). Deactivation has
no self-service way back, so the most privileged account is protected outright.

`staffForcePasswordReset` does not have this protection. Through the scope rule, a
superuser target is reachable only by another superuser or by an app holding every
permission. A forced reset is recoverable: the user regains access through the
emailed link.

## Consequences

- Every new mutation that changes, removes or locks out a staff user must apply
  the scope check. It is not enforced centrally, so a mutation that skips it brings
  the escalation back. `MANAGE_STAFF` in `Meta.permissions` is not enough on its own.
- Apps follow the same rule as users: an app can only act on staff whose
  permissions the app holds.
