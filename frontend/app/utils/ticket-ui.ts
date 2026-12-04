/**
 * ticket-ui.ts
 *
 * Utility functions untuk UI logic yang berkaitan dengan ticket —
 * warna status, class priority, icon status, dll.
 * Terpusat agar tidak duplikat di dashboard, ticket detail, dan lainnya.
 */

import type { CSSProperties } from "react";
import type { Priority, Status } from "~/services/settings.service";

// ─────────────────────────────────────────────
// Status & Priority Colors
// ─────────────────────────────────────────────

const DEFAULT_PRIORITY_COLORS: Record<string, string> = {
  critical: "#ef4444",
  urgent: "#f43f5e",
  high: "#f59e0b",
  medium: "#3b82f6",
  low: "#94a3b8",
};

function expandHexColor(raw?: string | null): string | null {
  const c = String(raw || "").trim();
  if (!c) return null;
  if (/^#[0-9a-f]{6}$/i.test(c)) return c;
  if (/^#[0-9a-f]{3}$/i.test(c)) {
    return `#${c[1]}${c[1]}${c[2]}${c[2]}${c[3]}${c[3]}`;
  }
  return null;
}

/**
 * Ambil warna hex/CSS dari status berdasarkan list Status dari API.
 * Fallback ke warna neutral jika status tidak ditemukan.
 *
 * @param statusName - Nama status (case-insensitive)
 * @param statuses - Array Status dari settingsApi.getStatuses()
 * @returns CSS color string, contoh: "#10b981" atau "var(--color-neutral-8)"
 */
export function getStatusColor(statusName: string, statuses: Status[]): string {
  const found = statuses.find(
    (s) => s.name.toLowerCase() === statusName.toLowerCase()
  );
  return found?.color || "var(--color-neutral-8)";
}

function findMasterPriority(
  priorityName: string,
  priorities?: Priority[]
): Priority | undefined {
  const key = String(priorityName || "").trim().toLowerCase();
  if (!key) return undefined;
  return priorities?.find(
    (p) => String(p.name || "").trim().toLowerCase() === key
  );
}

/**
 * Cek apakah priority merupakan tingkat urgensi tertinggi (level 1 di master data).
 * Dipakai untuk ikon peringatan (mis. AlertTriangle / ArrowUpCircle) agar tetap
 * muncul meski nama level 1 diubah dari `Critical` menjadi `Bad` atau nama lain.
 */
export function isTopLevelPriority(
  priorityName: string,
  priorities?: Priority[]
): boolean {
  const key = String(priorityName || "").trim().toLowerCase();
  if (!key) return false;
  const found = findMasterPriority(key, priorities);
  if (found) return found.level === 1;
  if (priorities && priorities.length > 0) return false;
  return key === "critical" || key === "urgent";
}

/**
 * Kembalikan label tampilan priority sesuai kapitalisasi di master data Settings.
 */
export function getPriorityLabel(
  priorityName: string,
  priorities?: Priority[]
): string {
  const raw = String(priorityName || "").trim();
  const found = findMasterPriority(raw, priorities);
  if (found?.name) return found.name;
  if (!raw) return "Medium";
  return raw.charAt(0).toUpperCase() + raw.slice(1);
}

/**
 * Ambil warna priority secara dinamis dari master data Priority,
 * fallback ke palet bawaan (mis. `critical` historis) bila master berubah.
 */
export function getPriorityColor(
  priorityName: string,
  priorities?: Priority[]
): string {
  const key = String(priorityName || "").trim().toLowerCase();
  const found = findMasterPriority(key, priorities);
  if (found?.color?.trim()) {
    return found.color.trim();
  }
  if (DEFAULT_PRIORITY_COLORS[key]) {
    return DEFAULT_PRIORITY_COLORS[key];
  }
  if (found?.level === 1) return "#ef4444";
  return "#94a3b8";
}

/**
 * Hitung inline style badge priority (`backgroundColor`, `color`, `borderColor`)
 * mengikuti warna dari master data Priority / palet bawaan.
 */
export function getPriorityBadgeStyle(
  priorityName: string,
  priorities?: Priority[]
): CSSProperties {
  const resolved = getPriorityColor(priorityName, priorities);
  const hex = expandHexColor(resolved);
  if (hex) {
    return {
      backgroundColor: `${hex}1a`,
      color: hex,
      borderColor: `${hex}40`,
    };
  }
  return {
    backgroundColor: `color-mix(in srgb, ${resolved} 14%, transparent)`,
    color: resolved,
    borderColor: `color-mix(in srgb, ${resolved} 32%, transparent)`,
  };
}

// ─────────────────────────────────────────────
// CSS Class Helpers
// ─────────────────────────────────────────────

/**
 * Return CSS Module class name untuk priority badge.
 *
 * @param priority - Nama priority (case-insensitive)
 * @param styles - CSS Modules styles object dari route/component
 * @returns Class name string atau string kosong jika tidak cocok
 */
export function getPriorityClass(
  priority: string,
  styles: Record<string, string>,
  priorities?: Priority[]
): string {
  const p = String(priority || "").trim().toLowerCase();
  const found = findMasterPriority(p, priorities);
  if (found?.level === 1 || p === "critical" || p === "urgent") {
    return styles.priorityCritical ?? "";
  }
  if (found?.level === 2 || p === "high") {
    return styles.priorityHigh ?? "";
  }
  if (found?.level === 3 || p === "medium") {
    return styles.priorityMedium ?? "";
  }
  if (found?.level === 4 || p === "low") {
    return styles.priorityLow ?? "";
  }
  return "";
}

/**
 * Return CSS Module class name untuk status badge.
 *
 * @param status - Nama status (case-insensitive)
 * @param styles - CSS Modules styles object dari route/component
 * @returns Class name string atau string kosong jika tidak cocok
 */
export function getStatusClass(
  status: string,
  styles: Record<string, string>
): string {
  const s = status.toLowerCase();
  if (["new", "triaged", "assigned"].includes(s)) return styles.statusNew ?? "";
  if (["in progress", "in-progress"].includes(s)) return styles.statusInprogress ?? "";
  if (["resolved", "closed"].includes(s)) return styles.statusResolved ?? "";
  return "";
}

// ─────────────────────────────────────────────
// Formatters & Status Sorting
// ─────────────────────────────────────────────

export function getStatusWorkflowRank(statusOrName: string | { name: string; isDefault?: boolean }): number {
  const name = typeof statusOrName === 'string' ? statusOrName : statusOrName?.name || '';
  const isDef = typeof statusOrName === 'object' ? Boolean(statusOrName?.isDefault) : false;
  const lower = String(name || '').toLowerCase().trim();

  // 1. Initial/Default status always comes first
  if (isDef || lower === 'new') return 1;

  // 2. Lifecycle order: match backend ORDER BY
  // New(1) → Triaged(2) → Assigned(3) → In Progress(4) → Pending(5) → Resolved(6) → Closed(7)
  if (lower.includes('triage')) return 2;
  if (lower.includes('assign')) return 3;
  if (lower.includes('progress') || lower.includes('work') || lower.includes('dev')) return 4;
  if (lower.includes('pending') || lower.includes('hold') || lower.includes('wait')) return 5;
  if (lower.includes('resolve') || lower === 'completed') return 6;
  if (lower.includes('done') || lower.includes('closed')) return 7;
  return 10;
}

export function sortStatusesByWorkflow<T extends { name: string; isDefault?: boolean }>(statuses: T[]): T[] {
  return [...statuses].sort((a, b) => {
    const ra = getStatusWorkflowRank(a);
    const rb = getStatusWorkflowRank(b);
    if (ra !== rb) return ra - rb;
    return String(a.name).localeCompare(String(b.name));
  });
}

/**
 * Infer grup tombol segmented filter Tickets dari nama status.
 * Dipakai sebagai fallback ketika `filterGroup` eksplisit (Settings) belum diset
 * atau status dihapus — menjamin 3 tombol New/Progress/Done tetap berfungsi.
 *
 * @param name - Nama status
 * @param isDefault - Apakah status default (tiket baru)
 * @returns 'new' | 'progress' | 'done' | 'pending'
 */
export function inferFilterGroup(name: string, isDefault?: boolean): "new" | "progress" | "done" | "pending" {
  const lower = String(name || "").toLowerCase().trim();
  if (isDefault || lower === "new") return "new";
  if (lower.includes("pending") || lower.includes("hold") || lower.includes("wait")) return "pending";
  if (
    lower.includes("resolve") ||
    lower.includes("done") ||
    lower.includes("closed") ||
    lower === "completed"
  ) return "done";
  return "progress";
}

/**
 * Capitalize huruf pertama status name.
 *
 * @param statusName - Nama status raw
 * @returns Contoh: "in progress" → "In progress"
 */
export function formatStatus(statusName: string): string {
  return statusName.charAt(0).toUpperCase() + statusName.slice(1);
}

/**
 * Cek apakah status termasuk "resolved/completed".
 *
 * @param status - Nama status
 * @returns true jika ticket sudah selesai
 */
export function isResolvedStatus(status: string): boolean {
  return ["resolved", "completed"].includes(status.toLowerCase());
}

/**
 * Cek apakah ticket masih bisa di-take/di-assign.
 * Ticket dengan status selesai (resolved/closed/completed) TIDAK bisa di-take —
 * harus diubah statusnya dulu dari resolved ke status lain (aturan bisnis).
 *
 * @param status - Nama status ticket
 * @returns true jika take/assign masih diizinkan
 */
export function canTakeTicket(status: string): boolean {
  const s = String(status || "").toLowerCase().trim();
  return !["resolved", "closed", "completed"].includes(s);
}

/**
 * Cek apakah definisi master status merupakan status awal "New".
 */
export function isDefaultNewStatus(statusDef: {
  name?: string;
  isDefault?: boolean;
  filterGroup?: string | null;
}): boolean {
  return Boolean(
    statusDef?.isDefault ||
    String(statusDef?.name || "").trim().toLowerCase() === "new" ||
    statusDef?.filterGroup === "new"
  );
}

/**
 * Cek apakah tiket sudah terkunci dari status awal "New" (pernah diambil,
 * memiliki assignee, atau statusnya saat ini bukan "New").
 */
export function isTicketLockedFromNew(ticket: {
  status?: string;
  takenAt?: unknown;
  assignedToId?: unknown;
}): boolean {
  return Boolean(
    ticket?.takenAt ||
    ticket?.assignedToId ||
    String(ticket?.status || "").trim().toLowerCase() !== "new"
  );
}

/**
 * Urutkan status sesuai alur kerja dan sembunyikan status "New" bila tiket
 * sudah terkunci agar user tidak memicu penolakan 400/409 dari backend.
 */
export function getSelectableStatusesForTicket<
  T extends { name: string; isDefault?: boolean; filterGroup?: string | null }
>(
  statuses: T[],
  ticket: { status?: string; takenAt?: unknown; assignedToId?: unknown }
): T[] {
  const lockedFromNew = isTicketLockedFromNew(ticket);
  const currentLower = String(ticket?.status || "").trim().toLowerCase();
  return sortStatusesByWorkflow(statuses).filter(
    (s) =>
      !(
        lockedFromNew &&
        isDefaultNewStatus(s) &&
        String(s.name || "").trim().toLowerCase() !== currentLower
      )
  );
}
