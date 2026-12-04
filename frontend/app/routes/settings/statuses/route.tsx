/**
 * route.tsx — Statuses Settings
 *
 * Halaman pengaturan status ticket.
 * Mendukung operasi CRUD untuk master data status.
 * 
 * @module settings/statuses
 */

import { useState, useMemo } from "react";
import { Form, useLoaderData, useActionData } from "react-router";
import type { Route } from "./+types/route";
import { Button } from "~/components/ui/button/button";
import { Input } from "~/components/ui/input/input";
import { Label } from "~/components/ui/label/label";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "~/components/ui/card/card";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogTrigger } from "~/components/ui/dialog/dialog";
import { Alert, AlertDescription } from "~/components/ui/alert/alert";
import { Plus, Pencil, Trash2, ClipboardList, Check, Circle } from "lucide-react";
import { settingsApi } from "~/services/settings.service";
import { runWithRole } from "~/services/session.service";
import { sortStatusesByWorkflow, getStatusWorkflowRank, inferFilterGroup } from "~/utils/ticket-ui";
import styles from "../style.module.css";
import type { Status } from "~/services/settings.service";

export async function loader({ request }: Route.LoaderArgs) {
    return runWithRole(request, ["Administrator"], async () => {
        const response = await settingsApi.getStatuses();
        return Response.json({ statuses: response.data?.data || [] });
    });
}

export async function action({ request }: Route.ActionArgs) {
    return runWithRole(request, ["Administrator"], async () => {
        const formData = await request.formData();
        const intent = formData.get("intent");

        if (intent === "create") {
            const name = formData.get("name") as string;
            const color = formData.get("color") as string;
            const order = parseInt(formData.get("order") as string) || 0;
            const isDefault = formData.get("isDefault") === "true";
            const requiresReason = formData.get("requiresReason") === "true";
            const pausesSla = formData.get("pausesSla") === "true";
            const showOnDevboard = formData.get("showOnDevboard") === "true";
            const showOnItHelpdesk = formData.get("showOnItHelpdesk") === "true";
            const filterGroup = formData.get("filterGroup") as string;

            if (!name) return Response.json({ error: "Status name is required" }, { status: 400 });

            const response = await settingsApi.createStatus({ name, color, order, isDefault, requiresReason, pausesSla, showOnDevboard, showOnItHelpdesk, filterGroup: filterGroup || undefined });
            if (!response.success) return { error: response.error };
            return { success: true };
        }

        if (intent === "update") {
            const id = formData.get("id") as string;
            const name = formData.get("name") as string;
            const color = formData.get("color") as string;
            const order = parseInt(formData.get("order") as string) || 0;
            const isDefault = formData.get("isDefault") === "true";
            const requiresReason = formData.get("requiresReason") === "true";
            const pausesSla = formData.get("pausesSla") === "true";
            const showOnDevboard = formData.get("showOnDevboard") === "true";
            const showOnItHelpdesk = formData.get("showOnItHelpdesk") === "true";
            const filterGroup = formData.get("filterGroup") as string;

            if (!id || !name) return Response.json({ error: "ID and Name are required" }, { status: 400 });

            const response = await settingsApi.updateStatus(id, { name, color, order, isDefault, requiresReason, pausesSla, showOnDevboard, showOnItHelpdesk, filterGroup: filterGroup || undefined });
            if (!response.success) return { error: response.error };
            return { success: true };
        }

        if (intent === "updateFilterGroup") {
            const id = formData.get("id") as string;
            const filterGroup = formData.get("filterGroup") as string;
            if (!id) return { error: "ID is required" };
            const response = await settingsApi.updateStatus(id, { filterGroup: filterGroup || undefined });
            if (!response.success) return { error: response.error };
            return { success: true };
        }

        if (intent === "delete") {
            const id = formData.get("id") as string;
            const response = await settingsApi.deleteStatus(id);
            if (!response.success) return Response.json({ error: response.error }, { status: 400 });
            return Response.json({ success: true }, { status: 200 });
        }

        return null;
    });
}

