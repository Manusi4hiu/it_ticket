/**
 * Ticket Service - Using backend API
 *
 * Domain service — converts raw API responses (snake_case, strings) into
 * app-level types (camelCase, Date objects).
 *
 * Types are imported from ~/types/*, NOT defined here.
 */

import { ticketsApi, usersApi } from './api.service';
import type { Ticket, TicketNote, SLAStatus } from '~/types/ticket.types';
import type { Agent } from '~/types/user.types';

// ── Backward-compat re-exports (routes import these from service) ──
export type { Ticket, TicketNote, Agent, SLAStatus };

// ─────────────────────────────────────────────
// Mapper: raw API record → domain Ticket
// ─────────────────────────────────────────────

function mapApiTicket(apiTicket: Record<string, unknown>): Ticket {
    return {
        id: apiTicket.id as number,
        ticketCode: apiTicket.ticketCode as string | undefined,
        title: apiTicket.title as string,
        description: apiTicket.description as string,
        status: apiTicket.status as string,
        priority: apiTicket.priority as string,
        category: apiTicket.category as string,
        submitterName: apiTicket.submitterName as string,
        submitterEmail: apiTicket.submitterEmail as string,
        submitterPhone: apiTicket.submitterPhone as string | undefined,
        submitterDepartment: apiTicket.submitterDepartment as string | undefined,
        imageUrl: apiTicket.imageUrl as string | undefined,
        assignedTo: apiTicket.assignedTo as string | undefined,
        assignedToId: apiTicket.assignedToId as number | undefined,
        collaborators: (apiTicket.collaborators as string[]) || [],
        collaboratorIds: (apiTicket.collaboratorIds as number[]) || [],
        createdAt: new Date(apiTicket.createdAt as string),
        updatedAt: new Date(apiTicket.updatedAt as string),
        resolvedAt: apiTicket.resolvedAt ? new Date(apiTicket.resolvedAt as string) : undefined,
        slaDeadline: apiTicket.slaDeadline ? new Date(apiTicket.slaDeadline as string) : undefined,
        slaPausedAt: apiTicket.slaPausedAt ? new Date(apiTicket.slaPausedAt as string) : undefined,
        slaStatus: apiTicket.slaStatus as SLAStatus,
        takenAt: apiTicket.takenAt ? new Date(apiTicket.takenAt as string) : undefined,
        transferredAt: apiTicket.transferredAt ? new Date(apiTicket.transferredAt as string) : undefined,
        responseDeadline: apiTicket.responseDeadline ? new Date(apiTicket.responseDeadline as string) : undefined,
        firstRespondedAt: apiTicket.firstRespondedAt ? new Date(apiTicket.firstRespondedAt as string) : undefined,
        responseSlaStatus: (apiTicket.responseSlaStatus as SLAStatus) || 'good',
        notes: ((apiTicket.notes as Array<Record<string, unknown>>) || []).map(note => ({
            id: note.id as number,
            content: note.content as string,
            author: note.author as string,
            createdAt: new Date(note.createdAt as string),
            isInternal: note.isInternal as boolean,
            imageUrl: note.imageUrl as string | undefined,
        })),
        resolutionSummary: apiTicket.resolutionSummary as string | undefined,
        resolutionImageUrl: apiTicket.resolutionImageUrl as string | undefined,
        hasStaffAccess: typeof apiTicket.hasStaffAccess === 'boolean' ? apiTicket.hasStaffAccess : undefined,
    };
}

// ─────────────────────────────────────────────
// Queries
// ─────────────────────────────────────────────

export async function getTickets(filters?: {
    status?: string;
    priority?: string;
    category?: string;
    assignedTo?: string;
    involvedTo?: string | number;
    search?: string;
    is_resolved?: boolean;
    is_pending?: boolean;
    startDate?: string;
    endDate?: string;
    start_date?: string;
    end_date?: string;
    date?: string;
    page?: number;
    per_page?: number;
}, signal?: AbortSignal): Promise<{ tickets: Ticket[]; total: number }> {
    const response = await ticketsApi.getAll(filters, signal);

    if (!response.success || !response.data) {
        if (!signal?.aborted) {
            console.error('Failed to fetch tickets:', response.error);
        }
        return { tickets: [], total: 0 };
    }

    return {
        tickets: response.data.tickets.map((t: any) => mapApiTicket(t as unknown as Record<string, unknown>)),
        total: response.data.total
    };
}

/**
 * Fetch all matching tickets across pages (backend clamps per_page to 1000)
 * so aggregation views like Staff Profile never suffer partial-slice KPI drift.
 */
export async function getAllTickets(filters?: {
    status?: string;
    priority?: string;
    category?: string;
    assignedTo?: string;
    involvedTo?: string | number;
    search?: string;
    is_resolved?: boolean;
    is_pending?: boolean;
    startDate?: string;
    endDate?: string;
    start_date?: string;
    end_date?: string;
    date?: string;
}): Promise<{ tickets: Ticket[]; total: number }> {
    const PAGE_SIZE = 1000;
    const MAX_PAGES = 50;
    const seen = new Map<number, Ticket>();
    let total = 0;

    for (let page = 1; page <= MAX_PAGES; page++) {
        const res = await getTickets({ ...filters, page, per_page: PAGE_SIZE });
        if (page === 1) total = res.total;
        for (const t of res.tickets) {
            seen.set(t.id, t);
        }
        if (res.tickets.length === 0 || seen.size >= total || res.tickets.length < PAGE_SIZE) {
            break;
        }
    }

    return {
        tickets: Array.from(seen.values()),
        total,
    };
}

