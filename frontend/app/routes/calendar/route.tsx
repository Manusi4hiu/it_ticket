import React, { useState, useEffect, useMemo, useRef } from "react";
import { useLoaderData, useNavigate, useSearchParams } from "react-router";
import type { Route } from "./+types/route";

import {
  Inbox,
  UserCheck,
  Clock,
  CheckCircle,
  Tag,
  Flag,
  User,
  Plus,
  ChevronLeft,
  ChevronRight,
  Search,
  X,
  MessageSquare,
  AlertTriangle,
  Calendar,
  Layers,
  ClipboardList,
  Flame,
  CalendarClock,
  ExternalLink,
  Sparkles,
} from "lucide-react";

import { Button } from "~/components/ui/button/button";

import { Badge } from "~/components/ui/badge/badge";

import { Card, CardContent } from "~/components/ui/card/card";

import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "~/components/ui/dialog/dialog";

import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "~/components/ui/select/select";

import { Textarea } from "~/components/ui/textarea/textarea";

import { Input } from "~/components/ui/input/input";

import { Alert, AlertDescription } from "~/components/ui/alert/alert";

import {
  getTickets,
  getTicketById,
  getAgents,
  assignTicket,
  createTicket,
  updateTicketStatus,
  addTicketNote,
  deleteTicket,
  updateTicket,
  type Ticket,
  type Agent,
} from "~/services/ticket.service";

import { settingsApi, type Category } from "~/services/settings.service";
import { filterCategoriesForTeam, isCocTicket } from "~/utils/ticket-ui";

import { runWithAuth } from "~/services/session.service";

import { ReasonDialog } from "~/routes/ticket.$id/components/ReasonDialog";

import { ResolveDialog } from "~/routes/ticket.$id/components/ResolveDialog";
import { TransferDialog } from "~/routes/ticket.$id/components/TransferDialog";
import { toast } from "~/hooks/use-toast";
import {
  isWorkingDay,
  validateWorkingHoursDateTime,
  getInitialWorkingDateTime,
  getSpecialHoliday,
  toDatetimeLocalString,
} from "~/utils/date";
import { getActiveTeamIdFromRequest, setActiveTeamId, getActiveTeamIdClient } from "~/utils/team-cookie";
import styles from "./style.module.css";

export async function loader({ request }: Route.LoaderArgs) {
  return runWithAuth(request, async (session) => {
  const url = new URL(request.url);
  const teamIdParam = getActiveTeamIdFromRequest(request, url);

  // Fetch tickets, agents, statuses, categories, priorities, teams, holidays (semua master-driven)
  const [ticketsRes, agents, statusesRes, categoriesRes, prioritiesRes, teamsRes, holidaysRes] = await Promise.all([
    getTickets({ per_page: 1000 }),
    getAgents(),
    settingsApi.getStatuses(),
    settingsApi.getCategories(),
    settingsApi.getPriorities(),
    settingsApi.getTeams().catch(() => ({ success: false, data: [] })),
    settingsApi.getHolidays(),
  ]);

  const rawTeams = (Array.isArray((teamsRes as any)?.data?.data) ? (teamsRes as any).data.data : []) as any[];
  const activeTeams = rawTeams.filter((t) => t.isActive !== false);
  const sessionTeams = ((session as any)?.teams || []) as any[];
  const isAdmin = session.userRole === "Administrator";
  const teams =
    isAdmin || sessionTeams.length === 0
      ? activeTeams
      : activeTeams.filter((t) => sessionTeams.some((st) => String(st.id) === String(t.id)));

  return {
    session,
    initialTickets: ticketsRes.tickets,
    agents,
    statuses: (statusesRes.data?.data || []).filter((s: any) => s.showOnItHelpdesk !== false),
    categories: categoriesRes.data?.data || [],
    priorities: (prioritiesRes.data?.data || []).filter((p: any) => p.isActive !== false),
    teams,
    activeTeamId: teamIdParam || session.lastActiveTeamId || null,
    holidays: holidaysRes.data?.data || [],
  };
  });
}