export default function StatusesSettings() {
    const { statuses } = useLoaderData() as { statuses: Status[] };
    const actionData = useActionData() as { error?: string; success?: boolean } | undefined;
    const [isDialogOpen, setIsDialogOpen] = useState(false);
    const [editingStatus, setEditingStatus] = useState<Status | null>(null);

    // Fallback infer group dari nama (menjamin 4 tombol segmented tetap berfungsi
    // walau status dihapus/filterGroup belum diset) — pakai util bersama dgn tickets page
    // Safe variant utk editingStatus (bisa null saat create)
    const inferGroupSafe = (s: Status | null): "new" | "progress" | "done" | "pending" =>
        s ? inferFilterGroup(s.name, s.isDefault) : "progress";

    // ── Settings status table — FIXED workflow order: New → Triaged → Assigned → In Progress → Resolved
    // Independen dan tidak terpengaruh oleh urutan Dev Board kanban (Status.order)
    const sortedStatuses = useMemo(() => {
        return sortStatusesByWorkflow(statuses);
    }, [statuses]);

    const openCreateDialog = () => {
        setEditingStatus(null);
        setIsDialogOpen(true);
    };

    const openEditDialog = (status: Status) => {
        setEditingStatus(status);
        setIsDialogOpen(true);
    };

    return (
        <div>
            <div className={styles.pageHeader}>
                <div className={styles.actionHeader}>
                    <div>
                        <h1 className={styles.pageTitle}>Ticket Statuses</h1>
                        <p className={styles.pageDescription}>Manage the workflow statuses for support tickets.</p>
                    </div>
                    <Button onClick={openCreateDialog}>
                        <Plus size={16} style={{ marginRight: 8 }} />
                        Add Status
                    </Button>
                </div>
            </div>

            {actionData?.error && (
                <Alert variant="destructive" style={{ marginBottom: 16 }}>
                    <AlertDescription>{actionData.error}</AlertDescription>
                </Alert>
            )}

            <Card className={styles.mainCard}>
                <CardContent>
                    {statuses.length === 0 ? (
                        <div style={{ padding: 32, textAlign: 'center', color: 'var(--color-neutral-10)' }}>
                            No statuses found. Create one to get started.
                        </div>
                    ) : (
                        <>
                            <div className={styles.desktopTable}>
                                <div className={styles.tableContainer}>
                                    <div className={styles.scrollableArea}>
                                        <table className={styles.dataTable}>
                                            <thead>
                                                <tr>
                                                    <th>Order</th>
                                                    <th>Status Name</th>
                                                    <th>Color</th>
                                                    <th>Default</th>
                                                    <th>Flags</th>
                                                    <th>Actions</th>
                                                </tr>
                                            </thead>
                                            <tbody>
                                                {sortedStatuses.map((status, index) => (
                                                    <tr key={status.id}>
                                                        <td style={{ width: 60, fontWeight: 600, color: 'var(--color-neutral-9)' }}>
                                                            {index + 1}
                                                        </td>
                                                        <td style={{ fontWeight: 500 }}>
                                                            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                                                                <Circle size={12} fill={status.color} stroke={status.color} />
                                                                {status.name}
                                                            </div>
                                                        </td>
                                                        <td>
                                                            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                                                                <div 
                                                                    style={{ 
                                                                        width: 20, 
                                                                        height: 20, 
                                                                        borderRadius: '50%', 
                                                                        backgroundColor: status.color,
                                                                        border: '1px solid var(--color-neutral-4)' 
                                                                    }} 
                                                                />
                                                                <code style={{ fontSize: '0.8rem' }}>{status.color}</code>
                                                            </div>
                                                        </td>
                                                        <td>
                                                            {status.isDefault ? (
                                                                <span style={{ color: 'var(--color-primary-9)', display: 'flex', alignItems: 'center', gap: 4 }}>
                                                                    <Check size={14} /> Yes
                                                                </span>
                                                            ) : '-'}
                                                        </td>
                                                        <td>
                                                            <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                                                                {status.requiresReason && <span style={{ fontSize: '0.7rem', padding: '2px 6px', background: 'rgba(255,255,255,0.1)', borderRadius: 4 }}>Reason Req.</span>}
                                                                {status.pausesSla && <span style={{ fontSize: '0.7rem', padding: '2px 6px', background: 'rgba(239, 68, 68, 0.2)', color: '#fca5a5', borderRadius: 4 }}>Pauses SLA</span>}
                                                                {status.showOnDevboard && <span style={{ fontSize: '0.7rem', padding: '2px 6px', background: 'rgba(59, 130, 246, 0.2)', color: '#93c5fd', borderRadius: 4 }}>Dev Board</span>}
                                                                {status.showOnItHelpdesk && <span style={{ fontSize: '0.7rem', padding: '2px 6px', background: 'rgba(34, 197, 94, 0.2)', color: '#86efac', borderRadius: 4 }}>IT Helpdesk</span>}
                                                                {!status.requiresReason && !status.pausesSla && !status.showOnDevboard && !status.showOnItHelpdesk && '-'}
                                                            </div>
                                                        </td>
                                                        <td>
                                                            <div style={{ display: 'flex', gap: 8 }}>
                                                                <Button variant="outline" size="sm" onClick={() => openEditDialog(status)}>
                                                                    <Pencil size={14} />
                                                                </Button>
                                                                <Form method="post" onSubmit={(e) => {
                                                                    if (!confirm('Are you sure you want to delete this status?')) {
                                                                        e.preventDefault();
                                                                    }
                                                                }}>
                                                                    <input type="hidden" name="intent" value="delete" />
                                                                    <input type="hidden" name="id" value={status.id} />
                                                                    <Button variant="outline" size="sm" style={{ color: 'var(--color-critical-9)' }}>
                                                                        <Trash2 size={14} />
                                                                    </Button>
                                                                </Form>
                                                            </div>
                                                        </td>
                                                    </tr>
                                                ))}
                                            </tbody>
                                        </table>
                                    </div>
                                </div>
                            </div>

                            {/* Mobile Card View */}
                            <div className={styles.mobileCardList}>
                                {sortedStatuses.map((status, index) => (
                                    <div key={status.id} className={styles.settingCard}>
                                        <div className={styles.settingCardHeader}>
                                            <div className={styles.settingCardTitleGroup}>
                                                <span style={{ 
                                                    fontSize: '0.72rem', 
                                                    fontWeight: 700, 
                                                    color: '#94a3b8',
                                                    background: 'rgba(255,255,255,0.06)',
                                                    padding: '2px 7px',
                                                    borderRadius: '6px',
                                                    flexShrink: 0
                                                }}>
                                                    #{index + 1}
                                                </span>
                                                <div style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
                                                    <Circle size={13} fill={status.color} stroke={status.color} style={{ flexShrink: 0 }} />
                                                    <span className={styles.settingCardTitle}>{status.name}</span>
                                                    {status.isDefault && (
                                                        <span style={{
                                                            fontSize: '0.68rem',
                                                            fontWeight: 700,
                                                            color: '#38bdf8',
                                                            background: 'rgba(56, 189, 248, 0.12)',
                                                            border: '1px solid rgba(56, 189, 248, 0.3)',
                                                            padding: '1px 6px',
                                                            borderRadius: 4
                                                        }}>
                                                            Default
                                                        </span>
                                                    )}
                                                </div>
                                            </div>
                                            <div className={styles.settingCardActions}>
                                                <button 
                                                    type="button"
                                                    className={styles.settingCardActionBtn}
                                                    onClick={() => openEditDialog(status)}
                                                    title="Edit status"
                                                >
                                                    <Pencil size={13} />
                                                </button>
                                                <Form method="post" onSubmit={(e) => {
                                                    if (!confirm('Are you sure you want to delete this status?')) {
                                                        e.preventDefault();
                                                    }
                                                }}>
                                                    <input type="hidden" name="intent" value="delete" />
                                                    <input type="hidden" name="id" value={status.id} />
                                                    <button 
                                                        type="submit"
                                                        className={styles.settingCardActionBtnDanger}
                                                        title="Delete status"
                                                    >
                                                        <Trash2 size={13} />
                                                    </button>
                                                </Form>
                                            </div>
                                        </div>

                                        <div className={styles.settingCardBody}>
                                            <div className={styles.settingCardMetaRow}>
                                                <span className={styles.settingCardMetaLabel}>Color Swatch</span>
                                                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                                                    <div 
                                                        style={{ 
                                                            width: 16, 
                                                            height: 16, 
                                                            borderRadius: '50%', 
                                                            backgroundColor: status.color,
                                                            border: '1px solid rgba(255,255,255,0.3)' 
                                                        }} 
                                                    />
                                                    <code style={{ fontSize: '0.78rem', color: '#93c5fd' }}>{status.color}</code>
                                                </div>
                                            </div>

                                            <div style={{ display: 'flex', flexDirection: 'column', gap: 5, paddingTop: 2 }}>
                                                <span className={styles.settingCardMetaLabel}>Active In</span>
                                                <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                                                    {status.showOnDevboard && <span style={{ fontSize: '0.7rem', padding: '2px 7px', background: 'rgba(59, 130, 246, 0.15)', color: '#93c5fd', borderRadius: 4, border: '1px solid rgba(59, 130, 246, 0.3)' }}>Dev Board</span>}
                                                    {status.showOnItHelpdesk && <span style={{ fontSize: '0.7rem', padding: '2px 7px', background: 'rgba(34, 197, 94, 0.15)', color: '#86efac', borderRadius: 4, border: '1px solid rgba(34, 197, 94, 0.3)' }}>IT Helpdesk</span>}
                                                    {status.pausesSla && <span style={{ fontSize: '0.7rem', padding: '2px 7px', background: 'rgba(239, 68, 68, 0.15)', color: '#fca5a5', borderRadius: 4, border: '1px solid rgba(239, 68, 68, 0.3)' }}>Pauses SLA</span>}
                                                    {status.requiresReason && <span style={{ fontSize: '0.7rem', padding: '2px 7px', background: 'rgba(255,255,255,0.08)', color: '#e2e8f0', borderRadius: 4 }}>Reason Req.</span>}
                                                    {!status.requiresReason && !status.pausesSla && !status.showOnDevboard && !status.showOnItHelpdesk && (
                                                        <span style={{ fontSize: '0.72rem', color: '#64748b' }}>Standard Status</span>
                                                    )}
                                                </div>
                                            </div>
                                        </div>
                                    </div>
                                ))}
                            </div>
                        </>
                    )}
                </CardContent>
            </Card>

            <Dialog open={isDialogOpen} onOpenChange={setIsDialogOpen}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>{editingStatus ? 'Edit Status' : 'Create Status'}</DialogTitle>
                    </DialogHeader>
                    <Form key={editingStatus ? `edit-${editingStatus.id}` : 'create'} method="post" onSubmit={() => setIsDialogOpen(false)}>
                        <input type="hidden" name="intent" value={editingStatus ? "update" : "create"} />
                        {editingStatus && <input type="hidden" name="id" value={editingStatus.id} />}

                    <div className={styles.modalContent}>
                        <div className={styles.formGrid}>
                            <div className={`${styles.formFullWidth} space-y-2`}>
                                <Label htmlFor="name">Status Name</Label>
                                <Input
                                    id="name"
                                    name="name"
                                    defaultValue={editingStatus?.name}
                                    placeholder="e.g. In Progress"
                                    required
                                />
                            </div>
                            
                            <div className="space-y-2">
                                <Label htmlFor="color">Color</Label>
                                <div style={{ display: 'flex', gap: 8 }}>
                                    <Input
                                        id="color"
                                        name="color"
                                        type="color"
                                        defaultValue={editingStatus?.color || "#6B7280"}
                                        style={{ width: 44, padding: 2, height: 40 }}
                                    />
                                    <Input
                                        type="text"
                                        defaultValue={editingStatus?.color || "#6B7280"}
                                        onChange={(e) => {
                                            const colorInput = document.getElementById('color') as HTMLInputElement;
                                            if (colorInput) colorInput.value = e.target.value;
                                        }}
                                        placeholder="#HEXCODE"
                                    />
                                </div>
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="order">Display Order</Label>
                                <Input
                                    id="order"
                                    name="order"
                                    type="number"
                                    defaultValue={editingStatus?.order || 0}
                                    required
                                />
                            </div>

                            {/* ── Segmented filter group untuk status Tickets (New / Progress / Done / Pending).
                                Mode Create mendukung "Auto" (infer dari nama); mode Edit wajib pilih grup eksplisit. */}
                            <div className={styles.formFullWidth} style={{ marginTop: 12 }}>
                                <Label>Masukan status ke filter tombol (segmented filter Tickets):</Label>
                                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 8 }}>
                                    {([
                                        { key: "new", label: "New", color: "#3B82F6" },
                                        { key: "progress", label: "Progress", color: "#F59E0B" },
                                        { key: "done", label: "Done", color: "#10B981" },
                                        { key: "pending", label: "Pending", color: "#A855F7" },
                                    ] as const).map((grp) => (
                                        <label
                                            key={grp.key}
                                            htmlFor={`filterGroup-${grp.key}`}
                                            style={{
                                                flex: 1,
                                                minWidth: 140,
                                                display: 'flex',
                                                alignItems: 'center',
                                                gap: 8,
                                                padding: '10px 12px',
                                                border: '1px solid var(--color-neutral-4)',
                                                borderRadius: 10,
                                                background: 'var(--color-neutral-1)',
                                                cursor: 'pointer',
                                                fontSize: '0.85rem',
                                            }}
                                        >
                                            <input
                                                type="radio"
                                                id={`filterGroup-${grp.key}`}
                                                name="filterGroup"
                                                value={grp.key}
                                                defaultChecked={
                                                    editingStatus
                                                        ? (editingStatus.filterGroup || inferGroupSafe(editingStatus)) === grp.key
                                                        : false
                                                }
                                            />
                                            <span style={{ width: 10, height: 10, borderRadius: '50%', background: grp.color, flexShrink: 0 }} />
                                            {grp.label}
                                        </label>
                                    ))}
                                    {!editingStatus && (
                                        <label
                                            htmlFor="filterGroup-auto"
                                            style={{
                                                flex: 1,
                                                minWidth: 140,
                                                display: 'flex',
                                                alignItems: 'center',
                                                gap: 8,
                                                padding: '10px 12px',
                                                border: '1px solid var(--color-neutral-4)',
                                                borderRadius: 10,
                                                background: 'var(--color-neutral-1)',
                                                cursor: 'pointer',
                                                fontSize: '0.85rem',
                                            }}
                                        >
                                            <input
                                                type="radio"
                                                id="filterGroup-auto"
                                                name="filterGroup"
                                                value=""
                                                defaultChecked
                                            />
                                            <span style={{ fontSize: '0.72rem', color: 'var(--color-neutral-9)', fontStyle: 'italic' }}>Auto</span>
                                        </label>
                                    )}
                                </div>
                            </div>

                            <div className={styles.formFullWidth} style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 8 }}>
                                <input 
                                    type="checkbox" 
                                    id="isDefault" 
                                    name="isDefault" 
                                    value="true"
                                    defaultChecked={editingStatus?.isDefault}
                                />
                                <Label htmlFor="isDefault">Set as default for new tickets</Label>
                            </div>

                            <div className={styles.formFullWidth} style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 8 }}>
                                <input 
                                    type="checkbox" 
                                    id="requiresReason" 
                                    name="requiresReason" 
                                    value="true"
                                    defaultChecked={editingStatus ? editingStatus.requiresReason : true}
                                />
                                <Label htmlFor="requiresReason">Require reason when status changes to this</Label>
                            </div>

                            <div className={styles.formFullWidth} style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 8 }}>
                                <input 
                                    type="checkbox" 
                                    id="pausesSla" 
                                    name="pausesSla" 
                                    value="true"
                                    defaultChecked={editingStatus?.pausesSla}
                                />
                                <Label htmlFor="pausesSla">Pause SLA timer while in this status</Label>
                            </div>

                            <div className={styles.formFullWidth} style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 8 }}>
                                <input
                                    type="checkbox"
                                    id="showOnDevboard"
                                    name="showOnDevboard"
                                    value="true"
                                    defaultChecked={editingStatus?.showOnDevboard}
                                />
                                <Label htmlFor="showOnDevboard">Show on Dev Board</Label>
                            </div>

                            <div className={styles.formFullWidth} style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 8 }}>
                                <input
                                    type="checkbox"
                                    id="showOnItHelpdesk"
                                    name="showOnItHelpdesk"
                                    value="true"
                                    defaultChecked={editingStatus ? editingStatus.showOnItHelpdesk : true}
                                />
                                <Label htmlFor="showOnItHelpdesk">Show on IT Helpdesk</Label>
                            </div>
                        </div>
                    </div>

                        <DialogFooter>
                            <Button type="button" variant="outline" onClick={() => setIsDialogOpen(false)}>Cancel</Button>
                            <Button type="submit">{editingStatus ? 'Save Changes' : 'Create'}</Button>
                        </DialogFooter>
                    </Form>
                </DialogContent>
            </Dialog>
        </div>
    );
}
