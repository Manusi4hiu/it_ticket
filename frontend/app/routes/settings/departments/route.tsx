/**
 * route.tsx — Departments Settings
 *
 * Halaman pengaturan departemen.
 * Mendukung operasi CRUD untuk master data department.
 * 
 * @module settings/departments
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
import { Plus, Pencil, Trash2, Building2 } from "lucide-react";
import { settingsApi } from "~/services/settings.service";
import { runWithRole } from "~/services/session.service";
import styles from "../style.module.css";
import type { Department } from "~/services/settings.service";

export async function loader({ request }: Route.LoaderArgs) {
    return runWithRole(request, ["Administrator"], async () => {
        const response = await settingsApi.getDepartments(1, 5);
        return Response.json({ initialDepartments: response.data?.data || [] });
    });
}

export async function action({ request }: Route.ActionArgs) {
    return runWithRole(request, ["Administrator"], async () => {
        const formData = await request.formData();
        const intent = formData.get("intent");

        if (intent === "create") {
            const name = ((formData.get("name") as string) || "").trim();
            const code = ((formData.get("code") as string) || "").trim();
            const description = ((formData.get("description") as string) || "").trim() || null;
            const isActive = formData.get("isActive") === "true";

            if (!name) return Response.json({ error: "Department name is required" }, { status: 400 });
            if (!code) return Response.json({ error: "Department code prefix is required" }, { status: 400 });

            const response = await settingsApi.createDepartment({ name, code, description, isActive });
            if (!response.success) return Response.json({ error: response.error || "Failed to create department" }, { status: 400 });
            return Response.json({ success: true }, { status: 200 });
        }

        if (intent === "update") {
            const id = formData.get("id") as string;
            const name = ((formData.get("name") as string) || "").trim();
            const code = ((formData.get("code") as string) || "").trim();
            const description = ((formData.get("description") as string) || "").trim() || null;
            const isActive = formData.get("isActive") === "true";

            if (!id || !name) return Response.json({ error: "ID and Name are required" }, { status: 400 });
            if (!code) return Response.json({ error: "Department code prefix is required" }, { status: 400 });

            const response = await settingsApi.updateDepartment(id, { name, code, description, isActive });
            if (!response.success) return Response.json({ error: response.error || "Failed to update department" }, { status: 400 });
            return Response.json({ success: true }, { status: 200 });
        }

        if (intent === "delete") {
            const id = formData.get("id") as string;
            const response = await settingsApi.deleteDepartment(id);
            if (!response.success) return Response.json({ error: response.error }, { status: 400 });
            return Response.json({ success: true }, { status: 200 });
        }

        return null;
    });
}

export default function DepartmentsSettings() {
    const { initialDepartments } = useLoaderData() as { initialDepartments: Department[] };
    const actionData = useActionData() as { error?: string; success?: boolean } | undefined;
    const navigation = useNavigation();
    
    const [displayedDepartments, setDisplayedDepartments] = useState<Department[]>(initialDepartments);
    const [page, setPage] = useState(1);
    const [hasMore, setHasMore] = useState(initialDepartments.length === 5);
    const [loading, setLoading] = useState(false);
    const [isDialogOpen, setIsDialogOpen] = useState(false);
    const [editingDepartment, setEditingDepartment] = useState<Department | null>(null);
    const [dialogError, setDialogError] = useState<string | null>(null);
    const modalSubmittingRef = useRef(false);
    const isModalSubmitting = navigation.state === "submitting" && modalSubmittingRef.current;
    const containerRef = useRef<HTMLDivElement>(null);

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
        setEditingDepartment(null);
        setDialogError(null);
        setIsDialogOpen(true);
    };

    const openEditDialog = (department: Department) => {
        setEditingDepartment(department);
        setDialogError(null);
        setIsDialogOpen(true);
    };

    const loadMore = async () => {
        if (loading || !hasMore) return;
        setLoading(true);
        const nextPage = page + 1;
        const response = await settingsApi.getDepartments(nextPage, 5);
        if (response.success && response.data?.data) {
            const newDeps = response.data.data;
            setDisplayedDepartments(prev => {
                const existingIds = new Set(prev.map(d => d.id));
                const filteredNew = newDeps.filter(d => !existingIds.has(d.id));
                return [...prev, ...filteredNew];
            });
            setPage(nextPage);
            if (newDeps.length < 5) {
                setHasMore(false);
            }
        } else {
            setHasMore(false);
        }
        setLoading(false);
    };

    const handleScroll = (e: React.UIEvent<HTMLDivElement>) => {
        const target = e.currentTarget;
        if (target.scrollHeight - target.scrollTop <= target.clientHeight + 50) {
            loadMore();
        }
    };

    useEffect(() => {
        if (actionData?.success) {
            const reload = async () => {
                setLoading(true);
                const limitToFetch = page * 5;
                const response = await settingsApi.getDepartments(1, limitToFetch);
                if (response.success && response.data?.data) {
                    setDisplayedDepartments(response.data.data);
                    setHasMore(response.data.data.length >= limitToFetch);
                }
                setLoading(false);
            };
            reload();
        }
    }, [actionData]);

    useEffect(() => {
        const container = containerRef.current;
        if (container) {
            if (container.scrollHeight <= container.clientHeight && hasMore && !loading) {
                loadMore();
            }
        }
    }, [displayedDepartments, hasMore, loading]);

    return (
        <div>
            <div className={styles.pageHeader}>
                <div className={styles.actionHeader}>
                    <div>
                        <h1 className={styles.pageTitle}>Departments</h1>
                        <p className={styles.pageDescription}>Manage the departments for ticket submission.</p>
                    </div>
                    <Button onClick={openCreateDialog}>
                        <Plus size={16} style={{ marginRight: 8 }} />
                        Add Department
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
                    {displayedDepartments.length === 0 ? (
                        <div style={{ padding: 32, textAlign: 'center', color: 'var(--color-neutral-10)' }}>
                            No departments found. Create one to get started.
                        </div>
                    ) : (
                        <>
                            {/* Desktop Table View */}
                            <div className={styles.desktopTable}>
                                <div className={styles.tableContainer}>
                                    <div ref={containerRef} className={styles.scrollableArea} onScroll={handleScroll} style={{ maxHeight: '280px' }}>
                                        <table className={styles.dataTable}>
                                            <thead>
                                                <tr>
                                                    <th>Name</th>
                                                    <th>Code (ID Prefix)</th>
                                                    <th>Description</th>
                                                    <th>Status</th>
                                                    <th>Actions</th>
                                                </tr>
                                            </thead>
                                            <tbody>
                                                {displayedDepartments.map((department) => (
                                                    <tr key={department.id}>
                                                        <td style={{ fontWeight: 500 }}>
                                                            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                                                                <Building2 size={14} />
                                                                {department.name}
                                                            </div>
                                                        </td>
                                                        <td>
                                                            <code className={styles.code}>
                                                                {department.code || '-'}
                                                            </code>
                                                        </td>
                                                        <td>{department.description || '-'}</td>
                                                        <td>
                                                            <span className={department.isActive ? styles.statusActive : styles.statusInactive}>
                                                                {department.isActive ? 'Active' : 'Inactive'}
                                                            </span>
                                                        </td>
                                                        <td>
                                                            <div style={{ display: 'flex', gap: 8 }}>
                                                                <Button variant="outline" size="sm" onClick={() => openEditDialog(department)}>
                                                                    <Pencil size={14} />
                                                                </Button>
                                                                <Form method="post" onSubmit={(e) => {
                                                                    if (!confirm('Are you sure you want to delete this department?')) {
                                                                        e.preventDefault();
                                                                    }
                                                                }}>
                                                                    <input type="hidden" name="intent" value="delete" />
                                                                    <input type="hidden" name="id" value={department.id} />
                                                                    <Button variant="outline" size="sm" style={{ color: 'var(--color-critical-9)' }}>
                                                                        <Trash2 size={14} />
                                                                    </Button>
                                                                </Form>
                                                            </div>
                                                        </td>
                                                    </tr>
                                                ))}
                                                {loading && (
                                                    <tr>
                                                        <td colSpan={5} style={{ textAlign: 'center', padding: '16px', color: 'var(--color-neutral-9)' }}>
                                                            Loading more departments...
                                                        </td>
                                                    </tr>
                                                )}
                                            </tbody>
                                        </table>
                                    </div>
                                </div>
                            </div>

                            {/* Mobile Card List View */}
                            <div className={styles.mobileCardList}>
                                {displayedDepartments.map((department) => (
                                    <div key={department.id} className={styles.settingCard}>
                                        <div className={styles.settingCardHeader}>
                                            <div className={styles.settingCardTitleGroup}>
                                                <div style={{
                                                    width: 32,
                                                    height: 32,
                                                    borderRadius: 8,
                                                    background: "rgba(59, 130, 246, 0.12)",
                                                    border: "1px solid rgba(59, 130, 246, 0.25)",
                                                    display: "flex",
                                                    alignItems: "center",
                                                    justifyContent: "center",
                                                    flexShrink: 0,
                                                }}>
                                                    <Building2 size={15} style={{ color: "#60a5fa" }} />
                                                </div>
                                                <div style={{ minWidth: 0, display: "flex", flexDirection: "column", gap: 3 }}>
                                                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                                                        <span className={styles.settingCardTitle}>{department.name}</span>
                                                        {department.code && (
                                                            <code className={styles.code} style={{ fontSize: "0.72rem", padding: "1px 6px" }}>
                                                                {department.code}
                                                            </code>
                                                        )}
                                                    </div>
                                                    <span className={department.isActive ? styles.statusActive : styles.statusInactive} style={{ fontSize: "0.72rem" }}>
                                                        ● {department.isActive ? 'Active' : 'Inactive'}
                                                    </span>
                                                </div>
                                            </div>
                                            <div className={styles.settingCardActions}>
                                                <button
                                                    type="button"
                                                    className={styles.settingCardActionBtn}
                                                    onClick={() => openEditDialog(department)}
                                                    title="Edit department"
                                                >
                                                    <Pencil size={13} />
                                                </button>
                                                <Form method="post" onSubmit={(e) => {
                                                    if (!confirm('Are you sure you want to delete this department?')) {
                                                        e.preventDefault();
                                                    }
                                                }}>
                                                    <input type="hidden" name="intent" value="delete" />
                                                    <input type="hidden" name="id" value={department.id} />
                                                    <button
                                                        type="submit"
                                                        className={styles.settingCardActionBtnDanger}
                                                        title="Delete department"
                                                    >
                                                        <Trash2 size={13} />
                                                    </button>
                                                </Form>
                                            </div>
                                        </div>

                                        {department.description && (
                                            <div className={styles.settingCardBody} style={{ paddingTop: 2 }}>
                                                <p className={styles.settingCardDesc}>
                                                    {department.description}
                                                </p>
                                            </div>
                                        )}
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
                        <DialogTitle>{editingDepartment ? 'Edit Department' : 'Create Department'}</DialogTitle>
                    </DialogHeader>
                    <Form
                        key={editingDepartment ? `edit-${editingDepartment.id}` : 'create'}
                        method="post"
                        onSubmit={(e) => {
                            const formData = new FormData(e.currentTarget);
                            const rawName = ((formData.get("name") as string) || "").trim();
                            const rawCode = ((formData.get("code") as string) || "").trim();
                            if (!rawName) {
                                e.preventDefault();
                                setDialogError("Department name is required");
                                return;
                            }
                            if (!rawCode) {
                                e.preventDefault();
                                setDialogError("Department code prefix is required");
                                return;
                            }
                            setDialogError(null);
                            modalSubmittingRef.current = true;
                        }}
                    >
                        <input type="hidden" name="intent" value={editingDepartment ? "update" : "create"} />
                        {editingDepartment && <input type="hidden" name="id" value={editingDepartment.id} />}

                    <div className={styles.modalContent}>
                        {dialogError && (
                            <Alert variant="destructive" style={{ marginBottom: 14 }}>
                                <AlertDescription>{dialogError}</AlertDescription>
                            </Alert>
                        )}
                        <div className={styles.formGrid}>
                            <div className={`${styles.formFullWidth} space-y-2`}>
                                <Label htmlFor="name">Name *</Label>
                                <Input
                                    id="name"
                                    name="name"
                                    defaultValue={editingDepartment?.name ?? ""}
                                    placeholder="e.g. Information Technology"
                                    required
                                />
                            </div>
                            <div className={`${styles.formFullWidth} space-y-2`}>
                                <Label htmlFor="code">Code (ID Prefix) *</Label>
                                <Input
                                    id="code"
                                    name="code"
                                    defaultValue={editingDepartment?.code ?? ""}
                                    placeholder="e.g. IT"
                                    maxLength={10}
                                    required
                                />
                                <p style={{ fontSize: '0.75rem', color: 'var(--color-neutral-9)' }}>
                                    Required. Used as a prefix for ticket IDs (e.g., IT-001).
                                </p>
                            </div>
                            <div className={`${styles.formFullWidth} space-y-2`}>
                                <Label htmlFor="description">Description (Optional)</Label>
                                <Input
                                    id="description"
                                    name="description"
                                    defaultValue={editingDepartment?.description ?? ""}
                                />
                            </div>
                            <div className={`${styles.formFullWidth}`} style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4 }}>
                                <input
                                    type="checkbox"
                                    id="isActive"
                                    name="isActive"
                                    value="true"
                                    defaultChecked={editingDepartment ? editingDepartment.isActive !== false : true}
                                    style={{ width: 16, height: 16, cursor: 'pointer' }}
                                />
                                <Label htmlFor="isActive" style={{ cursor: 'pointer', margin: 0, fontWeight: 500 }}>
                                    Active Status
                                </Label>
                            </div>
                        </div>
                    </div>

                        <DialogFooter>
                            <Button type="button" variant="outline" onClick={() => setIsDialogOpen(false)} disabled={isModalSubmitting}>Cancel</Button>
                            <Button type="submit" disabled={isModalSubmitting}>
                                {isModalSubmitting ? 'Saving...' : (editingDepartment ? 'Save Changes' : 'Create')}
                            </Button>
                        </DialogFooter>
                    </Form>
                </DialogContent>
            </Dialog>
        </div>
    );
}