export async function getTicketById(id: string): Promise<Ticket | null> {
    const response = await ticketsApi.getById(id);

    if (!response.success || !response.data) {
        console.error('Failed to fetch ticket:', response.error);
        return null;
    }

    return mapApiTicket(response.data.ticket as unknown as Record<string, unknown>);
}

export async function createTicket(ticket: {
    title: string;
    description: string;
    category: string;
    priority?: string;
    submitterName: string;
    submitterEmail: string;
    submitterPhone?: string;
    submitterDepartment?: string;
    receiveUpdates?: boolean;
    assignedToId?: string | number;
}, image?: File, idempotencyKey?: string): Promise<Ticket | null> {
    const response = await ticketsApi.create(ticket, image, idempotencyKey);

    if (!response.success || !response.data) {
        console.error('Failed to create ticket:', response.error);
        return null;
    }

    const data = response.data as { ticket: Record<string, unknown> };
    return mapApiTicket(data.ticket);
}

export interface TicketMutationResult {
    ticket: Ticket | null;
    error?: string;
}

function toTicketMutationResult(
    response: { success: boolean; data?: unknown; error?: string },
    logContext: string,
): TicketMutationResult {
    if (!response.success || !response.data) {
        console.error(`${logContext}:`, response.error);
        return { ticket: null, error: response.error };
    }
    const respData = response.data as { ticket: Record<string, unknown> };
    return { ticket: mapApiTicket(respData.ticket) };
}

export async function updateTicketWithResult(
    id: string,
    data: Partial<Record<string, unknown>>,
): Promise<TicketMutationResult> {
    const response = await ticketsApi.update(id, data as Record<string, unknown>);
    return toTicketMutationResult(response, 'Failed to update ticket');
}

export async function updateTicket(id: string, data: Partial<Record<string, unknown>>): Promise<Ticket | null> {
    const { ticket } = await updateTicketWithResult(id, data);
    return ticket;
}

export async function deleteTicket(id: string): Promise<boolean> {
    const response = await ticketsApi.delete(id);
    return response.success;
}

export async function assignTicketWithResult(
    id: string,
    userId: string | null,
    transferReason?: string,
): Promise<TicketMutationResult> {
    const response = await ticketsApi.assign(id, userId, transferReason);
    return toTicketMutationResult(response, 'Failed to assign ticket');
}

export async function assignTicket(id: string, userId: string | null, transferReason?: string): Promise<Ticket | null> {
    const { ticket } = await assignTicketWithResult(id, userId, transferReason);
    return ticket;
}

export async function updateTicketPriority(id: string, priority: string): Promise<Ticket | null> {
    return updateTicket(id, { priority });
}

export async function updateTicketStatusWithResult(
    id: string,
    status: string,
    resolutionSummary?: string,
    resolvedAt?: string,
    resolutionImage?: File
): Promise<TicketMutationResult> {
    const response = await ticketsApi.updateStatus(id, status, resolutionSummary, resolvedAt, resolutionImage);
    return toTicketMutationResult(response, 'Failed to update ticket status');
}

export async function updateTicketStatus(
    id: string,
    status: string,
    resolutionSummary?: string,
    resolvedAt?: string,
    resolutionImage?: File
): Promise<Ticket | null> {
    const { ticket } = await updateTicketStatusWithResult(id, status, resolutionSummary, resolvedAt, resolutionImage);
    return ticket;
}

export async function addTicketNote(
    id: string,
    content: string,
    isInternal: boolean = false,
    image?: File
): Promise<TicketNote | null> {
    const response = await ticketsApi.addNote(id, content, isInternal, image);

    if (!response.success || !response.data) {
        console.error('Failed to add note:', response.error);
        return null;
    }

    const data = response.data as unknown as { note: Record<string, unknown> };
    return {
        id: data.note.id as number,
        content: data.note.content as string,
        author: data.note.author as string,
        createdAt: new Date(data.note.createdAt as string),
        isInternal: data.note.isInternal as boolean,
        imageUrl: data.note.imageUrl as string | undefined,
    };
}

export async function getTicketStats(personal: boolean = false, days?: number, opts?: { start?: string; end?: string }): Promise<{
    total: number;
    open: number;
    new: number;
    assigned: number;
    resolved: number;
    workedOn: number;
    pending: number;
    sla: {
        breached: number;
        warning: number;
        healthy: number;
    };
    byPriority: Record<string, number>;
    byCategory: Record<string, number>;
    byDepartment: Record<string, number>;
    trend: Array<{
        day: string;
        date?: string;
        created: number;
        resolved: number;
    }>;
    avgResolutionTime: number;
} | null> {
    const response = await ticketsApi.getStats(personal, days, opts);

    if (!response.success || !response.data) {
        console.error('Failed to fetch stats:', response.error);
        return null;
    }

    return response.data.stats as unknown as {
        total: number;
        open: number;
        new: number;
        assigned: number;
        resolved: number;
        workedOn: number;
        pending: number;
        sla: {
            breached: number;
            warning: number;
            healthy: number;
        };
        byPriority: Record<string, number>;
        byCategory: Record<string, number>;
        byDepartment: Record<string, number>;
        trend: Array<{
            day: string;
            date?: string;
            created: number;
            resolved: number;
        }>;
        avgResolutionTime: number;
    };
}

export async function getAgents(): Promise<Agent[]> {
    const response = await usersApi.getAgents();

    if (!response.success || !response.data) {
        console.error('Failed to fetch agents:', response.error);
        return [];
    }

    return response.data.agents;
}

export async function getAllAgentsPerformance(opts?: { start?: string; end?: string }) {
    const response = await usersApi.getAllPerformance(opts);

    if (!response.success || !response.data) {
        console.error('Failed to fetch agent performance:', response.error);
        return [];
    }

    return response.data.performance;
}

