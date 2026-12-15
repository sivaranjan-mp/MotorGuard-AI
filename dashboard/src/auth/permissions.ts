import type { UserRole } from "../types/api";

const ACKNOWLEDGE_ROLES: ReadonlySet<UserRole> = new Set([
  "admin",
  "engineer",
  "operator",
]);

/**
 * UI capability helpers matching backend RBAC rules.
 *
 * IMPORTANT: Hiding or disabling UI controls is strictly for usability.
 * Authorization and device-scope enforcement are always performed server-side
 * by FastAPI dependencies (`require_roles`, `can_access_device`).
 */
export function canAcknowledgeEvents(role: UserRole): boolean {
  return ACKNOWLEDGE_ROLES.has(role);
}

export function canRecordFaultReset(role: UserRole): boolean {
  return role === "admin" || role === "engineer";
}

export function canEditMotorProfiles(role: UserRole): boolean {
  return role === "admin" || role === "engineer";
}

export function canManageUsers(role: UserRole): boolean {
  return role === "admin";
}

export function canViewAuditLogs(role: UserRole): boolean {
  return role === "admin";
}

export function getRoleLabel(role: UserRole): string {
  switch (role) {
    case "admin":
      return "Administrator";
    case "engineer":
      return "Engineer";
    case "operator":
      return "Operator";
  }
}
