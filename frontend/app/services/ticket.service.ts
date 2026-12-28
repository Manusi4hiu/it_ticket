/**
 * Ticket Service - Using backend API
 *
 * Domain service — converts raw API responses (snake_case, strings) into
 * app-level types (camelCase, Date objects).
 *
 * Types are imported from ~/types/*, NOT defined here.
 */

import { ticketsApi, usersApi, setAuthToken } from './api.service';
import type { Ticket, TicketNote, TicketFeedback, SLAStatus } from '~/types/ticket.types';
import type { Agent } from '~/types/user.types';

// ── Backward-compat re-exports (routes import these from service) ──
export type { Ticket, TicketNote, TicketFeedback, Agent, SLAStatus };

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
        output: apiTicket.output as string | undefined,
        teamId: apiTicket.teamId as number | undefined,
        teamCode: apiTicket.teamCode as string | undefined,
        teamName: apiTicket.teamName as string | undefined,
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
        feedbacks: ((apiTicket.feedbacks as Array<Record<string, unknown>>) || []).map(f => ({
            id: f.id as number,
            ticketId: f.ticketId as number,
            status: f.status as string,
            rating: f.rating as number | undefined,
            comment: f.comment as string | undefined,
            reopenReason: f.reopenReason as string | undefined,
            resolvedAtSnapshot: f.resolvedAtSnapshot ? new Date(f.resolvedAtSnapshot as string) : undefined,
            submittedAt: f.submittedAt ? new Date(f.submittedAt as string) : undefined,
            createdAt: f.createdAt ? new Date(f.createdAt as string) : undefined,
        })),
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
    teamId?: number | string;
}): Promise<{ tickets: Ticket[]; total: number }> {
    const response = await ticketsApi.getAll(filters);

    if (!response.success || !response.data) {
        console.error('Failed to fetch tickets:', response.error);
        return { tickets: [], total: 0 };
    }

    return {
        tickets: response.data.tickets.map((t: any) => mapApiTicket(t as unknown as Record<string, unknown>)),
        total: response.data.total
    };
}

export async function getTicketById(id: string): Promise<Ticket | null> {
    let response = await ticketsApi.getById(id);

    // If request failed due to auth/token issues (e.g. revoked or expired token in SSR), retry as public tracking
    const errStr = (response.error || '').toLowerCase();
    if (!response.success && (errStr.includes('token') || errStr.includes('401') || errStr.includes('unauthorized'))) {
        setAuthToken(null);
        response = await ticketsApi.getById(id);
    }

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
    output?: string | null;
    priority?: string;
    submitterName: string;
    submitterEmail: string;
    submitterPhone?: string;
    submitterDepartment?: string;
    receiveUpdates?: boolean;
    assignedToId?: string | number;
    teamId?: number | string;
    teamCode?: string;
    deadline?: string;
}, image?: File, idempotencyKey?: string): Promise<Ticket | null> {
    const response = await ticketsApi.create(ticket, image, idempotencyKey);

    if (!response.success || !response.data) {
        throw new Error(response.error || 'Gagal membuat ticket.');
    }

    const data = response.data as { ticket: Record<string, unknown> };
    return mapApiTicket(data.ticket);
}

export async function updateTicket(id: string, data: Partial<Record<string, unknown>>): Promise<Ticket | null> {
    const response = await ticketsApi.update(id, data as Record<string, unknown>);

    if (!response.success || !response.data) {
        console.error('Failed to update ticket:', response.error);
        return null;
    }

    const respData = response.data as { ticket: Record<string, unknown> };
    return mapApiTicket(respData.ticket);
}

export async function deleteTicket(id: string): Promise<boolean> {
    const response = await ticketsApi.delete(id);
    return response.success;
}

export async function assignTicket(id: string, userId: string | null, transferReason?: string): Promise<Ticket | null> {
    const response = await ticketsApi.assign(id, userId, transferReason);

    if (!response.success || !response.data) {
        console.error('Failed to assign ticket:', response.error);
        return null;
    }

    const data = response.data as { ticket: Record<string, unknown> };
    return mapApiTicket(data.ticket);
}