export default function TicketCalendar() {
  const {
    session,
    initialTickets,
    agents,
    statuses,
    categories,
    priorities,
    teams = [],
    activeTeamId,
    holidays = [],
  } = useLoaderData() as typeof loader extends (...args: any[]) => Promise<infer T> ? T : any;
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const urlTeam = searchParams.get("teamId");

  // Tickets state

  const [tickets, setTickets] = useState<Ticket[]>(initialTickets);

  const [searchQuery, setSearchQuery] = useState("");

  // Filters state: default to urlTeam if valid, else activeTeamId if valid, else "all"
  const [selectedTeam, setSelectedTeam] = useState<string>(() => {
    if (urlTeam && urlTeam !== "all" && teams.some((t: any) => String(t.id) === String(urlTeam))) {
      return urlTeam;
    }
    if (activeTeamId && teams.some((t: any) => String(t.id) === String(activeTeamId))) {
      return String(activeTeamId);
    }
    return "all";
  });

  // Sync tickets with incoming loader data
  useEffect(() => {
    setTickets(initialTickets);
  }, [initialTickets]);

  // Sync selectedTeam ONLY when urlTeam query param actually changes
  const prevUrlTeamRef = useRef<string | null>(urlTeam);
  useEffect(() => {
    if (urlTeam === prevUrlTeamRef.current) return;
    prevUrlTeamRef.current = urlTeam;
    const current = urlTeam && urlTeam !== "all" ? urlTeam : "all";
    if (current !== selectedTeam) {
      setSelectedTeam(current);
    }
  }, [urlTeam, selectedTeam]);

  // Sync when another page/header dispatches app-team-changed
  useEffect(() => {
    const handleExternalTeamChange = (e: any) => {
      const newId = e.detail?.teamId;
      if (newId === "all" || !newId) {
        setSelectedTeam("all");
      } else {
        setSelectedTeam(String(newId));
      }
    };
    window.addEventListener("app-team-changed", handleExternalTeamChange);
    return () => window.removeEventListener("app-team-changed", handleExternalTeamChange);
  }, []);

  const handleTeamChange = (val: string) => {
    setSelectedTeam(val);
    setSelectedCategory("all");
    if (val === "all") {
      setActiveTeamId(null);
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("app-team-changed", { detail: { teamId: null } }));
      }
      navigate("/calendar", { replace: true });
    } else {
      setActiveTeamId(val);
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("app-team-changed", { detail: { teamId: val } }));
      }
      navigate(`/calendar?teamId=${val}`, { replace: true });
    }
  };
  const selectedTeamCode = Array.isArray(teams)
    ? teams.find((team: any) => String(team.id) === selectedTeam)?.code
    : undefined;
  const [selectedCategory, setSelectedCategory] = useState("all");

  const visibleCategories = useMemo(
    () => filterCategoriesForTeam(categories as Category[], selectedTeam === "all" ? null : selectedTeam),
    [categories, selectedTeam]
  );

  const [selectedPriority, setSelectedPriority] = useState("all");

  const [selectedStatus, setSelectedStatus] = useState("all");
  const [dateField, setDateField] = useState<"deadline" | "created">("deadline"); // "deadline" (Target Deadline) or "created" (Created Date)

  // Current calendar month view state

  const [currentDate, setCurrentDate] = useState(new Date());

  // Mobile agenda selection state (used on <= 768px compact calendar + agenda panel)

  const [selectedMobileDay, setSelectedMobileDay] = useState<Date>(() => new Date());

  const [mobileAgendaMode, setMobileAgendaMode] = useState<"day" | "month">("day");

  // Ticket Detail Modal State

  const [selectedTicket, setSelectedTicket] = useState<Ticket | null>(null);

  const [isDetailOpen, setIsDetailOpen] = useState(false);

  const [newNoteContent, setNewNoteContent] = useState("");

  const [isNoteInternal, setIsNoteInternal] = useState(true);

  const [isNoteSubmitting, setIsNoteSubmitting] = useState(false);

  // Reason / Resolve dialog state (sinkron dengan settings requiresReason)

  const [showReasonDialog, setShowReasonDialog] = useState(false);

  const [showResolveDialog, setShowResolveDialog] = useState(false);

  // Oper (transfer) tiket yang sudah dipegang staff lain wajib disertai alasan

  const [showTransferDialog, setShowTransferDialog] = useState(false);

  const [transferReason, setTransferReason] = useState("");

  const [transferTarget, setTransferTarget] = useState<{ agentId: string; agentName: string } | null>(null);

  const [pendingStatusUpdate, setPendingStatusUpdate] = useState<{ ticketId: string; targetStatus: string } | null>(
    null,
  );

  const resolveTicketTeamId = useMemo(() => {
    const targetTicket =
      (pendingStatusUpdate
        ? tickets.find((t) => t.id.toString() === pendingStatusUpdate.ticketId)
        : null) || selectedTicket;
    const itTeam = Array.isArray(teams) ? teams.find((t: any) => t.code === "IT") : undefined;
    return targetTicket?.teamId ?? itTeam?.id ?? null;
  }, [pendingStatusUpdate, tickets, selectedTicket, teams]);

  const resolveDialogCategories = useMemo(
    () => filterCategoriesForTeam(categories as Category[], resolveTicketTeamId),
    [categories, resolveTicketTeamId]
  );

  const [statusReason, setStatusReason] = useState("");

  const [resolutionSummary, setResolutionSummary] = useState("");

  const [resolutionError, setResolutionError] = useState("");

  const [resolveDate, setResolveDate] = useState(() => getInitialWorkingDateTime(new Date(), holidays));

  const [resolutionImage, setResolutionImage] = useState<File | null>(null);

  const [resolveCategory, setResolveCategory] = useState("");

  const [resolveCategoryError, setResolveCategoryError] = useState("");

  // Add Dev Task Modal State (Quick task creation)

  const [isAddDialogOpen, setIsAddDialogOpen] = useState(false);

  const [addTaskTitle, setAddTaskTitle] = useState("");

  const [addTaskDesc, setAddTaskDesc] = useState("");

  const [addTaskTeamId, setAddTaskTeamId] = useState<string>(() => {
    if (selectedTeam !== "all") return selectedTeam;
    return Array.isArray(teams) && teams[0]?.id != null ? String(teams[0].id) : "";
  });

  const [addTaskPriority, setAddTaskPriority] = useState("medium");

  const [addTaskCategory, setAddTaskCategory] = useState("");

  const [addTaskDeadline, setAddTaskDeadline] = useState("");

  const [addTaskAssigneeId, setAddTaskAssigneeId] = useState("unassigned");

  const [addTaskError, setAddTaskError] = useState("");

  const [isTaskSubmitting, setIsTaskSubmitting] = useState(false);

  const addTaskTeamObj = useMemo(
    () => (Array.isArray(teams) ? teams.find((t: any) => String(t.id) === String(addTaskTeamId)) : undefined),
    [teams, addTaskTeamId]
  );

  const isAddTaskCoc = String(addTaskTeamObj?.code || "").toUpperCase() === "COC";

  const addTaskCategories = useMemo(() => {
    const scoped = filterCategoriesForTeam(categories as Category[], addTaskTeamId || null);
    if (isAddTaskCoc) {
      return scoped.filter((c) => String(c.name || "").trim().toLowerCase() !== "development");
    }
    return scoped;
  }, [categories, addTaskTeamId, isAddTaskCoc]);

  const addTaskAgents = useMemo(() => {
    const activeAgents = (agents as Agent[]).filter((a) => a.isActive !== false);
    if (!addTaskTeamId) return activeAgents;
    return activeAgents.filter(
      (a) => !Array.isArray(a.teams) || a.teams.length === 0 || a.teams.some((t) => String(t.id) === String(addTaskTeamId))
    );
  }, [agents, addTaskTeamId]);

  useEffect(() => {
    if (!isAddDialogOpen) return;
    if (selectedTeam !== "all") {
      setAddTaskTeamId(selectedTeam);
    } else if (!addTaskTeamId && Array.isArray(teams) && teams[0]?.id != null) {
      setAddTaskTeamId(String(teams[0].id));
    }
    setAddTaskError("");
  }, [isAddDialogOpen, selectedTeam, teams]);

  useEffect(() => {
    if (addTaskCategories.length === 0) {
      if (addTaskCategory !== "") setAddTaskCategory("");
      return;
    }
    if (!addTaskCategories.some((c) => c.name === addTaskCategory)) {
      setAddTaskCategory(addTaskCategories[0].name);
    }
  }, [addTaskCategories, addTaskCategory]);

  useEffect(() => {
    if (addTaskAssigneeId !== "unassigned" && !addTaskAgents.some((a) => String(a.id) === addTaskAssigneeId)) {
      setAddTaskAssigneeId("unassigned");
    }
  }, [addTaskAgents, addTaskAssigneeId]);

  // Priority quick-add mengikuti master aktif ("medium" bila ada, else opsi aktif pertama)

  const resolvedAddPriority = useMemo(() => {
    const list = (priorities as any[]) || [];

    if (list.some((p: any) => String(p.name).toLowerCase() === addTaskPriority.toLowerCase())) return addTaskPriority;

    return list[0] ? String(list[0].name).toLowerCase() : "medium";
  }, [priorities, addTaskPriority]);

  // Calendar calculations

  const year = currentDate.getFullYear();

  const month = currentDate.getMonth();

  const monthNames = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",

    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
  ];

  const syncMobileDayToMonth = (targetYear: number, targetMonth: number) => {
    const today = new Date();
    if (today.getFullYear() === targetYear && today.getMonth() === targetMonth) {
      setSelectedMobileDay(today);
    } else {
      setSelectedMobileDay(new Date(targetYear, targetMonth, 1));
    }
  };

  const handlePrevMonth = () => {
    const next = new Date(year, month - 1, 1);
    setCurrentDate(next);
    syncMobileDayToMonth(next.getFullYear(), next.getMonth());
  };

  const handleNextMonth = () => {
    const next = new Date(year, month + 1, 1);
    setCurrentDate(next);
    syncMobileDayToMonth(next.getFullYear(), next.getMonth());
  };

  const handleToday = () => {
    const today = new Date();
    setCurrentDate(today);
    setSelectedMobileDay(today);
    setMobileAgendaMode("day");
  };

  const handleSelectMobileDay = (date: Date) => {
    setSelectedMobileDay(date);
    setMobileAgendaMode("day");
    if (date.getFullYear() !== year || date.getMonth() !== month) {
      setCurrentDate(new Date(date.getFullYear(), date.getMonth(), 1));
    }
  };

  // Build grid of 42 cells (6 rows * 7 columns) for the calendar

  const calendarDays = useMemo(() => {
    const firstDayIndex = new Date(year, month, 1).getDay(); // 0 = Sunday

    const totalDays = new Date(year, month + 1, 0).getDate();

    const prevMonthDays = new Date(year, month, 0).getDate();

    const days: { date: Date; isCurrentMonth: boolean }[] = [];

    // Prev month days

    for (let i = firstDayIndex - 1; i >= 0; i--) {
      days.push({
        date: new Date(year, month - 1, prevMonthDays - i),

        isCurrentMonth: false,
      });
    }

    // Current month days

    for (let i = 1; i <= totalDays; i++) {
      days.push({
        date: new Date(year, month, i),

        isCurrentMonth: true,
      });
    }

    // Next month days to fill 42 cells

    const remaining = 42 - days.length;

    for (let i = 1; i <= remaining; i++) {
      days.push({
        date: new Date(year, month + 1, i),

        isCurrentMonth: false,
      });
    }

    return days;
  }, [year, month]);

  // Filtered tickets

  const filteredTickets = useMemo(() => {
    return tickets.filter((t) => {
      // Team filter
      if (selectedTeam !== "all" && String(t.teamId) !== selectedTeam) return false;

      // Search text filter

      const matchesSearch =
        searchQuery.trim() === "" ||
        searchQuery
          .toLowerCase()
          .split(/\s+/)
          .map((tok) => tok.replace(/^#+/, ""))
          .filter(Boolean)
          .every(
            (q) =>
              (t.title || "").toLowerCase().includes(q) ||
              (t.description || "").toLowerCase().includes(q) ||
              (t.ticketCode ? t.ticketCode.toLowerCase().includes(q) : false) ||
              (t.submitterName || "").toLowerCase().includes(q) ||
              (t.category || "").toLowerCase().includes(q) ||
              (t.assignedTo || "").toLowerCase().includes(q) ||
              (t.submitterDepartment || "").toLowerCase().includes(q)
          );

      // Category filter

      const matchesCategory = selectedCategory === "all" || t.category === selectedCategory;

      // Priority filter

      const matchesPriority = selectedPriority === "all" || t.priority.toLowerCase() === selectedPriority.toLowerCase();

      // Status filter

      const matchesStatus = selectedStatus === "all" || t.status.toLowerCase() === selectedStatus.toLowerCase();

      return matchesSearch && matchesCategory && matchesPriority && matchesStatus;
    });
  }, [tickets, selectedTeam, searchQuery, selectedCategory, selectedPriority, selectedStatus]);

  // Map tickets to calendar days and sort chronologically by deadline/created time

  const ticketsByDay = useMemo(() => {
    const map: Record<string, Ticket[]> = {};

    filteredTickets.forEach((ticket) => {
      const isDesign =
        ticket.teamCode === "COC";

      // Di mode deadline: gunakan slaDeadline.
      // Tiket IT tanpa deadline tidak boleh ditampilkan di kalender target deadline.
      // Di mode created: gunakan createdAt.
      const dateToCompare = dateField === "deadline" ? ticket.slaDeadline : ticket.createdAt;

      if (!dateToCompare) return;

      const dateObj = new Date(dateToCompare);
      if (isNaN(dateObj.getTime())) return;

      // Aturan bisnis: Jika melihat SLA Target Deadline, tanggal akhir pekan (Sabtu/Minggu)
      // dan hari libur nasional harus kosong untuk tiket IT (tidak boleh ada deadline IT di hari libur).
      if (dateField === "deadline") {
        if (!isDesign) {
          const dayOfWeek = dateObj.getDay();
          if (dayOfWeek === 0 || dayOfWeek === 6) {
            return;
          }
          if (!isWorkingDay(dateObj, holidays)) {
            return;
          }
        }
      }

      const key = `${dateObj.getFullYear()}-${dateObj.getMonth()}-${dateObj.getDate()}`;

      if (!map[key]) {
        map[key] = [];
      }

      map[key].push(ticket);
    });

    // Urutkan tiket di tiap tanggal secara kronologis berdasarkan jam deadline
    Object.keys(map).forEach((k) => {
      map[k].sort((a, b) => {
        const strA = dateField === "deadline" ? a.slaDeadline : a.createdAt;
        const strB = dateField === "deadline" ? b.slaDeadline : b.createdAt;
        const timeA = strA ? new Date(strA).getTime() : 0;
        const timeB = strB ? new Date(strB).getTime() : 0;
        return timeA - timeB;
      });
    });

    return map;
  }, [filteredTickets, dateField, holidays]);

  // Ringkasan beban kerja dan target rilis bulanan (untuk visualisasi hari padat vs longgar)
  const monthSummary = useMemo(() => {
    const inMonth = filteredTickets.filter((t) => {
      const isDesign = t.teamCode === "COC";
      const d = dateField === "deadline" ? t.slaDeadline : t.createdAt;
      if (!d) return false;
      const dt = new Date(d);
      if (isNaN(dt.getTime())) return false;
      if (dateField === "deadline" && !isDesign) {
        const dayOfWeek = dt.getDay();
        if (dayOfWeek === 0 || dayOfWeek === 6) return false;
        if (!isWorkingDay(dt, holidays)) return false;
      }
      return dt.getFullYear() === year && dt.getMonth() === month;
    });

    const total = inMonth.length;

    const now = Date.now();

    const overdue = inMonth.filter((t) => {
      const isDone = ["resolved", "closed", "completed"].includes((t.status || "").toLowerCase());

      if (isDone) return false;

      return t.slaDeadline && new Date(t.slaDeadline).getTime() < now;
    }).length;

    const dueSoon = inMonth.filter((t) => {
      const isDone = ["resolved", "closed", "completed"].includes((t.status || "").toLowerCase());

      if (isDone || !t.slaDeadline) return false;

      const diff = new Date(t.slaDeadline).getTime() - now;

      return diff > 0 && diff <= 24 * 60 * 60 * 1000;
    }).length;

    const completed = inMonth.filter((t) =>
      ["resolved", "closed", "completed"].includes((t.status || "").toLowerCase()),
    ).length;

    // Hitung hari dengan beban penanganan tiket terpadat

    const dayCounts: Record<number, number> = {};

    inMonth.forEach((t) => {
      const d = dateField === "deadline" ? t.slaDeadline : t.createdAt;

      if (!d) return;

      const dayNum = new Date(d).getDate();

      dayCounts[dayNum] = (dayCounts[dayNum] || 0) + 1;
    });

    let peakDayNum: number | null = null;

    let peakCount = 0;

    Object.entries(dayCounts).forEach(([dayStr, c]) => {
      if (c > peakCount) {
        peakCount = c;

        peakDayNum = parseInt(dayStr, 10);
      }
    });

    return {
      total,

      overdue,

      dueSoon,

      completed,

      peakDayNum,

      peakCount,
    };
  }, [filteredTickets, dateField, year, month, holidays]);

  // Helper to check if a day is today

  const isToday = (date: Date) => {
    const today = new Date();

    return (
      date.getDate() === today.getDate() &&
      date.getMonth() === today.getMonth() &&
      date.getFullYear() === today.getFullYear()
    );
  };

  const isSameDay = (a: Date, b: Date) =>
    a.getDate() === b.getDate() && a.getMonth() === b.getMonth() && a.getFullYear() === b.getFullYear();

  const selectedDayKey = `${selectedMobileDay.getFullYear()}-${selectedMobileDay.getMonth()}-${selectedMobileDay.getDate()}`;
  const selectedDayTickets = ticketsByDay[selectedDayKey] || [];
  const selectedDayHoliday = getSpecialHoliday(selectedMobileDay, holidays);

  const monthAgendaTickets = useMemo(() => {
    const list: { date: Date; ticket: Ticket }[] = [];
    filteredTickets.forEach((t) => {
      const d = dateField === "deadline" ? t.slaDeadline : t.createdAt;
      if (!d) return;
      const dt = new Date(d);
      if (isNaN(dt.getTime())) return;
      if (dateField === "deadline") {
        const dow = dt.getDay();
        if (dow === 0 || dow === 6 || !isWorkingDay(dt, holidays)) return;
      }
      if (dt.getFullYear() === year && dt.getMonth() === month) {
        list.push({ date: dt, ticket: t });
      }
    });
    list.sort((a, b) => a.date.getTime() - b.date.getTime());
    return list;
  }, [filteredTickets, dateField, year, month, holidays]);

  // Helper to color priorities — warna diambil dari master, fallback ke peta lama

  const getPriorityColor = (priority: string) => {
    const p = (priority || "").toLowerCase();

    const master = (priorities as any[]).find((m: any) => String(m.name).toLowerCase() === p);

    if (master?.color) return master.color;

    if (p === "critical" || p === "urgent") return "#EF4444";

    if (p === "high") return "#F59E0B";

    if (p === "medium") return "#3B82F6";

    return "#10B981";
  };

  // Helper to color statuses

  const getStatusColor = (statusName: string) => {
    const status = statuses.find((s: any) => s.name.toLowerCase() === statusName.toLowerCase());

    return status?.color || "#6B7280";
  };

  // Handle open ticket details

  const handleOpenDetail = async (ticket: Ticket) => {
    setSelectedTicket(ticket);

    setIsDetailOpen(true);

    setNewNoteContent("");

    try {
      const detailed = await getTicketById(ticket.id.toString());

      if (detailed) {
        setSelectedTicket(detailed);

        setTickets((prev) => prev.map((t) => (t.id === detailed.id ? detailed : t)));
      }
    } catch {
      // fallback to list data
    }
  };

  const handleUpdateStatusDirect = async (ticketId: string, targetStatus: string, reason?: string) => {
    try {
      let updated: Ticket | null = null;

      if (reason) {
        updated = await updateTicket(ticketId, { status: targetStatus, reason } as any);

        if (!updated) updated = await updateTicketStatus(ticketId, targetStatus);
      } else {
        updated = await updateTicketStatus(ticketId, targetStatus);
      }

      if (updated) {
        setTickets((prev) => prev.map((t) => (t.id.toString() === ticketId ? updated! : t)));

        if (selectedTicket && selectedTicket.id.toString() === ticketId) setSelectedTicket(updated);
      }
    } catch (err) {
      console.error("Failed to update status:", err);
    }
  };

  const handleResolveDirect = async (ticketId: string, summary: string, dateStr: string, image: File | null, nextCategory?: string) => {
    try {
      const updated = await updateTicketStatus(
        ticketId,
        "Resolved",
        summary,
        new Date(dateStr).toISOString(),
        image || undefined,
      );

      if (updated) {
        let finalTicket = updated;
        if (nextCategory && nextCategory !== updated.category) {
          const catUpdated = await updateTicket(ticketId, { category: nextCategory });
          if (catUpdated) finalTicket = catUpdated;
        }
        setTickets((prev) => prev.map((t) => (t.id.toString() === ticketId ? finalTicket : t)));

        if (selectedTicket && selectedTicket.id.toString() === ticketId) setSelectedTicket(finalTicket);
      }
    } catch (err) {
      console.error("Failed to resolve:", err);
    }
  };

  // Handle change assignee inside detail modal

  const runAssign = async (agentId: string | null, reason?: string): Promise<boolean> => {
    if (!selectedTicket) return false;

    try {
      const updated = await assignTicket(selectedTicket.id.toString(), agentId, reason);

      if (updated) {
        setTickets((prev) => prev.map((t) => (t.id === selectedTicket.id ? updated : t)));

        setSelectedTicket(updated);

        return true;
      }
    } catch (err) {
      console.error("Failed to assign ticket:", err);
    }

    toast({
      title: "Gagal mengubah assignee",
      description: "Perubahan assignee ditolak server. Muat ulang halaman lalu coba lagi.",
      variant: "destructive",
    });

    return false;
  };

  const handleAssignChange = async (agentIdStr: string) => {
    if (!selectedTicket) return;

    // Tiket yang sudah pernah diambil tidak boleh dikembalikan ke pool unassigned

    if (agentIdStr === "unassigned") {
      if (selectedTicket.assignedToId) {
        toast({
          title: "Tidak bisa melepas assignee",
          description: "Tiket yang sudah diambil tidak bisa dikembalikan ke Unassigned. Gunakan oper ke staff lain dengan alasan.",
          variant: "destructive",
        });
      }

      return;
    }

    const holderId = selectedTicket.assignedToId ? String(selectedTicket.assignedToId) : null;

    // Oper ke staff lain (tiket sudah dipegang) → wajib isi alasan lewat dialog

    if (holderId && holderId !== agentIdStr) {
      const agent = (agents as Agent[]).find((a) => String(a.id) === agentIdStr);

      setTransferTarget({ agentId: agentIdStr, agentName: agent?.name || "staff lain" });

      setTransferReason("");

      setShowTransferDialog(true);

      return;
    }

    // Pengambilan pertama (unassigned → staff) tidak perlu alasan

    await runAssign(agentIdStr);
  };

  const handleSubmitTransfer = async () => {
    if (!transferTarget) return;

    if (!transferReason.trim()) {
      toast({
        title: "Alasan wajib diisi",
        description: "Jelaskan mengapa tiket ini dioper ke staff lain.",
        variant: "destructive",
      });

      return;
    }

    const ok = await runAssign(transferTarget.agentId, transferReason.trim());

    if (ok) {
      setShowTransferDialog(false);

      setTransferTarget(null);

      setTransferReason("");
    }
  };

  // Handle status change inside detail modal — sync with settings requiresReason

  const handleStatusChange = async (statusName: string) => {
    if (!selectedTicket) return;

    const targetStatus = statusName;

    const ticketId = selectedTicket.id.toString();

    const isResolvingWithoutSummary =
      (targetStatus.toLowerCase() === "resolved" || targetStatus.toLowerCase() === "closed") &&
      !selectedTicket.resolutionSummary;

    const targetTicket =
      tickets.find((t) => String(t.id) === String(ticketId)) || selectedTicket;

    if (isResolvingWithoutSummary) {
      setPendingStatusUpdate({ ticketId, targetStatus });
      setResolveCategory("");
      setResolveCategoryError("");

      setResolveDate(
        isCocTicket(targetTicket)
          ? toDatetimeLocalString(new Date())
          : getInitialWorkingDateTime(new Date(), holidays)
      );

      setShowResolveDialog(true);

      return;
    }

    const targetMaster = statuses.find((s: any) => s.name.toLowerCase() === targetStatus.toLowerCase());

    if (targetMaster?.requiresReason) {
      setPendingStatusUpdate({ ticketId, targetStatus });

      setStatusReason("");

      setShowReasonDialog(true);

      return;
    }

    await handleUpdateStatusDirect(ticketId, targetStatus);
  };

  const pendingResolveTicket = useMemo(() => {
    if (pendingStatusUpdate) {
      return (
        tickets.find((t) => String(t.id) === String(pendingStatusUpdate.ticketId)) ||
        selectedTicket
      );
    }
    return selectedTicket;
  }, [pendingStatusUpdate, tickets, selectedTicket]);

  const handleSubmitResolution = async () => {
    if (!pendingStatusUpdate) return;

    setResolutionError("");

    setResolveCategoryError("");

    if (!resolveDate) {
      setResolutionError("Waktu penyelesaian wajib diisi.");

      return;
    }

    const isCocTarget = isCocTicket(pendingResolveTicket);
    const val = validateWorkingHoursDateTime(resolveDate, holidays, isCocTarget);

    if (!val.valid) {
      setResolutionError(
        val.error ||
          (isCocTarget
            ? "Waktu penyelesaian tidak boleh di masa depan."
            : "Waktu penyelesaian di luar jam kerja operasional.")
      );

      return;
    }

    if (!resolutionSummary || !resolutionSummary.trim()) {
      setResolutionError("Ringkasan solusi penanganan wajib diisi.");

      return;
    }

    await handleResolveDirect(
      pendingStatusUpdate.ticketId,

      resolutionSummary,

      resolveDate,

      resolutionImage,

      resolveCategory,
    );

    setShowResolveDialog(false);

    setPendingStatusUpdate(null);

    setResolutionSummary("");

    setResolutionImage(null);

    setResolveCategory("");
  };

  // Handle add note

  const handleAddNote = async (e: React.FormEvent) => {
    e.preventDefault();

    if (!selectedTicket || !newNoteContent.trim()) return;

    setIsNoteSubmitting(true);

    try {
      const note = await addTicketNote(selectedTicket.id.toString(), newNoteContent, isNoteInternal);

      if (note) {
        const updatedTicket: Ticket = {
          ...selectedTicket,

          notes: [...(selectedTicket.notes || []), note],
        };

        setSelectedTicket(updatedTicket);

        setTickets((prev) => prev.map((t) => (t.id === updatedTicket.id ? updatedTicket : t)));

        setNewNoteContent("");
      }
    } catch (err) {
      console.error("Failed to add note:", err);
    } finally {
      setIsNoteSubmitting(false);
    }
  };

  // Handle Quick Add Task

  const handleQuickAddTask = async (e: React.FormEvent) => {
    e.preventDefault();
    setAddTaskError("");

    if (!addTaskTitle.trim() || !addTaskDesc.trim()) {
      setAddTaskError("Judul dan deskripsi wajib diisi.");
      return;
    }

    if (!addTaskCategory) {
      setAddTaskError("Kategori wajib dipilih.");
      return;
    }

    let deadlineIso: string | undefined = undefined;
    if (isAddTaskCoc) {
      if (!addTaskDeadline.trim()) {
        setAddTaskError("Target Deadline (WIB) wajib diisi untuk tiket CORCOM.");
        return;
      }
      const parsedDl = new Date(`${addTaskDeadline}:00+07:00`);
      if (isNaN(parsedDl.getTime())) {
        setAddTaskError("Format Target Deadline tidak valid.");
        return;
      }
      if (parsedDl.getTime() < Date.now() - 60_000) {
        setAddTaskError("Target Deadline tidak boleh di masa lalu.");
        return;
      }
      deadlineIso = parsedDl.toISOString();
    }

    setIsTaskSubmitting(true);

    try {
      const newTicket = await createTicket({
        title: addTaskTitle.trim(),
        description: addTaskDesc.trim(),
        priority: resolvedAddPriority,
        category: addTaskCategory,
        submitterName: session?.userName || "Staff",
        submitterEmail: session?.userEmail || "staff@internal.corp",
        assignedToId: addTaskAssigneeId === "unassigned" ? undefined : addTaskAssigneeId,
        teamId: addTaskTeamId || undefined,
        teamCode: addTaskTeamObj?.code || undefined,
        deadline: deadlineIso,
      });

      if (newTicket) {
        setTickets((prev) => [newTicket, ...prev]);

        setIsAddDialogOpen(false);

        setAddTaskTitle("");

        setAddTaskDesc("");

        setAddTaskPriority("medium");

        setAddTaskDeadline("");

        setAddTaskAssigneeId("unassigned");

        setAddTaskError("");
      }
    } catch (err: any) {
      console.error("Failed to add task:", err);
      setAddTaskError(err?.message || "Gagal membuat task/tiket.");
    } finally {
      setIsTaskSubmitting(false);
    }
  };

  // Date formatting helpers

  const formatDate = (date: Date | undefined) => {
    if (!date) return "-";

    return new Intl.DateTimeFormat("en-GB", {
      day: "2-digit",

      month: "short",

      year: "numeric",

      hour: "2-digit",

      minute: "2-digit",
    }).format(new Date(date));
  };

  const formatSelectedAgendaDate = (date: Date) =>
    new Intl.DateTimeFormat("id-ID", {
      weekday: "long",
      day: "numeric",
      month: "long",
      year: "numeric",
    }).format(date);

  const renderTicketCard = (t: Ticket, dateBadge?: string) => {
    const isDone = ["resolved", "closed", "completed"].includes((t.status || "").toLowerCase());
    const isOverdue = t.slaDeadline && new Date(t.slaDeadline).getTime() < Date.now() && !isDone;
    const isDueToday = t.slaDeadline && isToday(new Date(t.slaDeadline)) && !isDone;
    const targetDateStr = dateField === "deadline" ? t.slaDeadline : t.createdAt;
    const timeStr = targetDateStr
      ? new Date(targetDateStr).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" })
      : null;

    return (
      <div
        key={`${dateBadge || "cell"}-${t.id}`}
        className={`${styles.ticketItem} ${dateBadge !== undefined ? styles.agendaTicketItem : ""}`}
        style={{ borderLeftColor: getPriorityColor(t.priority) }}
        onClick={(e) => {
          e.stopPropagation();
          handleOpenDetail(t);
        }}
        title={`${t.ticketCode || t.id}: ${t.title} (${t.status})`}
      >
        <div className={styles.ticketCardHeader}>
          <div style={{ display: "inline-flex", alignItems: "center", gap: 4, flexWrap: "wrap" }}>
            {dateBadge && <span className={styles.agendaDateChip}>{dateBadge}</span>}
            {timeStr ? (
              <span className={styles.ticketTime}>
                <Clock size={10} />
                {timeStr}
              </span>
            ) : (
              <span style={{ fontSize: "0.65rem", color: "rgba(255,255,255,0.45)" }}>
                {t.ticketCode || `#${t.id}`}
              </span>
            )}
          </div>

          {isDone ? (
            <span className={styles.badgeDone}>✓ Selesai</span>
          ) : isOverdue ? (
            <span className={styles.badgeOverdue}>⚠️ Overdue</span>
          ) : isDueToday ? (
            <span className={styles.badgeDueToday}>🎯 Hari Ini</span>
          ) : null}
        </div>

        <span className={styles.ticketTitleText}>
          {t.ticketCode ? `[${t.ticketCode}] ` : ""}
          {t.title}
        </span>

        <div className={styles.ticketFooter}>
          <span className={styles.ticketAssignee}>
            <User size={10} />
            {t.assignedTo || "Unassigned"}
          </span>

          <span style={{ opacity: 0.6 }}>{t.category}</span>
        </div>
      </div>
    );
  };

  return (
    <div className={styles.container}>
      {/* Banner / Title Header */}

      <div className={styles.banner}>
        <div>
          <h2 className={styles.bannerTitle}>
            <CalendarClock size={22} className={styles.bannerIcon} />
            {selectedTeamCode === "COC"
              ? "Kalender Jadwal Rilis & Deadline Graphic Design"
              : selectedTeamCode === "IT"
                ? "Kalender Jadwal SLA IT Helpdesk"
                : "Kalender Jadwal & Deadline (Semua Tim)"}
          </h2>

          <p className={styles.bannerSubtitle}>
            {selectedTeamCode === "COC"
              ? "Pantau jadwal rilis desain dan beban kerja kreatif secara visual berdasarkan Target Deadline"
              : selectedTeamCode === "IT"
                ? "Pantau jadwal SLA penanganan tiket IT helpdesk secara visual"
                : "Pantau seluruh jadwal kerja, target deadline desain, dan SLA helpdesk dari seluruh tim"}
          </p>
        </div>

        <Button
          onClick={() => setIsAddDialogOpen(true)}
          className={`${styles.createTaskBtn} flex items-center gap-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg`}
        >
          <Plus size={16} />
          Create Task
        </Button>
      </div>

      {/* Monthly Workload & SLA Summary Bar */}

      <div className={styles.summaryGrid}>
        <div className={styles.summaryCard}>
          <div className={styles.summaryIconBox} style={{ background: "rgba(59, 130, 246, 0.2)", color: "#60a5fa" }}>
            <CalendarClock size={22} />
          </div>
          <div className={styles.summaryContent}>
            <span className={styles.summaryLabel}>
              {dateField === "deadline" ? "Target Rilis Bulan Ini" : "Tiket Dibuat Bulan Ini"}
            </span>
            <span className={styles.summaryValue}>{monthSummary.total}</span>
            <span className={styles.summarySubtext}>
              {monthNames[month]} {year} •{" "}
              {selectedTeamCode === "COC" ? "Tim Graphic Design" : selectedTeamCode === "IT" ? "Tim IT" : "Semua Tim"}
            </span>
          </div>
        </div>

        <div className={styles.summaryCard}>
          <div
            className={styles.summaryIconBox}
            style={{
              background: monthSummary.peakCount >= 5 ? "rgba(239, 68, 68, 0.2)" : "rgba(245, 158, 11, 0.2)",
              color: monthSummary.peakCount >= 5 ? "#f87171" : "#fbbf24",
            }}
          >
            <Flame size={22} />
          </div>

          <div className={styles.summaryContent}>
            <span className={styles.summaryLabel}>Hari Paling Padat</span>

            <span className={styles.summaryValue}>
              {monthSummary.peakCount > 0 ? `Tgl ${monthSummary.peakDayNum}` : "-"}
            </span>

            <span className={styles.summarySubtext}>
              {monthSummary.peakCount > 0
                ? `${monthSummary.peakCount} tiket (${monthSummary.peakCount >= 5 ? "🔥 Padat" : monthSummary.peakCount >= 3 ? "⚡ Sedang" : "🌱 Longgar"})`
                : "Tidak ada jadwal tiket"}
            </span>
          </div>
        </div>

        <div className={styles.summaryCard}>
          <div className={styles.summaryIconBox} style={{ background: "rgba(245, 158, 11, 0.2)", color: "#f59e0b" }}>
            <Clock size={22} />
          </div>

          <div className={styles.summaryContent}>
            <span className={styles.summaryLabel}>Mendekati Deadline (&lt; 24j)</span>

            <span className={styles.summaryValue}>{monthSummary.dueSoon}</span>

            <span className={styles.summarySubtext}>Perlu diprioritaskan penyelesaiannya</span>
          </div>
        </div>

        <div className={styles.summaryCard}>
          <div className={styles.summaryIconBox} style={{ background: "rgba(239, 68, 68, 0.2)", color: "#ef4444" }}>
            <AlertTriangle size={22} />
          </div>
          <div className={styles.summaryContent}>
            <span className={styles.summaryLabel}>Lewat Deadline (Overdue)</span>
            <span className={styles.summaryValue} style={{ color: monthSummary.overdue > 0 ? "#f87171" : "#ffffff" }}>
              {monthSummary.overdue}
            </span>
            <span className={styles.summarySubtext}>
              {monthSummary.overdue > 0 ? "⚠️ Melebihi target deadline pembuat" : "Semua deadline terkendali"}
            </span>
          </div>
        </div>
      </div>

      {/* Workload / Density Legend Bar */}

      <div className={styles.legendBar}>
        <div className={styles.legendItems}>
          <span className={styles.legendLabel}>
            <Layers size={14} />
            Indikator Beban Kerja Harian:
          </span>

          <span className={`${styles.legendPill} ${styles.legendPillLonggar}`}>🌱 Longgar (1-2 tiket)</span>

          <span className={`${styles.legendPill} ${styles.legendPillSedang}`}>⚡ Sedang (3-4 tiket)</span>

          <span className={`${styles.legendPill} ${styles.legendPillPadat}`}>🔥 Padat (≥5 tiket)</span>
        </div>

        <div
          style={{
            fontSize: "0.72rem",
            color: "rgba(255,255,255,0.45)",
            display: "flex",
            alignItems: "center",
            gap: 4,
          }}
        >
          <span>
            Mode:{" "}
            <strong>
              {dateField === "deadline" ? "Berdasarkan Target Waktu Deadline" : "Berdasarkan Waktu Tiket Dibuat"}
            </strong>
          </span>
        </div>
      </div>

      <div className={styles.contentArea}>
        {/* Controls / Filter Bar */}

        <div className={styles.filterBar}>
          <div className={styles.filtersGroup}>
            {/* Search Input */}

            <div className={styles.searchWrapper}>
              <Search className={styles.searchIcon} size={15} />

              <Input
                placeholder="Search tickets..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape" && searchQuery) {
                    e.preventDefault();
                    setSearchQuery("");
                  }
                }}
                className={styles.searchInput}
              />

              {searchQuery && (
                <button
                  type="button"
                  className={styles.searchClearBtn}
                  onClick={() => setSearchQuery("")}
                  title="Clear search"
                  aria-label="Clear search"
                >
                  <X size={14} />
                </button>
              )}
            </div>

            {/* 3 Dropdown Filters (Category, Priority, Status) */}

            <div className={styles.filterDropdownsRow}>
              <Select value={selectedTeam} onValueChange={handleTeamChange}>
                <SelectTrigger className={styles.selectTriggerCompact}><SelectValue placeholder="Semua Tim" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">Semua Tim</SelectItem>
                  {teams.map((team: any) => <SelectItem key={team.id} value={String(team.id)}>{team.name}</SelectItem>)}
                </SelectContent>
              </Select>
              {/* Category Select */}

              <Select value={selectedCategory} onValueChange={setSelectedCategory}>
                <SelectTrigger className={styles.selectTriggerCompact}>
                  <SelectValue placeholder="Category" />
                </SelectTrigger>

                <SelectContent
                  style={{ background: "#1e1b4b", border: "1px solid rgba(255,255,255,0.2)", color: "#fff" }}
                >
                  <SelectItem value="all">All Categories</SelectItem>

                  {visibleCategories.map((c: any) => (
                    <SelectItem key={c.id} value={c.name}>
                      {c.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

              {/* Priority Select */}

              <Select value={selectedPriority} onValueChange={setSelectedPriority}>
                <SelectTrigger className={styles.selectTriggerCompact}>
                  <SelectValue placeholder="Priority" />
                </SelectTrigger>

                <SelectContent
                  style={{ background: "#1e1b4b", border: "1px solid rgba(255,255,255,0.2)", color: "#fff" }}
                >
                  <SelectItem value="all">All Priorities</SelectItem>

                  {(priorities as any[]).map((p: any) => (
                    <SelectItem key={p.id} value={p.name}>
                      {p.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

              {/* Status Select */}

              <Select value={selectedStatus} onValueChange={setSelectedStatus}>
                <SelectTrigger className={styles.selectTriggerCompact}>
                  <SelectValue placeholder="Status" />
                </SelectTrigger>

                <SelectContent
                  style={{ background: "#1e1b4b", border: "1px solid rgba(255,255,255,0.2)", color: "#fff" }}
                >
                  <SelectItem value="all">All Statuses</SelectItem>

                  {statuses.map((s: any) => (
                    <SelectItem key={s.id} value={s.name}>
                      {s.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Toggle between SLA deadline and Created date */}

            <div className={styles.dateFieldToggle}>
              <button
                type="button"
                className={`${styles.toggleBtn} ${dateField === "deadline" ? styles.toggleBtnActive : ""}`}
                onClick={() => setDateField("deadline")}
                title="Tampilkan berdasarkan Target Deadline penyelesaian desain / SLA"
              >
                🎯 Target Deadline
              </button>

              <button
                type="button"
                className={`${styles.toggleBtn} ${dateField === "created" ? styles.toggleBtnActive : ""}`}
                onClick={() => setDateField("created")}
                title="Tampilkan berdasarkan tanggal pembuatan tiket"
              >
                📅 Tanggal Dibuat
              </button>
            </div>
          </div>

          {/* Calendar Month Navigation */}

          <div className={styles.calendarNav}>
            <button onClick={handlePrevMonth} className={styles.navBtn} title="Previous Month" aria-label="Bulan sebelumnya">
              <ChevronLeft size={16} />
            </button>

            <span className={styles.currentMonthText}>
              {monthNames[month]} {year}
            </span>

            <button onClick={handleNextMonth} className={styles.navBtn} title="Next Month">
              <ChevronRight size={16} />
            </button>

            <button onClick={handleToday} className={styles.todayBtn} title="Hari ini">
              Today
            </button>
          </div>
        </div>

        {filteredTickets.length === 0 && (
          <div
            role="status"
            aria-live="polite"
            style={{
              display: "flex",
              alignItems: "center",
              gap: "0.75rem",
              padding: "1rem 1.25rem",
              marginBottom: "1rem",
              borderRadius: "0.75rem",
              background: "rgba(148, 163, 184, 0.08)",
              border: "1px dashed rgba(148, 163, 184, 0.35)",
              color: "#cbd5e1",
            }}
          >
            <Inbox size={20} aria-hidden="true" />
            <span>Tidak ada ticket yang cocok dengan filter ini. Ubah filter atau buat ticket baru.</span>
          </div>
        )}

        {/* Calendar Grid wrapper */}

        <div className={styles.calendarWrapper}>
          <div className={styles.daysHeader}>
            <div className={`${styles.dayName} ${styles.dayNameWeekend}`}>Sun</div>

            <div className={styles.dayName}>Mon</div>

            <div className={styles.dayName}>Tue</div>

            <div className={styles.dayName}>Wed</div>

            <div className={styles.dayName}>Thu</div>

            <div className={styles.dayName}>Fri</div>

            <div className={`${styles.dayName} ${styles.dayNameWeekend}`}>Sat</div>
          </div>

          <div className={styles.daysGrid}>
            {calendarDays.map((day, idx) => {
              const dayKey = `${day.date.getFullYear()}-${day.date.getMonth()}-${day.date.getDate()}`;

              const dayTickets = ticketsByDay[dayKey] || [];

              const isCurr = day.isCurrentMonth;

              const isTodayCell = isToday(day.date);
              const count = dayTickets.length;
              const specialHoliday = getSpecialHoliday(day.date, holidays);
              const isWeekend = day.date.getDay() === 0 || day.date.getDay() === 6;
              const isNonWorking = isWeekend || !!specialHoliday;

              const densityClass =
                count >= 5
                  ? styles.dayCellPadat
                  : count >= 3
                    ? styles.dayCellSedang
                    : count >= 1
                      ? styles.dayCellLonggar
                      : "";

              const isSelectedMobile = isSameDay(day.date, selectedMobileDay);

              return (
                <div
                  key={idx}
                  onClick={() => handleSelectMobileDay(day.date)}
                  className={`${styles.dayCell} ${!isCurr ? styles.dayCellOutside : ""} ${isTodayCell ? styles.dayCellToday : ""} ${isSelectedMobile ? styles.dayCellSelected : ""} ${specialHoliday ? styles.dayCellSpecialHoliday : ""} ${densityClass}`}
                >
                  <div className={styles.cellHeader}>
                    <span
                      className={`${styles.dayNumber} ${specialHoliday || isWeekend ? styles.dayNumberHoliday : ""}`}
                    >
                      {day.date.getDate()}
                    </span>

                    {count >= 5 ? (
                      <span className={styles.densityBadgePadat} title="Beban Padat: ≥5 tiket">
                        🔥 Padat ({count})
                      </span>
                    ) : count >= 3 ? (
                      <span className={styles.densityBadgeSedang} title="Beban Sedang: 3-4 tiket">
                        ⚡ Sedang ({count})
                      </span>
                    ) : count >= 1 ? (
                      <span className={styles.densityBadgeLonggar} title="Beban Longgar: 1-2 tiket">
                        🌱 {count} Tiket
                      </span>
                    ) : null}
                  </div>

                  {/* Mobile compact indicators inside 7-col date cell */}
                  <div className={styles.mobileDayIndicators}>
                    {specialHoliday && <span className={styles.mobileHolidayDot} title={specialHoliday.name} />}
                    {count > 0 && (
                      <span
                        className={`${styles.mobileCountPill} ${
                          count >= 5
                            ? styles.mobileCountPadat
                            : count >= 3
                              ? styles.mobileCountSedang
                              : styles.mobileCountLonggar
                        }`}
                      >
                        {count}
                      </span>
                    )}
                  </div>

                  {specialHoliday && (
                    <div
                      className={styles.holidayBanner}
                      title={`${specialHoliday.name} (Hari Libur Nasional / Cuti Bersama)`}
                    >
                      <span className={styles.holidayBannerDot} />

                      <span className={styles.holidayBannerText}>{specialHoliday.name}</span>
                    </div>
                  )}

                  <div className={styles.cellTickets}>
                    {dayTickets.map((t) => renderTicketCard(t))}
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Mobile Agenda Panel (replaces cramped 7-col card lists on <= 768px) */}
        <div className={styles.mobileAgendaSection}>
          <div className={styles.mobileAgendaHeader}>
            <div className={styles.mobileAgendaTitleWrap}>
              <span className={styles.mobileAgendaEyebrow}>
                {mobileAgendaMode === "day" ? "Agenda Tanggal Dipilih" : `Agenda ${monthNames[month]} ${year}`}
              </span>
              <h3 className={styles.mobileAgendaTitle}>
                {mobileAgendaMode === "day"
                  ? formatSelectedAgendaDate(selectedMobileDay)
                  : `${monthAgendaTickets.length} Tiket Terjadwal`}
              </h3>
              {mobileAgendaMode === "day" && selectedDayHoliday && (
                <div className={styles.mobileAgendaHolidayBadge}>
                  <span className={styles.holidayBannerDot} />
                  <span>{selectedDayHoliday.name}</span>
                </div>
              )}
            </div>

            <div className={styles.mobileAgendaModeToggle}>
              <button
                type="button"
                className={`${styles.mobileAgendaModeBtn} ${mobileAgendaMode === "day" ? styles.toggleBtnActive : ""}`}
                onClick={() => setMobileAgendaMode("day")}
              >
                Tanggal ({selectedDayTickets.length})
              </button>
              <button
                type="button"
                className={`${styles.mobileAgendaModeBtn} ${mobileAgendaMode === "month" ? styles.toggleBtnActive : ""}`}
                onClick={() => setMobileAgendaMode("month")}
              >
                Bulan ({monthAgendaTickets.length})
              </button>
            </div>
          </div>

          <div className={styles.mobileAgendaList}>
            {mobileAgendaMode === "day" ? (
              selectedDayTickets.length > 0 ? (
                selectedDayTickets.map((t) => renderTicketCard(t, ""))
              ) : (
                <div className={styles.mobileAgendaEmpty}>
                  <Calendar size={24} style={{ opacity: 0.35 }} />
                  <span>Tidak ada tiket terjadwal pada tanggal ini.</span>
                </div>
              )
            ) : monthAgendaTickets.length > 0 ? (
              monthAgendaTickets.map(({ date, ticket }) =>
                renderTicketCard(
                  ticket,
                  new Intl.DateTimeFormat("id-ID", { day: "2-digit", month: "short" }).format(date),
                ),
              )
            ) : (
              <div className={styles.mobileAgendaEmpty}>
                <Calendar size={24} style={{ opacity: 0.35 }} />
                <span>Tidak ada tiket terjadwal pada bulan ini.</span>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Ticket Details Dialog */}

      <Dialog open={isDetailOpen} onOpenChange={setIsDetailOpen}>
        <DialogContent className={styles.modalContent}>
          {selectedTicket && (
            <>
              <DialogHeader className={styles.modalHeader}>
                <div className={styles.modalHeaderMeta}>
                  <span className={styles.modalTicketCode}>
                    {selectedTicket.ticketCode || `Ticket #${selectedTicket.id}`}
                  </span>

                  <Badge
                    style={{
                      backgroundColor: getStatusColor(selectedTicket.status),
                      color: "#fff",
                      border: "none",
                      padding: "3px 10px",
                      fontSize: "0.75rem",
                      borderRadius: 6,
                    }}
                  >
                    {selectedTicket.status}
                  </Badge>

                  <Badge
                    style={{
                      backgroundColor: getPriorityColor(selectedTicket.priority),
                      color: "#fff",
                      border: "none",
                      padding: "3px 10px",
                      fontSize: "0.75rem",
                      borderRadius: 6,
                      textTransform: "capitalize",
                    }}
                  >
                    {selectedTicket.priority} Priority
                  </Badge>

                  <span className={styles.modalDivider}>•</span>

                  <span className={styles.modalCategory}>{selectedTicket.category}</span>
                </div>

                <DialogTitle className={styles.modalTitle}>{selectedTicket.title}</DialogTitle>
              </DialogHeader>

              <div className={styles.modalGrid}>
                {/* Left Side: Description & Notes */}

                <div className={styles.modalLeft}>
                  <div className={styles.modalSection}>
                    <h4 className={styles.sectionTitle}>Description</h4>

                    <div className={styles.ticketDescBox}>
                      {selectedTicket.description || (
                        <span style={{ opacity: 0.5, fontStyle: "italic" }}>No description provided.</span>
                      )}
                    </div>
                  </div>

                  {/* Notes & Activity List */}

                  <div className={styles.notesSection}>
                    <h4 className={styles.sectionTitle} style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <MessageSquare size={13} />
                      Activity & Notes ({selectedTicket.notes?.length || 0})
                    </h4>

                    <div className={styles.notesList}>
                      {selectedTicket.notes && selectedTicket.notes.length > 0 ? (
                        selectedTicket.notes.map((note) => (
                          <div
                            key={note.id}
                            className={`${styles.noteItem} ${note.isInternal ? styles.noteInternal : ""}`}
                          >
                            <div className={styles.noteHeader}>
                              <span className={styles.noteAuthor}>
                                {note.author || (note as any).authorName || "Staff"}
                              </span>

                              <span className={styles.noteDate}>
                                {formatDate(note.createdAt ? new Date(note.createdAt) : undefined)}
                              </span>
                            </div>

                            <div className={styles.noteContent} dangerouslySetInnerHTML={{ __html: note.content }} />
                          </div>
                        ))
                      ) : (
                        <p className="text-xs text-slate-500 italic py-2">No notes or activities yet.</p>
                      )}
                    </div>

                    {/* Add Quick Note Form */}

                    <form onSubmit={handleAddNote} className={styles.noteForm}>
                      <Input
                        placeholder="Add a quick note or update..."
                        value={newNoteContent}
                        onChange={(e) => setNewNoteContent(e.target.value)}
                        className={styles.noteInput}
                      />

                      <div className={styles.noteOptions}>
                        <label className={styles.internalCheckboxLabel}>
                          <input
                            type="checkbox"
                            checked={isNoteInternal}
                            onChange={(e) => setIsNoteInternal(e.target.checked)}
                          />

                          <span>Internal note (staff only)</span>
                        </label>

                        <Button
                          type="submit"
                          disabled={isNoteSubmitting || !newNoteContent.trim()}
                          size="sm"
                          className={styles.postNoteBtn}
                        >
                          Post Note
                        </Button>
                      </div>
                    </form>
                  </div>
                </div>

                {/* Right Side: Meta Details & Actions */}

                <div className={styles.modalRight}>
                  <div className={styles.infoRow}>
                    <span className={styles.sectionTitle}>Status</span>

                    <select
                      className={styles.prioritySelect}
                      value={selectedTicket.status}
                      onChange={(e) => handleStatusChange(e.target.value)}
                    >
                      {statuses.map((s: any) => (
                        <option key={s.id} value={s.name} className={styles.selectOption}>
                          {s.name}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className={styles.infoRow}>
                    <span className={styles.sectionTitle}>Assignee</span>

                    <select
                      className={styles.prioritySelect}
                      value={selectedTicket.assignedToId ? selectedTicket.assignedToId.toString() : "unassigned"}
                      onChange={(e) => handleAssignChange(e.target.value)}
                    >
                      {!selectedTicket.assignedToId && (
                        <option value="unassigned" className={styles.selectOption}>
                          Unassigned
                        </option>
                      )}

                      {agents.map((agent: Agent) => (
                        <option key={agent.id} value={agent.id.toString()} className={styles.selectOption}>
                          {agent.name}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className={styles.infoRow}>
                    <span className={styles.sectionTitle}>Priority</span>

                    <span className={styles.infoVal} style={{ textTransform: "uppercase", letterSpacing: "0.5px" }}>
                      {selectedTicket.priority}
                    </span>
                  </div>

                  <div className={styles.infoRow}>
                    <span className={styles.sectionTitle}>Submitter</span>

                    <span className={styles.infoVal}>{selectedTicket.submitterName}</span>

                    {selectedTicket.submitterEmail && (
                      <span className={styles.infoSubVal}>{selectedTicket.submitterEmail}</span>
                    )}
                  </div>

                  <div className={styles.infoRow}>
                    <span className={styles.sectionTitle}>Target SLA Deadline</span>

                    <span
                      className={styles.infoVal}
                      style={{ color: selectedTicket.slaDeadline ? "#60a5fa" : undefined }}
                    >
                      {selectedTicket.slaDeadline ? formatDate(new Date(selectedTicket.slaDeadline)) : "-"}
                    </span>
                  </div>

                  <div className={styles.infoRow}>
                    <span className={styles.sectionTitle}>Created At</span>

                    <span className={styles.infoVal}>{formatDate(new Date(selectedTicket.createdAt))}</span>
                  </div>

                  <button
                    type="button"
                    onClick={() => navigate(`/ticket/${selectedTicket.ticketCode || selectedTicket.id}`)}
                    className={styles.openTicketBtn}
                  >
                    <span>Open Full Ticket View</span>

                    <ExternalLink size={14} />
                  </button>
                </div>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>

      {/* Transfer Dialog — alasan oper wajib saat mengganti assignee tiket yang sudah dipegang */}

      <TransferDialog
        open={showTransferDialog}
        onOpenChange={(open) => {
          setShowTransferDialog(open);

          if (!open) {
            setTransferTarget(null);

            setTransferReason("");
          }
        }}
        reason={transferReason}
        onReasonChange={setTransferReason}
        onSubmit={handleSubmitTransfer}
        fromName={selectedTicket?.assignedTo || "-"}
        toName={transferTarget?.agentName || "-"}
        ticketCode={selectedTicket?.ticketCode}
      />

      {/* Reason Dialog for Status Updates that require reason */}

      <ReasonDialog
        open={showReasonDialog}
        onOpenChange={(open) => {
          setShowReasonDialog(open);

          if (!open) setPendingStatusUpdate(null);
        }}
        targetStatus={pendingStatusUpdate?.targetStatus || ""}
        reason={statusReason}
        onReasonChange={setStatusReason}
        onSubmit={async () => {
          if (!pendingStatusUpdate || !statusReason.trim()) return;

          await handleUpdateStatusDirect(pendingStatusUpdate.ticketId, pendingStatusUpdate.targetStatus, statusReason);

          setShowReasonDialog(false);

          setPendingStatusUpdate(null);

          setStatusReason("");
        }}
      />

      {/* Resolve Dialog for Resolution Summary & Business Hours Validation */}

      <ResolveDialog
        open={showResolveDialog}
        onOpenChange={(open) => {
          setShowResolveDialog(open);

          if (!open) {
            setResolutionSummary("");

            setResolutionImage(null);

            setPendingStatusUpdate(null);

            setResolutionError("");

            setResolveCategory("");

            setResolveCategoryError("");
          }
        }}
        categories={resolveDialogCategories}
        resolveCategory={resolveCategory}
        onResolveCategoryChange={setResolveCategory}
        resolveCategoryError={resolveCategoryError}
        resolveDate={resolveDate}
        onResolveDateChange={setResolveDate}
        resolutionSummary={resolutionSummary}
        onSummaryChange={setResolutionSummary}
        resolutionError={resolutionError}
        resolutionImage={resolutionImage}
        onResolutionImageChange={setResolutionImage}
        holidays={holidays}
        allowAnyTime={isCocTicket(pendingResolveTicket)}
        onSubmit={handleSubmitResolution}
      />

      {/* Add Dev Task Dialog */}

      <Dialog open={isAddDialogOpen} onOpenChange={setIsAddDialogOpen}>
        <DialogContent className="w-[calc(100vw-24px)] max-w-md max-h-[90dvh] overflow-y-auto bg-slate-900 text-white border border-slate-700 rounded-xl p-4 sm:p-6">
          <DialogHeader>
            <DialogTitle className="text-lg font-bold text-white flex items-center gap-2">
              <Plus size={18} />
              Create Task / Ticket
            </DialogTitle>
          </DialogHeader>

          <form onSubmit={handleQuickAddTask} style={{ marginTop: 12 }}>
            {addTaskError && (
              <Alert variant="destructive" className="mb-3 bg-red-950/60 border-red-700/60 text-red-200">
                <AlertDescription>{addTaskError}</AlertDescription>
              </Alert>
            )}

            {Array.isArray(teams) && teams.length > 0 && (
              <div className={styles.formGroup}>
                <span className={styles.formLabel}>Team</span>

                <select
                  className={styles.prioritySelect}
                  value={addTaskTeamId}
                  onChange={(e) => setAddTaskTeamId(e.target.value)}
                  disabled={teams.length <= 1}
                >
                  {teams.map((t: any) => (
                    <option key={t.id} value={String(t.id)} className={styles.selectOption}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div className={styles.formGroup}>
              <span className={styles.formLabel}>Title</span>

              <Input
                placeholder="What needs to be done?"
                value={addTaskTitle}
                onChange={(e) => setAddTaskTitle(e.target.value)}
                required
                className="bg-slate-950 text-white border-slate-800 rounded-lg text-sm"
              />
            </div>

            <div className={styles.formGroup}>
              <span className={styles.formLabel}>Description</span>

              <Textarea
                placeholder="Details of the ticket..."
                value={addTaskDesc}
                onChange={(e) => setAddTaskDesc(e.target.value)}
                required
                className="bg-slate-950 text-white border-slate-800 rounded-lg text-sm min-h-24"
              />
            </div>

            {isAddTaskCoc && (
              <div className={styles.formGroup}>
                <span className={styles.formLabel}>Target Deadline (WIB) *</span>

                <Input
                  type="datetime-local"
                  value={addTaskDeadline}
                  onChange={(e) => setAddTaskDeadline(e.target.value)}
                  required
                  className="bg-slate-950 text-white border-slate-800 rounded-lg text-sm"
                />
              </div>
            )}

            <div className={styles.formGroup}>
              <span className={styles.formLabel}>Category</span>

              <select
                className={styles.prioritySelect}
                value={addTaskCategory}
                onChange={(e) => setAddTaskCategory(e.target.value)}
                required
              >
                {addTaskCategories.length === 0 ? (
                  <option value="" disabled className={styles.selectOption}>
                    Tidak ada kategori aktif untuk tim ini
                  </option>
                ) : (
                  addTaskCategories.map((c: any) => (
                    <option key={c.id} value={c.name} className={styles.selectOption}>
                      {c.name}
                    </option>
                  ))
                )}
              </select>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 sm:gap-4">
              <div className={styles.formGroup}>
                <span className={styles.formLabel}>Priority</span>

                <select
                  className={styles.prioritySelect}
                  value={resolvedAddPriority}
                  onChange={(e) => setAddTaskPriority(e.target.value)}
                >
                  {(priorities as any[]).map((p: any) => (
                    <option key={p.id} value={p.name.toLowerCase()} className={styles.selectOption}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className={styles.formGroup}>
                <span className={styles.formLabel}>Assignee</span>

                <select
                  className={styles.prioritySelect}
                  value={addTaskAssigneeId}
                  onChange={(e) => setAddTaskAssigneeId(e.target.value)}
                >
                  <option value="unassigned" className={styles.selectOption}>
                    Unassigned
                  </option>

                  {addTaskAgents.map((agent: Agent) => (
                    <option key={agent.id} value={agent.id.toString()} className={styles.selectOption}>
                      {agent.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <DialogFooter className="mt-6 flex justify-end gap-3">
              <Button
                type="button"
                onClick={() => setIsAddDialogOpen(false)}
                className="bg-slate-800 hover:bg-slate-700 text-white px-4 py-2 rounded-lg"
              >
                Cancel
              </Button>

              <Button
                type="submit"
                disabled={isTaskSubmitting}
                className="bg-blue-600 hover:bg-blue-700 text-white px-4 py-2 rounded-lg"
              >
                {isTaskSubmitting ? "Creating..." : "Create"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
