/**
 * route.tsx — Priorities Settings
 *
 * Halaman pengaturan tingkat prioritas ticket dan target SLA.
 * Mendukung operasi CRUD untuk master data priority.
 * 
 * @module settings/priorities
 */

import { useState, useEffect, useRef } from "react";
import { Form, useLoaderData, useActionData, useNavigation } from "react-router";
import type { Route } from "./+types/route";
import { Button } from "~/components/ui/button/button";
import { Input } from "~/components/ui/input/input";
import { Label } from "~/components/ui/label/label";
import { Card, CardContent } from "~/components/ui/card/card";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "~/components/ui/dialog/dialog";
import { Alert, AlertDescription } from "~/components/ui/alert/alert";
import { Plus, Pencil, Trash2, Flag, Circle } from "lucide-react";
import { settingsApi } from "~/services/settings.service";
import { runWithRole } from "~/services/session.service";
import styles from "../style.module.css";
import type { Priority } from "~/services/settings.service";

export async function loader({ request }: Route.LoaderArgs) {
    return runWithRole(request, ["Administrator"], async () => {
        const response = await settingsApi.getPriorities();
        return Response.json({ priorities: response.data?.data || [] });
    });
}

export async function action({ request }: Route.ActionArgs) {
    return runWithRole(request, ["Administrator"], async () => {
        const formData = await request.formData();
        const intent = formData.get("intent");

        if (intent === "create" || intent === "update") {
            const id = formData.get("id") as string;
            const name = ((formData.get("name") as string) || "").trim();
            const slaHours = Number.parseInt((formData.get("slaHours") as string) || "", 10);
            const responseTimeMinutes = Number.parseInt((formData.get("responseTimeMinutes") as string) || "", 10);
            const level = Number.parseInt((formData.get("level") as string) || "", 10);
            const color = ((formData.get("color") as string) || "").trim() || "#3b82f6";
            const description = ((formData.get("description") as string) || "").trim();
            const isActive = formData.get("isActive") === "true";

            if (intent === "update" && !id) {
                return Response.json({ error: "Priority ID is required" }, { status: 400 });
            }
            if (!name) {
                return Response.json({ error: "Name is required" }, { status: 400 });
            }
            if (!Number.isFinite(level) || level < 1) {
                return Response.json({ error: "Level must be a positive integer (>= 1)" }, { status: 400 });
            }
            if (!Number.isFinite(slaHours) || slaHours < 1) {
                return Response.json({ error: "SLA Resolution (Hours) must be >= 1" }, { status: 400 });
            }
            if (!Number.isFinite(responseTimeMinutes) || responseTimeMinutes < 1) {
                return Response.json({ error: "SLA Response (Minutes) must be >= 1" }, { status: 400 });
            }

            const payload = {
                name, slaHours, responseTimeMinutes, level, color, description, isActive,
            };
            const response =
                intent === "create"
                    ? await settingsApi.createPriority(payload)
                    : await settingsApi.updatePriority(id, payload);
            if (!response.success) return Response.json({ error: response.error || "Failed to save priority" }, { status: 400 });
            return Response.json({ success: true }, { status: 200 });
        }

        if (intent === "delete") {
            const id = formData.get("id") as string;
            const response = await settingsApi.deletePriority(id);
            if (!response.success) return Response.json({ error: response.error }, { status: 400 });
            return Response.json({ success: true }, { status: 200 });
        }

        return null;
    });
}