export async function updateTicketPriority(id: string, priority: string): Promise<Ticket | null> {
    const response = await ticketsApi.update(id, { priority });

    if (!response.success || !response.data) {
        console.error('Failed to update ticket priority:', response.error);
        return null;
    }

    const data = response.data as { ticket: Record<string, unknown> };
    return mapApiTicket(data.ticket);
}

export async function updateTicketStatus(
    id: string,
    status: string,
    resolutionSummary?: string,
    resolvedAt?: string,
    resolutionImage?: File
): Promise<Ticket | null> {
    const response = await ticketsApi.updateStatus(id, status, resolutionSummary, resolvedAt, resolutionImage);

    if (!response.success || !response.data) {
        console.error('Failed to update ticket status:', response.error);
        return null;
    }

    const data = response.data as { ticket: Record<string, unknown> };
    return mapApiTicket(data.ticket);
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

export async function getTicketStats(personal: boolean = false, days?: number, opts?: { start?: string; end?: string; teamId?: string | number }): Promise<{
    total: number;
    open: number;
    new: number;
    assigned: number;
    resolved: number;
    workedOn: number;
    pending: number;
    badgeCounts?: {
        all: number;
        new: number;
        progress: number;
        done: number;
        pending: number;
    };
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
        badgeCounts?: {
            all: number;
            new: number;
            progress: number;
            done: number;
            pending: number;
        };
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

export async function getBadgeCounts(teamId?: string | number): Promise<{
    all: number; new: number; progress: number; done: number; pending: number;
} | null> {
    const response = await ticketsApi.getBadgeCounts(teamId);
    if (!response.success || !response.data) {
        console.error('Failed to fetch badge counts:', response.error);
        return null;
    }
    return (response.data as { badgeCounts?: { all: number; new: number; progress: number; done: number; pending: number } }).badgeCounts ?? null;
}

export async function getAgents(teamId?: number): Promise<Agent[]> {
    const response = await usersApi.getAgents(teamId);

    if (!response.success || !response.data) {
        console.error('Failed to fetch agents:', response.error);
        return [];
    }

    return response.data.agents;
}

export async function getAllAgentsPerformance(opts?: { start?: string; end?: string; teamId?: string | number }) {
    const response = await usersApi.getAllPerformance(opts);

    if (!response.success || !response.data) {
        console.error('Failed to fetch agent performance:', response.error);
        return [];
    }

    return response.data.performance;
}


// ─────────────────────────────────────────────
// Public submitter feedback (link dari email resolved)
// ─────────────────────────────────────────────

export interface TicketFeedbackInfo {
    ticketCode: string;
    title: string;
    resolutionSummary?: string;
    status: string;
}

export interface TicketFeedbackLookup {
    ok: boolean;
    /** HTTP status dari backend: 404 invalid, 409 used, 410 expired */
    httpStatus?: number;
    error?: string;
    action?: 'satisfied' | 'reopen';
    ticket?: TicketFeedbackInfo;
}

/** Validasi token feedback — read-only, tidak mengubah state apapun. */
export async function getTicketFeedbackInfo(
    ticketCode: string,
    token: string,
    action?: string,
): Promise<TicketFeedbackLookup> {
    const response = await ticketsApi.getFeedback(ticketCode, token, action);
    if (!response.success || !response.data) {
        return { ok: false, httpStatus: response.status, error: response.error };
    }
    const data = response.data;
    return {
        ok: true,
        httpStatus: response.status,
        action: data.action === 'reopen' ? 'reopen' : 'satisfied',
        ticket: data.ticket
            ? {
                ticketCode: data.ticket.ticketCode,
                title: data.ticket.title,
                resolutionSummary: data.ticket.resolutionSummary ?? undefined,
                status: data.ticket.status,
            }
            : undefined,
    };
}

export interface TicketFeedbackSubmitResult {
    ok: boolean;
    httpStatus?: number;
    error?: string;
    message?: string;
}

export async function submitTicketFeedback(
    ticketCode: string,
    payload: {
        token: string;
        action: 'satisfied' | 'reopen';
        rating?: number | null;
        comment?: string;
        reason?: string;
    },
): Promise<TicketFeedbackSubmitResult> {
    const response = await ticketsApi.submitFeedback(ticketCode, payload);
    if (!response.success) {
        return { ok: false, httpStatus: response.status, error: response.error };
    }
    return { ok: true, httpStatus: response.status, message: response.data?.message };
}
