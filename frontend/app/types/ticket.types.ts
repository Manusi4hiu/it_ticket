/**
 * Shared Ticket Types — SINGLE SOURCE OF TRUTH
 *
 * SEMUA komponen dan service import dari sini, bukan inline define.
 */

// ─────────────────────────────────────────────
// Enums / Literal Unions
// ─────────────────────────────────────────────

export type SLAStatus = "good" | "warning" | "breached";
export type TicketStatus = string;
export type TicketPriority = string;
export type TicketCategory = string;

// ─────────────────────────────────────────────
// Note
// ─────────────────────────────────────────────

export interface TicketNote {
    id: number;
    content: string;
    author: string;
    createdAt: Date;
    isInternal: boolean;
    imageUrl?: string;
}

// ─────────────────────────────────────────────
// Submitter Feedback (per siklus resolve)
// ─────────────────────────────────────────────

export interface TicketFeedback {
    id: number;
    ticketId: number;
    status: 'pending' | 'satisfied' | 'reopened' | 'auto_closed' | string;
    rating?: number;
    comment?: string;
    reopenReason?: string;
    resolvedAtSnapshot?: Date;
    submittedAt?: Date;
    createdAt?: Date;
}

// ─────────────────────────────────────────────
// Ticket
// ─────────────────────────────────────────────

export interface Ticket {
    id: number;
    ticketCode?: string;
    title: string;
    description: string;
    status: TicketStatus;
    priority: TicketPriority;
    category: TicketCategory;
    output?: string;
    teamId?: number;
    teamCode?: string;
    teamName?: string;
    submitterName: string;
    submitterEmail: string;
    submitterPhone?: string;
    submitterDepartment?: string;
    receiveUpdates?: boolean;
    imageUrl?: string;
    assignedTo?: string;
    assignedToId?: number;
    collaborators: string[];
    collaboratorIds: number[];
    slaDeadline?: Date;
    slaPausedAt?: Date;
    slaStatus: SLAStatus;
    takenAt?: Date;
    transferredAt?: Date;
    responseDeadline?: Date;
    firstRespondedAt?: Date;
    responseSlaStatus?: SLAStatus;
    resolutionSummary?: string;
    resolutionImageUrl?: string;
    resolvedAt?: Date;
    createdAt: Date;
    updatedAt: Date;
    notes: TicketNote[];
    feedbacks?: TicketFeedback[];
    hasStaffAccess?: boolean;
}

// ─────────────────────────────────────────────
// Stats
// ─────────────────────────────────────────────

export interface TicketSLA {
    breached: number;
    warning: number;
    healthy: number;
}

export interface TicketTrend {
    day: string;
    date?: string;
    created: number;
    resolved: number;
}

export interface TicketStats {
    total: number;
    open: number;
    new: number;
    assigned: number;
    resolved: number;
    workedOn: number;
    pending: number;
    // Snapshot semua waktu untuk badge segmented halaman Tickets — scope sama
    // dengan daftar (bukan kohort KPI berjendela seperti field di atas).
    badgeCounts?: {
        all: number;
        new: number;
        progress: number;
        done: number;
        pending: number;
    };
    sla: TicketSLA;
    byPriority: Record<string, number>;
    byCategory: Record<string, number>;
    byDepartment: Record<string, number>;
    trend: TicketTrend[];
    avgResolutionTime: number;
}

// ─────────────────────────────────────────────
// Payloads
// ─────────────────────────────────────────────

export interface CreateTicketPayload {
    title: string;
    description: string;
    category: string;
    output?: string | null;
    priority?: string;
    submitterName: string;
    submitterEmail: string;
    submitterPhone?: string;
    submitterDepartment?: string;
    receiveUpdates?: boolean;
    teamId?: number | string;
    teamCode?: string;
    deadline?: string;
}