export default function PrioritiesSettings() {
    const { priorities } = useLoaderData() as { priorities: Priority[] };
    const actionData = useActionData() as { error?: string; success?: boolean } | undefined;
    const navigation = useNavigation();
    const [selectedColor, setSelectedColor] = useState("#3b82f6");
    const [isDialogOpen, setIsDialogOpen] = useState(false);
    const [editingPriority, setEditingPriority] = useState<Priority | null>(null);
    const [dialogError, setDialogError] = useState<string | null>(null);
    const modalSubmittingRef = useRef(false);
    const isModalSubmitting = navigation.state === "submitting" && modalSubmittingRef.current;

    useEffect(() => {
        if (navigation.state === "idle" && modalSubmittingRef.current) {
            modalSubmittingRef.current = false;
            if (actionData?.success) {
                setDialogError(null);
                setIsDialogOpen(false);
            } else if (actionData?.error) {
                setDialogError(actionData.error);
            }
        }
    }, [navigation.state, actionData]);

    const openCreateDialog = () => {
        setEditingPriority(null);
        setSelectedColor("#3b82f6");
        setDialogError(null);
        setIsDialogOpen(true);
    };

    const openEditDialog = (priority: Priority) => {
        setEditingPriority(priority);
        setSelectedColor(priority.color || "#3b82f6");
        setDialogError(null);
        setIsDialogOpen(true);
    };

    const safePickerColor = /^#[0-9A-Fa-f]{6}$/.test(selectedColor) ? selectedColor : "#3b82f6";

    return (
        <div>
            <div className={styles.pageHeader}>
                <div className={styles.actionHeader}>
                    <div>
                        <h1 className={styles.pageTitle}>Priorities & SLA</h1>
                        <p className={styles.pageDescription}>Manage priorities and their default Service Level Agreements (SLA).</p>
                    </div>
                    <Button onClick={openCreateDialog} className={styles.headerButton}>
                        <Plus size={16} />
                        Add Priority
                    </Button>
                </div>
            </div>

            {actionData?.error && !isDialogOpen && (
                <Alert variant="destructive" style={{ marginBottom: 16 }}>
                    <AlertDescription>{actionData.error}</AlertDescription>
                </Alert>
            )}

            <Card className={styles.mainCard}>
                <CardContent>
                    {priorities.length === 0 ? (
                        <div style={{ padding: 32, textAlign: 'center', color: 'var(--color-neutral-10)' }}>
                            No priorities found.
                        </div>
                    ) : (
                        <>
                            {/* Desktop Table View */}
                            <div className={styles.desktopTable}>
                                <div className={styles.tableContainer}>
                                    <div className={styles.scrollableArea}>
                                        <table className={styles.dataTable}>
                                            <thead>
                                                <tr>
                                                    <th style={{ width: 50 }}>Lvl</th>
                                                    <th>Name</th>
                                                    <th>SLA (Hours)</th>
                                                    <th>Resp. (Minutes)</th>
                                                    <th>Color</th>
                                                    <th>Status</th>
                                                    <th>Description</th>
                                                    <th>Actions</th>
                                                </tr>
                                            </thead>
                                            <tbody>
                                                {priorities.map((priority) => (
                                                    <tr key={priority.id}>
                                                        <td>{priority.level}</td>
                                                        <td style={{ fontWeight: 600, color: 'white' }}>
                                                            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                                                                <div style={{ 
                                                                    display: 'flex', 
                                                                    alignItems: 'center', 
                                                                    justifyContent: 'center',
                                                                    width: 36, 
                                                                    height: 36, 
                                                                    borderRadius: 10, 
                                                                    background: `${priority.color}20`, 
                                                                    border: `1px solid ${priority.color}40`,
                                                                    boxShadow: `0 0 15px ${priority.color}15`
                                                                }}>
                                                                    <Flag size={18} color={priority.color} fill={`${priority.color}40`} />
                                                                </div>
                                                                {priority.name}
                                                            </div>
                                                        </td>
                                                        <td>
                                                            <span className={styles.badge} style={{ background: 'rgba(59, 130, 246, 0.1)', color: '#93c5fd' }}>
                                                                {priority.slaHours}h
                                                            </span>
                                                        </td>
                                                        <td>
                                                            <span className={styles.badge} style={{ background: 'rgba(29, 78, 216, 0.1)', color: '#c4b5fd' }}>
                                                                {priority.responseTimeMinutes}m
                                                            </span>
                                                        </td>
                                                        <td>
                                                            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                                                                <div style={{
                                                                    width: 24,
                                                                    height: 24,
                                                                    backgroundColor: priority.color,
                                                                    borderRadius: 6,
                                                                    border: '2px solid rgba(255, 255, 255, 0.1)',
                                                                    boxShadow: `0 0 10px ${priority.color}40`
                                                                }} />
                                                                <code className={styles.code} style={{ fontSize: '0.75rem' }}>{(priority.color || '#3b82f6').toUpperCase()}</code>
                                                            </div>
                                                        </td>
                                                        <td>
                                                            <span className={priority.isActive !== false ? styles.statusActive : styles.statusInactive}>
                                                                {priority.isActive !== false ? 'Active' : 'Inactive'}
                                                            </span>
                                                        </td>
                                                        <td>{priority.description || '-'}</td>
                                                        <td>
                                                            <div style={{ display: 'flex', gap: 10 }}>
                                                                <Button 
                                                                    variant="outline" 
                                                                    size="sm" 
                                                                    onClick={() => openEditDialog(priority)}
                                                                    style={{ 
                                                                        borderColor: 'rgba(59, 130, 246, 0.3)',
                                                                        background: 'rgba(59, 130, 246, 0.05)',
                                                                        color: '#93c5fd',
                                                                        padding: '8px'
                                                                    }}
                                                                >
                                                                    <Pencil size={16} />
                                                                </Button>
                                                                <Form method="post" onSubmit={(e) => {
                                                                    if (!confirm('Are you sure you want to delete this priority?')) {
                                                                        e.preventDefault();
                                                                    }
                                                                }}>
                                                                    <input type="hidden" name="intent" value="delete" />
                                                                    <input type="hidden" name="id" value={priority.id} />
                                                                    <Button 
                                                                        variant="outline" 
                                                                        size="sm" 
                                                                        style={{ 
                                                                            borderColor: 'rgba(239, 68, 68, 0.3)',
                                                                            background: 'rgba(239, 68, 68, 0.05)',
                                                                            color: '#f87171',
                                                                            padding: '8px'
                                                                        }}
                                                                    >
                                                                        <Trash2 size={16} />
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

                            {/* Mobile Card List View */}
                            <div className={styles.mobileCardList}>
                                {priorities.map((priority) => (
                                    <div key={priority.id} className={styles.settingCard}>
                                        <div className={styles.settingCardHeader}>
                                            <div className={styles.settingCardTitleGroup}>
                                                <div style={{ 
                                                    display: 'flex', 
                                                    alignItems: 'center', 
                                                    justifyContent: 'center',
                                                    width: 32, 
                                                    height: 32, 
                                                    borderRadius: 8, 
                                                    background: `${priority.color}20`, 
                                                    border: `1px solid ${priority.color}40`,
                                                    flexShrink: 0
                                                }}>
                                                    <Flag size={15} color={priority.color} fill={`${priority.color}40`} />
                                                </div>
                                                <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flexWrap: 'wrap' }}>
                                                    <span className={styles.settingCardTitle}>{priority.name}</span>
                                                    <span style={{ fontSize: '0.72rem', color: '#94a3b8', background: 'rgba(255,255,255,0.06)', padding: '1px 6px', borderRadius: 4 }}>
                                                        Lvl {priority.level}
                                                    </span>
                                                    <span className={priority.isActive !== false ? styles.statusActive : styles.statusInactive} style={{ fontSize: '0.7rem' }}>
                                                        ● {priority.isActive !== false ? 'Active' : 'Inactive'}
                                                    </span>
                                                </div>
                                            </div>
                                            <div className={styles.settingCardActions}>
                                                <button 
                                                    type="button"
                                                    className={styles.settingCardActionBtn}
                                                    onClick={() => openEditDialog(priority)}
                                                    title="Edit priority"
                                                >
                                                    <Pencil size={13} />
                                                </button>
                                                <Form method="post" onSubmit={(e) => {
                                                    if (!confirm('Are you sure you want to delete this priority?')) {
                                                        e.preventDefault();
                                                    }
                                                }}>
                                                    <input type="hidden" name="intent" value="delete" />
                                                    <input type="hidden" name="id" value={priority.id} />
                                                    <button 
                                                        type="submit"
                                                        className={styles.settingCardActionBtnDanger}
                                                        title="Delete priority"
                                                    >
                                                        <Trash2 size={13} />
                                                    </button>
                                                </Form>
                                            </div>
                                        </div>

                                        <div className={styles.settingCardBody}>
                                            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                                                <div style={{
                                                    background: "rgba(59, 130, 246, 0.08)",
                                                    border: "1px solid rgba(59, 130, 246, 0.2)",
                                                    borderRadius: 8,
                                                    padding: "8px 10px",
                                                    display: "flex",
                                                    flexDirection: "column",
                                                    gap: 2
                                                }}>
                                                    <span style={{ fontSize: "0.68rem", color: "#94a3b8", textTransform: "uppercase", fontWeight: 700 }}>
                                                        SLA Target
                                                    </span>
                                                    <span style={{ fontSize: "0.92rem", fontWeight: 700, color: "#93c5fd" }}>
                                                        {priority.slaHours} Jam
                                                    </span>
                                                </div>
                                                <div style={{
                                                    background: "rgba(129, 140, 248, 0.08)",
                                                    border: "1px solid rgba(129, 140, 248, 0.2)",
                                                    borderRadius: 8,
                                                    padding: "8px 10px",
                                                    display: "flex",
                                                    flexDirection: "column",
                                                    gap: 2
                                                }}>
                                                    <span style={{ fontSize: "0.68rem", color: "#94a3b8", textTransform: "uppercase", fontWeight: 700 }}>
                                                        Target Respon
                                                    </span>
                                                    <span style={{ fontSize: "0.92rem", fontWeight: 700, color: "#c4b5fd" }}>
                                                        {priority.responseTimeMinutes} Menit
                                                    </span>
                                                </div>
                                            </div>

                                            {priority.description && (
                                                <p className={styles.settingCardDesc} style={{ margin: "2px 0 0" }}>
                                                    {priority.description}
                                                </p>
                                            )}
                                        </div>
                                    </div>
                                ))}
                            </div>
                        </>
                    )}
                </CardContent>
            </Card>

            <Dialog
                open={isDialogOpen}
                onOpenChange={(open) => {
                    setIsDialogOpen(open);
                    if (!open) {
                        setDialogError(null);
                        modalSubmittingRef.current = false;
                    }
                }}
            >
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>{editingPriority ? 'Edit Priority' : 'Create Priority'}</DialogTitle>
                    </DialogHeader>
                    <Form
                        key={editingPriority?.id || 'new'}
                        method="post"
                        onSubmit={() => {
                            setDialogError(null);
                            modalSubmittingRef.current = true;
                        }}
                    >
                        <input type="hidden" name="intent" value={editingPriority ? "update" : "create"} />
                        {editingPriority && <input type="hidden" name="id" value={editingPriority.id} />}

                    <div className={styles.modalContent}>
                        {dialogError && (
                            <Alert variant="destructive" style={{ marginBottom: 14 }}>
                                <AlertDescription>{dialogError}</AlertDescription>
                            </Alert>
                        )}
                        <div className={styles.formGrid}>
                            <div className="space-y-2">
                                <Label htmlFor="name">Name</Label>
                                <Input id="name" name="name" defaultValue={editingPriority?.name} required />
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="level">Level (1=Critical)</Label>
                                <Input id="level" name="level" type="number" min="1" defaultValue={editingPriority?.level ?? 1} required />
                            </div>

                            <div className="space-y-2">
                                <Label htmlFor="slaHours">SLA Resolution (Hours)</Label>
                                <Input id="slaHours" name="slaHours" type="number" min="1" defaultValue={editingPriority?.slaHours ?? 24} required />
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="responseTimeMinutes">SLA Response (Minutes)</Label>
                                <Input id="responseTimeMinutes" name="responseTimeMinutes" type="number" min="1" defaultValue={editingPriority?.responseTimeMinutes ?? 60} required />
                            </div>
                            
                            <div className={`${styles.formFullWidth} space-y-2`}>
                                <Label htmlFor="color">Color Code (Hex)</Label>
                                <div style={{ display: 'flex', gap: 8 }}>
                                    <Input 
                                        id="color" 
                                        name="color" 
                                        type="color" 
                                        value={safePickerColor} 
                                        onChange={(e) => setSelectedColor(e.target.value)}
                                        style={{ width: 60, padding: 2, height: 40 }} 
                                    />
                                    <Input 
                                        id="colorText" 
                                        value={selectedColor} 
                                        onChange={(e) => setSelectedColor(e.target.value)}
                                        pattern="^#[0-9A-Fa-f]{6}$"
                                        title="Use 6-digit hex color, e.g. #3B82F6"
                                        placeholder="#3B82F6" 
                                    />
                                </div>
                            </div>

                            <div className={`${styles.formFullWidth} space-y-2`}>
                                <Label htmlFor="description">Description</Label>
                                <Input id="description" name="description" defaultValue={editingPriority?.description} />
                            </div>

                            <div className={styles.formFullWidth} style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 8 }}>
                                <input 
                                    type="checkbox" 
                                    id="isActive" 
                                    name="isActive" 
                                    value="true"
                                    defaultChecked={editingPriority ? editingPriority.isActive !== false : true}
                                    style={{ width: 16, height: 16, cursor: 'pointer' }}
                                />
                                <Label htmlFor="isActive" style={{ cursor: 'pointer', margin: 0, fontWeight: 500 }}>Active</Label>
                            </div>
                        </div>
                    </div>

                        <DialogFooter>
                            <Button type="button" variant="outline" disabled={isModalSubmitting} onClick={() => setIsDialogOpen(false)}>Cancel</Button>
                            <Button type="submit" disabled={isModalSubmitting}>
                                {isModalSubmitting ? 'Saving...' : editingPriority ? 'Save Changes' : 'Create'}
                            </Button>
                        </DialogFooter>
                    </Form>
                </DialogContent>
            </Dialog>
        </div>
    );
}
