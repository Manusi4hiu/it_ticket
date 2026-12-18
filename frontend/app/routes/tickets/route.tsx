import React, { useState, useEffect, useLayoutEffect, useCallback, useMemo, useRef } from "react";
import { createPortal } from "react-dom";
import {
  useSearchParams,
  useNavigate,
  useRevalidator,
  useNavigationType,
  useLocation,
  type ShouldRevalidateFunctionArgs,
} from "react-router";
import type { Route } from "./+types/route";
import {
  Search,
  X,
  Loader2,
  ChevronDown,
  Inbox,
  AlertCircle,
  Clock,
  CheckCircle,
  AlertTriangle,
  ArrowDownCircle,
  UserCheck,
  Trash2,
  Check,
  Calendar
} from "lucide-react";
import { Button } from "~/components/ui/button/button";
import { TicketPagination } from "~/components/ui/ticket-pagination/ticket-pagination";
import {
  getTickets,
  getAgents,
  getTicketStats,
  assignTicket,
  deleteTicket,
  type Ticket,
  type Agent
} from "~/services/ticket.service";
import { settingsApi, type Status, type Category, type Output, type Priority, type Team } from "~/services/settings.service";
import { usersApi } from "~/services/api.service";
import { runWithAuth } from "~/services/session.service";
import { sortStatusesByWorkflow, getStatusWorkflowRank, canTakeTicket, inferFilterGroup, filterCategoriesForTeam } from "~/utils/ticket-ui";
import { getActiveTeamIdFromRequest, setActiveTeamId, getActiveTeamIdClient } from "~/utils/team-cookie";
import styles from "./style.module.css";

type FilterDropdownKey =
  | "topDate"
  | "filterAssignee"
  | "filterPriority"
  | "filterCategory"
  | "filterOutput"
  | "assignee"
  | "priority"
  | "category"
  | "output"
  | "created";

const HEADER_DROPDOWNS = new Set<FilterDropdownKey>([
  "assignee",
  "priority",
  "category",
  "output",
  "created",
]);

interface FloatingPopoverBox {
  top?: number;
  bottom?: number;
  left: number;
  maxHeight: number;
  maxWidth: number;
}

export async function loader({ request }: Route.LoaderArgs) {
  return runWithAuth(request, async (session) => {
  const url = new URL(request.url);

  // Fetch teams & user team scoping
  const [teamsRes, statusResponse, categoryResponse, outputResponse, priorityResponse] = await Promise.all([
    settingsApi.getTeams(),
    settingsApi.getStatuses(),
    settingsApi.getCategories(),
    settingsApi.getOutputs(),
    settingsApi.getPriorities(),
  ]);

  const allTeams = ((teamsRes.data?.data || []) as Team[]).filter((t) => t.isActive !== false);

  const isAdmin = session.userRole === "Administrator";
  let userTeams = ((session as any)?.teams || []) as Team[];
  if (!isAdmin && session.userId) {
    try {
      const userRes = await usersApi.getById(session.userId);
      if (userRes.success && (userRes.data as any)?.user?.teams) {
        userTeams = (userRes.data as any).user.teams;
      }
    } catch {
      // fallback ke session teams
    }
  }

  const teams = isAdmin
    ? allTeams
    : allTeams.filter((t) => userTeams.some((ut) => String(ut.id) === String(t.id)));

  const requestedTeamId = getActiveTeamIdFromRequest(request, url);
  let selectedTeamId = requestedTeamId;
  if (!selectedTeamId || !teams.some((t) => String(t.id) === selectedTeamId)) {
    const itTeam = teams.find((t) => t.code === "IT");
    selectedTeamId = itTeam ? String(itTeam.id) : teams[0] ? String(teams[0].id) : "";
  }

  const allStatuses = statusResponse.data?.data || [];

  // Default view (tanpa status param) = grup New — tiket New adalah kerjaan utama helpdesk.
  // status=all eksplisit = semua status tanpa batasan.
  const newDefaultNames = allStatuses
    .filter((s: any) => (s.filterGroup || inferFilterGroup(s.name, s.isDefault)) === "new")
    .map((s: any) => s.name);
  const statusParam = url.searchParams.get("status");
  const defaultNewStatus = newDefaultNames.join(",") || undefined;
  const parsedPage = parseInt(url.searchParams.get("page") || "1", 10);
  const filters = {
    status: !statusParam ? defaultNewStatus : (statusParam === "all" ? undefined : statusParam),
    priority: url.searchParams.get("priority") || undefined,
    category: url.searchParams.get("category") || undefined,
    output: url.searchParams.get("output") || undefined,
    assignedTo: url.searchParams.get("assignedTo") || undefined,
    search: url.searchParams.get("search")?.trim() || undefined,
    startDate: url.searchParams.get("startDate") || undefined,
    endDate: url.searchParams.get("endDate") || undefined,
    page: Number.isFinite(parsedPage) && parsedPage >= 1 ? parsedPage : 1,
    per_page: 15,
    teamId: selectedTeamId || undefined,
  };

  const [ticketResponse, agents, statsResponse] = await Promise.all([
    getTickets(filters),
    getAgents(selectedTeamId ? Number(selectedTeamId) : undefined),
    getTicketStats(false, undefined, { teamId: selectedTeamId || undefined }),
  ]);

  return {
    session,
    tickets: ticketResponse.tickets,
    totalTickets: ticketResponse.total,
    defaultNewStatus,
    agents,
    // Closed tetap di-hide dari halaman utama by design; status lain semua masuk
    statuses: (statusResponse.data?.data || []).filter((s: any) => s.showOnItHelpdesk !== false && s.name.toLowerCase() !== 'closed') as Status[],
    // Dropdown filter tersinkron master data: hanya yang Active dan milik team aktif (atau Global).
    categories: filterCategoriesForTeam((categoryResponse.data?.data || []) as Category[], selectedTeamId),
    outputs: filterCategoriesForTeam((outputResponse.data?.data || []) as Output[], selectedTeamId),
    priorities: ((priorityResponse.data?.data || []) as Priority[]).filter((p: any) => p.isActive !== false),
    stats: statsResponse,
    filters,
    teams,
    selectedTeamId,
    isAdmin,
  };
  });
}

export function shouldRevalidate({
  currentUrl,
  nextUrl,
  formMethod,
  defaultShouldRevalidate,
}: ShouldRevalidateFunctionArgs) {
  if (formMethod) return defaultShouldRevalidate;
  if (currentUrl.pathname !== nextUrl.pathname) return defaultShouldRevalidate;
  // Explicit revalidate() (e.g. after Take/Delete) keeps identical href
  if (currentUrl.href === nextUrl.href) return defaultShouldRevalidate;
  // Team switch must reload agents, categories, stats, and team-scoped tickets
  if (currentUrl.searchParams.get("teamId") !== nextUrl.searchParams.get("teamId")) {
    return defaultShouldRevalidate;
  }
  // Same-team search/filter/pagination updates are fetched directly via AbortController
  return false;
}

export default function TicketsList({ loaderData }: Route.ComponentProps) {
  const { 
    session,
    tickets: initialTickets, 
    totalTickets: initialTotalTickets, 
    defaultNewStatus,
    agents, 
    statuses, 
    categories, 
    outputs,
    priorities,
    stats,
    filters: initialFilters,
    teams,
    selectedTeamId,
    isAdmin,
  } = loaderData;
  
  const [tickets, setTickets] = useState(initialTickets);
  const [totalTickets, setTotalTickets] = useState(initialTotalTickets);
  const [isFetchingTickets, setIsFetchingTickets] = useState(false);

  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();
  const navigationType = useNavigationType();
  const searchParamsRef = useRef(searchParams);
  searchParamsRef.current = searchParams;

  const urlSearch = (searchParams.get("search") || "").trim();
  const [searchValue, setSearchValue] = useState(searchParams.get("search") || initialFilters.search || "");
  const searchValueRef = useRef(searchValue);
  searchValueRef.current = searchValue;
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const skipNextUrlSyncRef = useRef(false);
  const autoSwitchedStatusRef = useRef(false);

  const applyPendingSearchToParams = (params: URLSearchParams, autoSwitchStatus = true) => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    const pending = searchValueRef.current.trim();
    if (pending) {
      params.set("search", pending);
      if (autoSwitchStatus && !params.get("status")) {
        params.set("status", "all");
        autoSwitchedStatusRef.current = true;
      }
    } else {
      params.delete("search");
      if (autoSwitchedStatusRef.current && params.get("status") === "all") {
        params.delete("status");
        autoSwitchedStatusRef.current = false;
      }
    }
  };

  const urlTeam = searchParams.get("teamId");
  const [activeTeamId, setActiveTeamIdState] = useState<string>(() => {
    return urlTeam || selectedTeamId || getActiveTeamIdClient() || "";
  });

  useEffect(() => {
    if (urlTeam && urlTeam !== activeTeamId) {
      setActiveTeamIdState(urlTeam);
      setActiveTeamId(urlTeam);
    }
  }, [urlTeam]);

  // Sync saved team if URL has no teamId parameter
  useEffect(() => {
    const saved = getActiveTeamIdClient();
    const currentParam = searchParams.get("teamId");
    if (!currentParam && saved && teams.some((t: Team) => String(t.id) === saved)) {
      setActiveTeamIdState(saved);
      const next = new URLSearchParams(searchParams);
      next.set("teamId", saved);
      skipNextUrlSyncRef.current = true;
      setSearchParams(next, { replace: true });
    }
  }, []);

  const currentPage = useMemo(() => {
    const raw = parseInt(searchParams.get("page") || "1", 10);
    return Number.isFinite(raw) && raw >= 1 ? raw : 1;
  }, [searchParams]);

  const effectiveFilters = useMemo(() => {
    const statusParam = searchParams.get("status");
    return {
      status: !statusParam ? defaultNewStatus : (statusParam === "all" ? undefined : statusParam),
      priority: searchParams.get("priority") || undefined,
      category: searchParams.get("category") || undefined,
      output: searchParams.get("output") || undefined,
      assignedTo: searchParams.get("assignedTo") || undefined,
      search: urlSearch || undefined,
      startDate: searchParams.get("startDate") || undefined,
      endDate: searchParams.get("endDate") || undefined,
      page: currentPage,
      per_page: initialFilters.per_page || 15,
      teamId: selectedTeamId || undefined,
    };
  }, [searchParams, defaultNewStatus, urlSearch, currentPage, initialFilters.per_page, selectedTeamId]);

  const effectiveFiltersKey = useMemo(() => JSON.stringify(effectiveFilters), [effectiveFilters]);
  const loaderFiltersKey = useMemo(() => JSON.stringify(initialFilters), [initialFilters]);
  const lastLoadedKeyRef = useRef<string>(loaderFiltersKey);
  const activeAbortRef = useRef<AbortController | null>(null);
  const fetchSeqRef = useRef(0);

  // Sync state whenever loader runs (initial load, team switch, Take/Delete revalidate)
  useEffect(() => {
    if (activeAbortRef.current) {
      activeAbortRef.current.abort();
      activeAbortRef.current = null;
    }
    fetchSeqRef.current += 1;
    lastLoadedKeyRef.current = loaderFiltersKey;
    setTickets(initialTickets);
    setTotalTickets(initialTotalTickets);
    setIsFetchingTickets(false);
  }, [loaderData]);

  // Direct single-request fetch with AbortController for same-team search/filter/page changes
  useEffect(() => {
    if (effectiveFiltersKey === lastLoadedKeyRef.current) {
      if (activeAbortRef.current) {
        activeAbortRef.current.abort();
        activeAbortRef.current = null;
      }
      setIsFetchingTickets(false);
      return;
    }

    if (activeAbortRef.current) {
      activeAbortRef.current.abort();
    }
    const controller = new AbortController();
    activeAbortRef.current = controller;
    const seq = ++fetchSeqRef.current;

    setIsFetchingTickets(true);

    getTickets(effectiveFilters, { signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted || seq !== fetchSeqRef.current || res.aborted) {
          return;
        }
        if (!res.error) {
          lastLoadedKeyRef.current = effectiveFiltersKey;
          setTickets(res.tickets);
          setTotalTickets(res.total);
        }
        setIsFetchingTickets(false);
      })
      .catch(() => {
        if (controller.signal.aborted || seq !== fetchSeqRef.current) return;
        setIsFetchingTickets(false);
      });

    return () => {
      controller.abort();
    };
  }, [effectiveFiltersKey]);

  const handleTeamChange = (newTeamId: string) => {
    setActiveTeamIdState(newTeamId);
    setActiveTeamId(newTeamId);
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("app-team-changed", { detail: { teamId: newTeamId } }));
    }
    const next = new URLSearchParams(searchParamsRef.current);
    applyPendingSearchToParams(next);
    next.set("teamId", newTeamId);
    next.delete("category");
    next.delete("output");
    next.delete("assignedTo");
    next.delete("page");
    skipNextUrlSyncRef.current = true;
    setSearchParams(next);
  };
  const navigate = useNavigate();
  const { revalidate } = useRevalidator();
  const [deleteTargetId, setDeleteTargetId] = useState<number | null>(null);
  const isAdministrator = session?.userRole === 'Administrator' || session?.userRole?.toLowerCase() === 'administrator';

  // In-header & quick filter popover state (rendered via portal to prevent table/container clipping)
  const [activeHeaderDropdown, setActiveHeaderDropdown] = useState<FilterDropdownKey | null>(null);
  const [assigneeSearch, setAssigneeSearch] = useState("");
  const [categorySearch, setCategorySearch] = useState("");
  const [outputSearch, setOutputSearch] = useState("");
  const tableRef = useRef<HTMLDivElement>(null);
  const tableWrapperRef = useRef<HTMLDivElement>(null);
  const filterBarRef = useRef<HTMLDivElement>(null);
  const dropdownTriggerRefs = useRef<Partial<Record<FilterDropdownKey, HTMLButtonElement | null>>>({});
  const floatingPopoverRef = useRef<HTMLDivElement>(null);
  const [floatingBox, setFloatingBox] = useState<FloatingPopoverBox | null>(null);

  const updateFloatingPosition = useCallback(() => {
    if (typeof window === "undefined" || !activeHeaderDropdown) return;
    const trigger = dropdownTriggerRefs.current[activeHeaderDropdown];
    if (!trigger) return;

    const rect = trigger.getBoundingClientRect();

    // Tutup popover header tabel jika kolom pengait tergulir keluar horizontal dari viewport tabel
    if (HEADER_DROPDOWNS.has(activeHeaderDropdown) && tableWrapperRef.current) {
      const wrapRect = tableWrapperRef.current.getBoundingClientRect();
      if (rect.right <= wrapRect.left + 4 || rect.left >= wrapRect.right - 4) {
        setActiveHeaderDropdown(null);
        return;
      }
    }

    const margin = 12;
    const topSafeMargin = 72;
    const gap = 6;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const spaceBelow = Math.max(0, vh - rect.bottom - gap - margin);
    const spaceAbove = Math.max(0, rect.top - gap - topSafeMargin);
    const openAbove = spaceBelow < 180 && spaceAbove > spaceBelow;
    const availableH = openAbove ? spaceAbove : spaceBelow;
    const maxHeight = Math.max(150, Math.min(400, availableH));
    const maxWidth = Math.max(190, vw - margin * 2);

    const isDatePopover = activeHeaderDropdown === "created" || activeHeaderDropdown === "topDate";
    const alignRight =
      activeHeaderDropdown === "topDate" ||
      activeHeaderDropdown === "created" ||
      activeHeaderDropdown === "category" ||
      activeHeaderDropdown === "output" ||
      activeHeaderDropdown === "filterCategory" ||
      activeHeaderDropdown === "filterOutput";

    const popW = floatingPopoverRef.current?.offsetWidth || (isDatePopover ? 224 : 220);
    const effectiveWidth = Math.min(popW, maxWidth);
    const rawLeft = alignRight ? rect.right - effectiveWidth : rect.left;
    const left = Math.max(margin, Math.min(rawLeft, vw - effectiveWidth - margin));

    setFloatingBox({
      ...(openAbove ? { bottom: vh - rect.top + gap } : { top: rect.bottom + gap }),
      left,
      maxHeight,
      maxWidth,
    });
  }, [activeHeaderDropdown]);

  useLayoutEffect(() => {
    if (!activeHeaderDropdown) {
      setFloatingBox(null);
      return;
    }
    updateFloatingPosition();
  }, [activeHeaderDropdown, updateFloatingPosition]);

  useEffect(() => {
    if (!activeHeaderDropdown) return;
    const handleReposition = (e: Event) => {
      if (
        e.type === "scroll" &&
        floatingPopoverRef.current &&
        e.target instanceof Node &&
        floatingPopoverRef.current.contains(e.target)
      ) {
        return;
      }
      updateFloatingPosition();
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setActiveHeaderDropdown(null);
    };
    window.addEventListener("resize", handleReposition);
    window.addEventListener("scroll", handleReposition, true);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("resize", handleReposition);
      window.removeEventListener("scroll", handleReposition, true);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [activeHeaderDropdown, updateFloatingPosition]);

  const floatingPopoverStyle: React.CSSProperties = floatingBox
    ? {
        position: "fixed",
        top: floatingBox.top,
        bottom: floatingBox.bottom,
        left: floatingBox.left,
        maxHeight: `${floatingBox.maxHeight}px`,
        maxWidth: `${floatingBox.maxWidth}px`,
      }
    : {
        position: "fixed",
        top: -9999,
        left: -9999,
        visibility: "hidden",
      };

  // Close dropdown on click outside
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      const target = event.target as HTMLElement;
      if (!target) return;
      // Don't close if clicked inside any popover
      if (
        target.closest?.(`.${styles.columnFilterPopover}`) ||
        target.closest?.(`.${styles.dateFilterPopoverTop}`) ||
        target.closest?.(`.${styles.dateFilterPopoverTable}`)
      ) {
        return;
      }
      // Don't close if clicked on a trigger button (its own onClick handles toggling)
      if (
        target.closest?.(`.${styles.filterDropdownBtn}`) ||
        target.closest?.(`.${styles.thFilterButton}`) ||
        target.closest?.(`.${styles.dateFilterBtnTop}`) ||
        target.closest?.(`.${styles.segmentedButton}`)
      ) {
        return;
      }
      setActiveHeaderDropdown(null);
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  // Sorted statuses: fixed IT workflow rank: New → Triaged → Assigned → In Progress → Resolved
  const sortedStatuses = useMemo(() => {
    return sortStatusesByWorkflow(statuses);
  }, [statuses]);

  const currentUserIsOnBreak = useMemo(() => {
    if (!session || !session.userId) return false;
    const me = agents.find((a: any) => String(a.id) === String(session.userId));
    return me?.isOnBreak === true || me?.presenceStatus === 'break';
  }, [session, agents]);

  // Sorted tickets: saat search aktif, pertahankan urutan relevansi dari server
  // (kode tiket / judul paling cocok di paling atas). Tanpa search, urutkan berdasarkan workflow rank.
  const sortedTickets = useMemo(() => {
    if (urlSearch) {
      return tickets;
    }
    return [...tickets].sort((a, b) => {
      const ra = getStatusWorkflowRank(a.status);
      const rb = getStatusWorkflowRank(b.status);
      if (ra !== rb) return ra - rb;
      return new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime();
    });
  }, [tickets, urlSearch]);

  const commitSearchToUrl = (rawValue: string) => {
    const currentParams = searchParamsRef.current;
    const currentUrlSearch = (currentParams.get("search") || "").trim();
    const normalized = rawValue.trim();

    if (normalized === currentUrlSearch) return;

    const newParams = new URLSearchParams(currentParams);
    const isStartingSearch = !currentUrlSearch && Boolean(normalized);

    if (normalized) {
      newParams.set("search", normalized);
      // Pencarian teks menembus semua status kecuali user sudah memilih
      // segmen tertentu secara eksplisit (param status sudah ada).
      if (!newParams.get("status")) {
        newParams.set("status", "all");
        autoSwitchedStatusRef.current = true;
      }
    } else {
      newParams.delete("search");
      // Kembalikan ke default view (New) bila status=all dipasang otomatis oleh search
      if (autoSwitchedStatusRef.current && newParams.get("status") === "all") {
        newParams.delete("status");
        autoSwitchedStatusRef.current = false;
      }
    }
    newParams.set("page", "1");

    if (newParams.toString() === currentParams.toString()) return;

    skipNextUrlSyncRef.current = true;
    // Transisi awal dari kosong -> search membuat 1 entri history bersih agar tombol Back
    // kembali ke daftar tiket tanpa filter; penyempurnaan ketikan berikutnya replace saja.
    setSearchParams(newParams, { replace: !isStartingSearch });
  };

  const clearSearchImmediate = () => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    searchValueRef.current = "";
    setSearchValue("");
    commitSearchToUrl("");
  };

  const flushSearchImmediate = () => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    commitSearchToUrl(searchValueRef.current);
  };

  // Sinkronkan input secara akurat saat Browser Back/Forward (POP) atau navigasi eksternal
  // (mis. klik menu sidebar). Update URL internal dari halaman ini tidak pernah menimpa input.
  useEffect(() => {
    if (navigationType === "POP") {
      skipNextUrlSyncRef.current = false;
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
      autoSwitchedStatusRef.current = false;
      searchValueRef.current = urlSearch;
      setSearchValue(urlSearch);
      return;
    }

    if (skipNextUrlSyncRef.current) {
      skipNextUrlSyncRef.current = false;
      return;
    }

    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    autoSwitchedStatusRef.current = false;
    if (urlSearch !== searchValueRef.current.trim()) {
      searchValueRef.current = urlSearch;
      setSearchValue(urlSearch);
    }
  }, [urlSearch, location.key, navigationType]);

  // Debounce ringan: 180ms saat mengetik, 80ms saat menghapus hingga kosong
  useEffect(() => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    const currentUrlSearch = (searchParamsRef.current.get("search") || "").trim();
    const trimmed = searchValue.trim();
    if (trimmed === currentUrlSearch) {
      return;
    }
    const delay = trimmed === "" ? 80 : 180;
    debounceTimerRef.current = setTimeout(() => {
      debounceTimerRef.current = null;
      commitSearchToUrl(searchValueRef.current);
    }, delay);
    return () => {
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
        debounceTimerRef.current = null;
      }
    };
  }, [searchValue]);

  const handleFilterChange = (key: string, value: string, closeDropdown: boolean = true) => {
    if (key === "status") {
      autoSwitchedStatusRef.current = false;
    }
    const currentParams = searchParamsRef.current;
    const newParams = new URLSearchParams(currentParams);
    applyPendingSearchToParams(newParams, key !== "status");

    if (value === "all" || !value) {
      // status=all ditulis eksplisit (beda dari param absen = default view New)
      if (key === "status" && value === "all") {
        newParams.set(key, "all");
      } else {
        newParams.delete(key);
      }
    } else {
      newParams.set(key, value);
    }
    
    if (key !== "page") {
      newParams.set("page", "1");
    }

    if (newParams.toString() !== currentParams.toString()) {
      skipNextUrlSyncRef.current = true;
      setSearchParams(newParams);
    }
    if (closeDropdown) {
      setActiveHeaderDropdown(null);
    }
  };

  const currentStartDate = searchParams.get("startDate") || "";
  const currentEndDate = searchParams.get("endDate") || "";
  const [customStart, setCustomStart] = useState(currentStartDate);
  const [customEnd, setCustomEnd] = useState(currentEndDate);

  useEffect(() => {
    setCustomStart(currentStartDate);
    setCustomEnd(currentEndDate);
  }, [currentStartDate, currentEndDate]);

  const handleDateRangeChange = (start?: string, end?: string) => {
    const currentParams = searchParamsRef.current;
    const newParams = new URLSearchParams(currentParams);
    applyPendingSearchToParams(newParams);
    if (start) {
      newParams.set("startDate", start);
    } else {
      newParams.delete("startDate");
    }
    if (end) {
      newParams.set("endDate", end);
    } else {
      newParams.delete("endDate");
    }
    newParams.set("page", "1");
    if (newParams.toString() !== currentParams.toString()) {
      skipNextUrlSyncRef.current = true;
      setSearchParams(newParams);
    }
    setActiveHeaderDropdown(null);
  };

  const toDateStr = (d: Date) => {
    const year = d.getFullYear();
    const month = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  };

  const todayStr = useMemo(() => toDateStr(new Date()), []);
  const yesterdayStr = useMemo(() => {
    const d = new Date();
    d.setDate(d.getDate() - 1);
    return toDateStr(d);
  }, []);
  const last7DaysStr = useMemo(() => {
    const d = new Date();
    d.setDate(d.getDate() - 6);
    return toDateStr(d);
  }, []);
  const last30DaysStr = useMemo(() => {
    const d = new Date();
    d.setDate(d.getDate() - 29);
    return toDateStr(d);
  }, []);
  const thisMonthStartStr = useMemo(() => {
    const now = new Date();
    return toDateStr(new Date(now.getFullYear(), now.getMonth(), 1));
  }, []);

  const isTodayActive = currentStartDate === todayStr && currentEndDate === todayStr;
  const isYesterdayActive = currentStartDate === yesterdayStr && currentEndDate === yesterdayStr;
  const isLast7DaysActive = currentStartDate === last7DaysStr && currentEndDate === todayStr;
  const isLast30DaysActive = currentStartDate === last30DaysStr && currentEndDate === todayStr;
  const isThisMonthActive = currentStartDate === thisMonthStartStr && currentEndDate === todayStr;

  const clearFilters = () => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    autoSwitchedStatusRef.current = false;
    searchValueRef.current = "";
    setSearchValue("");
    setCustomStart("");
    setCustomEnd("");
    setActiveHeaderDropdown(null);

    const next = new URLSearchParams();
    const currentTeamParam = searchParamsRef.current.get("teamId") || activeTeamId;
    if (currentTeamParam) {
      next.set("teamId", currentTeamParam);
    }
    if (next.toString() !== searchParamsRef.current.toString()) {
      skipNextUrlSyncRef.current = true;
      setSearchParams(next);
    }
  };

  const renderDateFilterPopover = (pos: "top" | "table") => (
    <div
      ref={floatingPopoverRef}
      style={floatingPopoverStyle}
      className={pos === "top" ? styles.dateFilterPopoverTop : styles.dateFilterPopoverTable}
      onClick={(e) => e.stopPropagation()}
    >
      <div className={styles.datePopoverHeader}>
        <span>Filter Tanggal</span>
        {(currentStartDate || currentEndDate) && (
          <button
            type="button"
            className={styles.dateResetLink}
            onClick={() => {
              setCustomStart("");
              setCustomEnd("");
              handleDateRangeChange("", "");
            }}
          >
            Reset
          </button>
        )}
      </div>

      <div className={styles.datePresetsList}>
        <div
          className={`${styles.datePresetItem} ${!currentStartDate && !currentEndDate ? styles.datePresetItemActive : ""}`}
          onClick={() => {
            setCustomStart("");
            setCustomEnd("");
            handleDateRangeChange("", "");
          }}
        >
          <span>Semua Tanggal</span>
          {!currentStartDate && !currentEndDate && <Check size={12} />}
        </div>
        <div
          className={`${styles.datePresetItem} ${isTodayActive ? styles.datePresetItemActive : ""}`}
          onClick={() => {
            setCustomStart(todayStr);
            setCustomEnd(todayStr);
            handleDateRangeChange(todayStr, todayStr);
          }}
        >
          <span>Hari Ini</span>
          {isTodayActive && <Check size={12} />}
        </div>
        <div
          className={`${styles.datePresetItem} ${isYesterdayActive ? styles.datePresetItemActive : ""}`}
          onClick={() => {
            setCustomStart(yesterdayStr);
            setCustomEnd(yesterdayStr);
            handleDateRangeChange(yesterdayStr, yesterdayStr);
          }}
        >
          <span>Kemarin</span>
          {isYesterdayActive && <Check size={12} />}
        </div>
        <div
          className={`${styles.datePresetItem} ${isLast7DaysActive ? styles.datePresetItemActive : ""}`}
          onClick={() => {
            setCustomStart(last7DaysStr);
            setCustomEnd(todayStr);
            handleDateRangeChange(last7DaysStr, todayStr);
          }}
        >
          <span>7 Hari Terakhir</span>
          {isLast7DaysActive && <Check size={12} />}
        </div>
        <div
          className={`${styles.datePresetItem} ${isLast30DaysActive ? styles.datePresetItemActive : ""}`}
          onClick={() => {
            setCustomStart(last30DaysStr);
            setCustomEnd(todayStr);
            handleDateRangeChange(last30DaysStr, todayStr);
          }}
        >
          <span>30 Hari Terakhir</span>
          {isLast30DaysActive && <Check size={12} />}
        </div>
        <div
          className={`${styles.datePresetItem} ${isThisMonthActive ? styles.datePresetItemActive : ""}`}
          onClick={() => {
            setCustomStart(thisMonthStartStr);
            setCustomEnd(todayStr);
            handleDateRangeChange(thisMonthStartStr, todayStr);
          }}
        >
          <span>Bulan Ini</span>
          {isThisMonthActive && <Check size={12} />}
        </div>
      </div>

      <div style={{ height: 1, background: "rgba(255,255,255,0.1)", margin: "4px 0" }} />

      <div className={styles.customDateSection}>
        <div className={styles.customDateLabel}>Rentang Kustom</div>
        <div className={styles.customDateInputs}>
          <label className={styles.dateFieldLabel}>
            <span>Dari</span>
            <input
              type="date"
              className={styles.dateInput}
              value={customStart}
              max={customEnd || undefined}
              onChange={(e) => setCustomStart(e.target.value)}
            />
          </label>
          <label className={styles.dateFieldLabel}>
            <span>Sampai</span>
            <input
              type="date"
              className={styles.dateInput}
              value={customEnd}
              min={customStart || undefined}
              onChange={(e) => setCustomEnd(e.target.value)}
            />
          </label>
        </div>
        <Button
          size="sm"
          className={styles.dateApplyButton}
          disabled={!customStart && !customEnd}
          onClick={() => handleDateRangeChange(customStart, customEnd)}
        >
          Terapkan
        </Button>
      </div>
    </div>
  );

  // ── Multi-select filter helpers ─────────────────────────────────────────
  // Nilai filter disimpan di URL sebagai comma-joined (mis. "New,In Progress").
  // Empty = wildcard/match-all. Toggle satu nilai tanpa wipe nilai lain.

  const getFilterList = (key: string): string[] => {
    if (key === "status") return currentStatusList;
    const raw = searchParams.get(key) || "";
    return raw.split(",").map(v => v.trim()).filter(Boolean);
  };

  const toggleFilterValue = (key: string, value: string) => {
    const current = getFilterList(key);
    const lower = value.toLowerCase();
    const next = current.filter(v => v.toLowerCase() !== lower);
    if (!current.some(v => v.toLowerCase() === lower)) {
      next.push(value);
    }
    let out = next;
    if (key === "status") {
      out = next.map(v => statuses.find(s => s.name.toLowerCase() === v.toLowerCase())?.name || v);
    }
    handleFilterChange(key, out.length ? out.join(",") : "all", false);
  };

  // Dynamically categorize statuses into New, Progress, Done, and Pending groups.
  // Sumber: filterGroup eksplisit dari Settings (master data) — SATU status hanya
  // masuk SATU grup (tidak bisa tampil di dua tombol sekaligus).
  // Fallback: infer dari nama hanya jika filterGroup belum diset (null/Auto).
  // Grup kosong (semua statusnya dipindah/dihapus) -> tombol tetap render dgn badge 0,
  // dan KLIK tombol grup kosong menghasilkan filter yang tidak match apa pun (bukan default nama).
  const { newStatusNames, progressStatusNames, doneStatusNames, pendingStatusNames } = useMemo(() => {
    const newNames: string[] = [];
    const doneNames: string[] = [];
    const progressNames: string[] = [];
    const pendingNames: string[] = [];

    statuses.forEach((s) => {
      const group = s.filterGroup || inferFilterGroup(s.name, s.isDefault);
      if (group === "new") newNames.push(s.name);
      else if (group === "done") doneNames.push(s.name);
      else if (group === "pending") pendingNames.push(s.name);
      else progressNames.push(s.name);
    });

    return {
      newStatusNames: newNames,
      progressStatusNames: progressNames,
      doneStatusNames: doneNames,
      pendingStatusNames: pendingNames,
    };
  }, [statuses]);

  // Segmented status buttons active state (multi-select chips):
  // tombol grup highlight selama SALAH SATU status grupnya ada di filter aktif.
  const currentStatusParam = searchParams.get("status") || "";
  const currentStatusList = useMemo(() => {
    // Param absen = default view (grup New); status=all = tanpa batasan status.
    if (!currentStatusParam) return newStatusNames.map(s => s.toLowerCase());
    if (currentStatusParam === "all") return [];
    return currentStatusParam.split(",").map(s => s.trim().toLowerCase()).filter(Boolean);
  }, [currentStatusParam, newStatusNames]);

  const isNewActive = useMemo(() => {
    if (currentStatusList.length === 0 || newStatusNames.length === 0) return false;
    const lowerNew = newStatusNames.map(s => s.toLowerCase());
    return currentStatusList.some(s => lowerNew.includes(s));
  }, [currentStatusList, newStatusNames]);

  const isDoneActive = useMemo(() => {
    if (currentStatusList.length === 0 || doneStatusNames.length === 0) return false;
    const lowerDone = doneStatusNames.map(s => s.toLowerCase());
    return currentStatusList.some(s => lowerDone.includes(s));
  }, [currentStatusList, doneStatusNames]);

  const isPendingActive = useMemo(() => {
    if (currentStatusList.length === 0 || pendingStatusNames.length === 0) return false;
    const lowerPending = pendingStatusNames.map(s => s.toLowerCase());
    return currentStatusList.some(s => lowerPending.includes(s));
  }, [currentStatusList, pendingStatusNames]);

  const isProgressActive = useMemo(() => {
    if (currentStatusList.length === 0 || progressStatusNames.length === 0) return false;
    const lowerProgress = progressStatusNames.map(s => s.toLowerCase());
    return currentStatusList.some(s => lowerProgress.includes(s));
  }, [currentStatusList, progressStatusNames]);

  const handleSegmentedStatusClick = (type: "new" | "progress" | "done" | "pending") => {
    const SENTINEL_EMPTY = "__none__";
    const groupNames = type === "new" ? newStatusNames : type === "progress" ? progressStatusNames : type === "pending" ? pendingStatusNames : doneStatusNames;
    const isActive = type === "new" ? isNewActive : type === "progress" ? isProgressActive : type === "pending" ? isPendingActive : isDoneActive;
    
    let current = [...currentStatusList];
    const groupLower = groupNames.map(s => s.toLowerCase());
    
    if (isActive) {
      // Remove this group from active filters
      current = current.filter(s => !groupLower.includes(s) && s !== SENTINEL_EMPTY);
    } else {
      // Add this group to active filters
      if (groupNames.length === 0) {
        if (!current.includes(SENTINEL_EMPTY)) current.push(SENTINEL_EMPTY);
      } else {
        groupLower.forEach(s => {
          if (!current.includes(s)) current.push(s);
        });
      }
    }
    
    if (current.length === 0) {
      handleFilterChange("status", "all");
    } else {
      // Reconstruct with original casing for clean URL (API is case-insensitive anyway)
      const correctCasing = statuses.filter(s => current.includes(s.name.toLowerCase())).map(s => s.name);
      if (current.includes(SENTINEL_EMPTY)) correctCasing.push(SENTINEL_EMPTY);
      handleFilterChange("status", correctCasing.join(","));
    }
  };

  const handleTakeTicket = async (ticketId: number) => {
    const updated = await assignTicket(ticketId.toString(), session.userId.toString());
    if (updated) {
      setTickets(prev => prev.map(t => t.id === ticketId ? { ...t, assignedTo: updated.assignedTo, assignedToId: updated.assignedToId, status: updated.status, updatedAt: updated.updatedAt } : t));
      revalidate();
    }
  };

  const handleDeleteTicket = async (ticketId: number) => {
    if (confirm("Are you sure you want to delete this ticket?")) {
      const success = await deleteTicket(ticketId.toString());
      if (success) {
        setTickets(prev => prev.filter(t => t.id !== ticketId));
        setTotalTickets(prev => Math.max(0, prev - 1));
        revalidate();
      } else {
        alert("Failed to delete ticket. Please check your permissions.");
      }
    }
  };

  const totalPages = Math.ceil(totalTickets / initialFilters.per_page);

  const getPriorityIcon = (priority: string) => {
    const p = String(priority || "").toLowerCase();
    switch (p) {
      case 'critical': return <AlertTriangle className={`${styles.priorityIcon} ${styles.priorityCritical}`} />;
      case 'high': return <AlertCircle className={`${styles.priorityIcon} ${styles.priorityHigh}`} />;
      case 'medium': return <Clock className={`${styles.priorityIcon} ${styles.priorityMedium}`} />;
      case 'low': return <ArrowDownCircle className={`${styles.priorityIcon} ${styles.priorityLow}`} />;
      // Priority custom dari master data: fallback ikon netral agar tetap tampil
      default: return <Clock className={`${styles.priorityIcon} ${styles.priorityMedium}`} />;
    }
  };

  const getStatusClass = (status: string) => {
    const s = String(status || "").toLowerCase().trim();
    if (newStatusNames.some(n => n.toLowerCase() === s)) return styles.statusNew;
    if (doneStatusNames.some(n => n.toLowerCase() === s)) return styles.statusResolved;
    if (pendingStatusNames.some(n => n.toLowerCase() === s)) return styles.statusPending;
    return styles.statusInProgress;
  };

  // Active filters list for chips/pills (multi-select: comma-joined values)
  const currentAssignedToList = getFilterList("assignedTo");
  const currentPriorityList = getFilterList("priority");
  const currentCategoryList = getFilterList("category");
  const currentOutputList = getFilterList("output");
  const currentAssignedTo = currentAssignedToList.length ? currentAssignedToList.join(",") : "";
  const currentPriority = currentPriorityList.length ? currentPriorityList.join(",") : "";
  const currentCategory = currentCategoryList.length ? currentCategoryList.join(",") : "";
  const currentOutput = currentOutputList.length ? currentOutputList.join(",") : "";
  const hasActiveFilters = Boolean((currentStatusParam && currentStatusParam !== "all") || currentAssignedTo || currentPriority || currentCategory || currentOutput || currentStartDate || currentEndDate || urlSearch);

  // Filtered lists for popover search
  const filteredAgents = useMemo(() => {
    if (!assigneeSearch.trim()) return agents;
    return agents.filter(a => a.name.toLowerCase().includes(assigneeSearch.toLowerCase()));
  }, [agents, assigneeSearch]);

  const filteredCategories = useMemo(() => {
    if (!categorySearch.trim()) return categories;
    return categories.filter(c => c.name.toLowerCase().includes(categorySearch.toLowerCase()));
  }, [categories, categorySearch]);

  const filteredOutputs = useMemo(() => {
    if (!outputSearch.trim()) return outputs;
    return outputs.filter(o => o.name.toLowerCase().includes(outputSearch.toLowerCase()));
  }, [outputs, outputSearch]);

  const renderAssigneePopover = (alignRight: boolean = false) => (
    <div
      ref={floatingPopoverRef}
      style={floatingPopoverStyle}
      className={`${styles.columnFilterPopover} ${alignRight ? styles.columnFilterPopoverRight : ""}`}
      onClick={(e) => e.stopPropagation()}
    >
      {agents.length > 6 && (
        <div className={styles.columnFilterSearchWrap}>
          <input
            type="text"
            placeholder="Filter assignee..."
            className={styles.columnFilterSearch}
            value={assigneeSearch}
            onChange={(e) => setAssigneeSearch(e.target.value)}
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
      <div className={styles.columnFilterScrollList}>
        <div
          className={`${styles.columnFilterItem} ${currentAssignedToList.length === 0 ? styles.columnFilterItemActive : ""}`}
          onClick={() => handleFilterChange("assignedTo", "all")}
        >
          <span>All Assignees</span>
          {currentAssignedToList.length === 0 && <Check size={14} />}
        </div>
        <div
          className={`${styles.columnFilterItem} ${currentAssignedToList.includes("unassigned") ? styles.columnFilterItemActive : ""}`}
          onClick={() => toggleFilterValue("assignedTo", "unassigned")}
        >
          <span>Unassigned</span>
          {currentAssignedToList.includes("unassigned") && <Check size={14} />}
        </div>
        <div style={{ height: 1, background: "rgba(255,255,255,0.1)", margin: "3px 0", flexShrink: 0 }} />
        {filteredAgents.map((agent) => {
          const isSelected = currentAssignedToList.some(v => v === String(agent.id) || v.toLowerCase() === agent.name.toLowerCase());
          return (
            <div
              key={agent.id}
              className={`${styles.columnFilterItem} ${isSelected ? styles.columnFilterItemActive : ""}`}
              onClick={() => toggleFilterValue("assignedTo", String(agent.id))}
            >
              <span>{agent.name}</span>
              {isSelected && <Check size={14} />}
            </div>
          );
        })}
      </div>
    </div>
  );

  const renderPriorityPopover = (alignRight: boolean = false) => (
    <div
      ref={floatingPopoverRef}
      style={floatingPopoverStyle}
      className={`${styles.columnFilterPopover} ${alignRight ? styles.columnFilterPopoverRight : ""}`}
      onClick={(e) => e.stopPropagation()}
    >
      <div className={styles.columnFilterScrollList}>
        <div
          className={`${styles.columnFilterItem} ${currentPriorityList.length === 0 ? styles.columnFilterItemActive : ""}`}
          onClick={() => handleFilterChange("priority", "all")}
        >
          <span>All Priorities</span>
          {currentPriorityList.length === 0 && <Check size={14} />}
        </div>
        <div style={{ height: 1, background: "rgba(255,255,255,0.1)", margin: "3px 0", flexShrink: 0 }} />
        {priorities.map((p) => {
          const isSelected = currentPriorityList.some(v => v.toLowerCase() === p.name.toLowerCase());
          return (
            <div
              key={p.id}
              className={`${styles.columnFilterItem} ${isSelected ? styles.columnFilterItemActive : ""}`}
              onClick={() => toggleFilterValue("priority", p.name)}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <div style={{ width: 8, height: 8, borderRadius: "50%", backgroundColor: p.color || "#9ca3af" }} />
                <span>{p.name}</span>
              </div>
              {isSelected && <Check size={14} />}
            </div>
          );
        })}
      </div>
    </div>
  );

  const renderCategoryPopover = (alignRight: boolean = false) => (
    <div
      ref={floatingPopoverRef}
      style={floatingPopoverStyle}
      className={`${styles.columnFilterPopover} ${alignRight ? styles.columnFilterPopoverRight : ""}`}
      onClick={(e) => e.stopPropagation()}
    >
      {categories.length > 6 && (
        <div className={styles.columnFilterSearchWrap}>
          <input
            type="text"
            placeholder="Filter category..."
            className={styles.columnFilterSearch}
            value={categorySearch}
            onChange={(e) => setCategorySearch(e.target.value)}
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
      <div className={styles.columnFilterScrollList}>
        <div
          className={`${styles.columnFilterItem} ${currentCategoryList.length === 0 ? styles.columnFilterItemActive : ""}`}
          onClick={() => handleFilterChange("category", "all")}
        >
          <span>All Categories</span>
          {currentCategoryList.length === 0 && <Check size={14} />}
        </div>
        <div style={{ height: 1, background: "rgba(255,255,255,0.1)", margin: "3px 0", flexShrink: 0 }} />
        {filteredCategories.map((c) => {
          const isSelected = currentCategoryList.some(v => v.toLowerCase() === c.name.toLowerCase());
          return (
            <div
              key={c.id}
              className={`${styles.columnFilterItem} ${isSelected ? styles.columnFilterItemActive : ""}`}
              onClick={() => toggleFilterValue("category", c.name)}
            >
              <span>{c.name}</span>
              {isSelected && <Check size={14} />}
            </div>
          );
        })}
      </div>
    </div>
  );

  const renderOutputPopover = (alignRight: boolean = false) => (
    <div
      ref={floatingPopoverRef}
      style={floatingPopoverStyle}
      className={`${styles.columnFilterPopover} ${alignRight ? styles.columnFilterPopoverRight : ""}`}
      onClick={(e) => e.stopPropagation()}
    >
      {outputs.length > 6 && (
        <div className={styles.columnFilterSearchWrap}>
          <input
            type="text"
            placeholder="Filter output..."
            className={styles.columnFilterSearch}
            value={outputSearch}
            onChange={(e) => setOutputSearch(e.target.value)}
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
      <div className={styles.columnFilterScrollList}>
        <div
          className={`${styles.columnFilterItem} ${currentOutputList.length === 0 ? styles.columnFilterItemActive : ""}`}
          onClick={() => handleFilterChange("output", "all")}
        >
          <span>All Outputs</span>
          {currentOutputList.length === 0 && <Check size={14} />}
        </div>
        <div
          className={`${styles.columnFilterItem} ${currentOutputList.some(v => v.toLowerCase() === "none") ? styles.columnFilterItemActive : ""}`}
          onClick={() => toggleFilterValue("output", "none")}
        >
          <span>No Output</span>
          {currentOutputList.some(v => v.toLowerCase() === "none") && <Check size={14} />}
        </div>
        {filteredOutputs.length > 0 && (
          <div style={{ height: 1, background: "rgba(255,255,255,0.1)", margin: "3px 0", flexShrink: 0 }} />
        )}
        {filteredOutputs.map((o) => {
          const isSelected = currentOutputList.some(v => v.toLowerCase() === o.name.toLowerCase());
          return (
            <div
              key={o.id}
              className={`${styles.columnFilterItem} ${isSelected ? styles.columnFilterItemActive : ""}`}
              onClick={() => toggleFilterValue("output", o.name)}
            >
              <span>{o.name}</span>
              {isSelected && <Check size={14} />}
            </div>
          );
        })}
      </div>
    </div>
  );

  const renderActiveDropdownContent = () => {
    switch (activeHeaderDropdown) {
      case "topDate":
        return renderDateFilterPopover("top");
      case "created":
        return renderDateFilterPopover("table");
      case "filterAssignee":
      case "assignee":
        return renderAssigneePopover(false);
      case "filterPriority":
      case "priority":
        return renderPriorityPopover(false);
      case "filterCategory":
      case "category":
        return renderCategoryPopover(true);
      case "filterOutput":
      case "output":
        return renderOutputPopover(true);
      default:
        return null;
    }
  };

  const activeDropdownPortal =
    typeof document !== "undefined" && activeHeaderDropdown
      ? createPortal(renderActiveDropdownContent(), document.body)
      : null;

  return (
    <div className={styles.container}>
      <div className={styles.header}>
        <div className={styles.titleRow}>
          <h1 className={styles.title}>Tickets</h1>
          {teams && teams.length > 1 && (
            <div className={styles.seg} role="tablist" aria-label="Team workspace">
              {teams.map((t: Team) => (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={String(t.id) === String(activeTeamId)}
                  className={String(t.id) === String(activeTeamId) ? styles.segOn : styles.segBtn}
                  onClick={() => handleTeamChange(String(t.id))}
                >
                  {t.name}
                </button>
              ))}
            </div>
          )}
        </div>
        
        <div className={styles.filterBar} ref={filterBarRef}>
          {/* 1. Search Input & Date Filter in Top Bar */}
          <div className={styles.topFilterRow}>
            <div className={styles.searchInputWrapperFull}>
              <Search className={styles.searchIcon} />
              <input 
                type="text" 
                placeholder="Search summary, code, description, submitter, assignee, category, or output..." 
                className={styles.searchInput}
                value={searchValue}
                onChange={(e) => setSearchValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    flushSearchImmediate();
                  } else if (e.key === "Escape" && (searchValue || urlSearch)) {
                    e.preventDefault();
                    clearSearchImmediate();
                  }
                }}
              />
              <div className={styles.searchRightControls}>
                {isFetchingTickets && (
                  <Loader2 size={15} className={styles.searchSpinner} aria-label="Searching tickets..." />
                )}
                {searchValue && (
                  <button 
                    type="button" 
                    className={styles.searchClearBtn}
                    onClick={clearSearchImmediate}
                    title="Clear search"
                    aria-label="Clear search"
                  >
                    <X size={16} />
                  </button>
                )}
              </div>
            </div>

            <div className={styles.dateFilterContainerTop}>
              <button
                ref={(el) => { dropdownTriggerRefs.current.topDate = el; }}
                type="button"
                className={`${styles.dateFilterBtnTop} ${(currentStartDate || currentEndDate) ? styles.dateFilterBtnTopActive : ""}`}
                onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "topDate" ? null : "topDate")}
              >
                <Calendar size={15} />
                <span>
                  {currentStartDate && currentEndDate
                    ? `${currentStartDate} - ${currentEndDate}`
                    : currentStartDate
                    ? `>= ${currentStartDate}`
                    : currentEndDate
                    ? `<= ${currentEndDate}`
                    : "Filter Tanggal"}
                </span>
                {(currentStartDate || currentEndDate) ? (
                  <span
                    className={styles.dateFilterClearTop}
                    onClick={(e) => {
                      e.stopPropagation();
                      setCustomStart("");
                      setCustomEnd("");
                      handleDateRangeChange("", "");
                    }}
                    title="Hapus filter tanggal"
                  >
                    <X size={12} />
                  </span>
                ) : (
                  <ChevronDown size={14} className={styles.thChevron} style={{ transform: activeHeaderDropdown === "topDate" ? "rotate(180deg)" : "none" }} />
                )}
              </button>
            </div>
          </div>

          {/* 2. Segmented Status Buttons (New, Progress, Done, Pending) */}
          <div className={styles.segmentedControls}>
            <button
              type="button"
              className={`${styles.segmentedButton} ${currentStatusParam === "all" ? styles.segmentedButtonActive : ""}`}
              onClick={() => handleFilterChange("status", "all")}
            >
              <span>ALL STATUS</span>
              <span className={styles.segmentedCount}>
                {(stats?.new ?? 0) + (stats?.workedOn ?? 0) + (stats?.resolved ?? 0) + (stats?.pending ?? 0)}
              </span>
            </button>

            <button
              type="button"
              className={`${styles.segmentedButton} ${isNewActive ? styles.segmentedButtonActive : ""}`}
              onClick={() => handleSegmentedStatusClick("new")}
            >
              <span>NEW</span>
              <span className={styles.segmentedCount}>
                {stats?.new ?? 0}
              </span>
            </button>

            <button
              type="button"
              className={`${styles.segmentedButton} ${isProgressActive ? styles.segmentedButtonActive : ""}`}
              onClick={() => handleSegmentedStatusClick("progress")}
            >
              <span>PROGRESS</span>
              <span className={styles.segmentedCount}>
                {stats?.workedOn ?? 0}
              </span>
            </button>

            <button
              type="button"
              className={`${styles.segmentedButton} ${isDoneActive ? styles.segmentedButtonActive : ""}`}
              onClick={() => handleSegmentedStatusClick("done")}
            >
              <span>DONE</span>
              <span className={styles.segmentedCount}>
                {stats?.resolved ?? 0}
              </span>
            </button>

            <button
              type="button"
              className={`${styles.segmentedButton} ${isPendingActive ? styles.segmentedButtonActive : ""}`}
              onClick={() => handleSegmentedStatusClick("pending")}
            >
              <span>PENDING</span>
              <span className={styles.segmentedCount}>
                {stats?.pending ?? 0}
              </span>
            </button>
          </div>

          {/* Quick Filter Row for Assignee, Priority, Category (Desktop & Mobile) */}
          <div className={styles.secondaryFilterRow}>
            <div className={styles.filterItem}>
              <button
                ref={(el) => { dropdownTriggerRefs.current.filterAssignee = el; }}
                type="button"
                className={`${styles.filterDropdownBtn} ${currentAssignedTo ? styles.filterDropdownBtnActive : ""}`}
                onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "filterAssignee" ? null : "filterAssignee")}
              >
                <span>Assignee {currentAssignedTo ? `(${currentAssignedToList.length})` : ""}</span>
                <ChevronDown size={13} style={{ transform: activeHeaderDropdown === "filterAssignee" ? "rotate(180deg)" : "none" }} />
              </button>
            </div>

            <div className={styles.filterItem}>
              <button
                ref={(el) => { dropdownTriggerRefs.current.filterPriority = el; }}
                type="button"
                className={`${styles.filterDropdownBtn} ${currentPriority ? styles.filterDropdownBtnActive : ""}`}
                onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "filterPriority" ? null : "filterPriority")}
              >
                <span>Priority {currentPriority ? `(${currentPriorityList.length})` : ""}</span>
                <ChevronDown size={13} style={{ transform: activeHeaderDropdown === "filterPriority" ? "rotate(180deg)" : "none" }} />
              </button>
            </div>

            <div className={styles.filterItem}>
              <button
                ref={(el) => { dropdownTriggerRefs.current.filterCategory = el; }}
                type="button"
                className={`${styles.filterDropdownBtn} ${currentCategory ? styles.filterDropdownBtnActive : ""}`}
                onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "filterCategory" ? null : "filterCategory")}
              >
                <span>Category {currentCategory ? `(${currentCategoryList.length})` : ""}</span>
                <ChevronDown size={13} style={{ transform: activeHeaderDropdown === "filterCategory" ? "rotate(180deg)" : "none" }} />
              </button>
            </div>

            <div className={styles.filterItem}>
              <button
                ref={(el) => { dropdownTriggerRefs.current.filterOutput = el; }}
                type="button"
                className={`${styles.filterDropdownBtn} ${currentOutput ? styles.filterDropdownBtnActive : ""}`}
                onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "filterOutput" ? null : "filterOutput")}
              >
                <span>Output {currentOutput ? `(${currentOutputList.length})` : ""}</span>
                <ChevronDown size={13} style={{ transform: activeHeaderDropdown === "filterOutput" ? "rotate(180deg)" : "none" }} />
              </button>
            </div>
          </div>

          {/* 3. Active filter indicators if any */}
          {hasActiveFilters && (
            <div className={styles.activeFiltersBar}>
              <div className={styles.activeFilterPills}>
                <span style={{ fontSize: "0.78rem", color: "var(--color-neutral-9)" }}>Active filters:</span>
                {currentStatusParam && currentStatusParam !== "all" && (
                  <span className={styles.filterPill}>
                    Status: {currentStatusParam}
                    <span className={styles.filterPillClose} onClick={() => handleFilterChange("status", "all")}><X size={12} /></span>
                  </span>
                )}
                {currentAssignedTo && (
                  <span className={styles.filterPill}>
                    Assignee: {currentAssignedToList
                      .map(v => v === "unassigned" ? "Unassigned" : (agents.find(a => String(a.id) === v)?.name || v))
                      .join(", ")}
                    <span className={styles.filterPillClose} onClick={() => handleFilterChange("assignedTo", "all")}><X size={12} /></span>
                  </span>
                )}
                {currentPriority && (
                  <span className={styles.filterPill}>
                    Priority: {currentPriority}
                    <span className={styles.filterPillClose} onClick={() => handleFilterChange("priority", "all")}><X size={12} /></span>
                  </span>
                )}
                {currentCategory && (
                  <span className={styles.filterPill}>
                    Category: {currentCategory}
                    <span className={styles.filterPillClose} onClick={() => handleFilterChange("category", "all")}><X size={12} /></span>
                  </span>
                )}
                {currentOutput && (
                  <span className={styles.filterPill}>
                    Output: {currentOutputList.map(v => v.toLowerCase() === "none" ? "No Output" : v).join(", ")}
                    <span className={styles.filterPillClose} onClick={() => handleFilterChange("output", "all")}><X size={12} /></span>
                  </span>
                )}
                {(currentStartDate || currentEndDate) && (
                  <span className={styles.filterPill}>
                    Tanggal: {currentStartDate && currentEndDate
                      ? `${currentStartDate} s/d ${currentEndDate}`
                      : currentStartDate
                      ? `Dari ${currentStartDate}`
                      : `Sampai ${currentEndDate}`}
                    <span
                      className={styles.filterPillClose}
                      onClick={() => {
                        setCustomStart("");
                        setCustomEnd("");
                        handleDateRangeChange("", "");
                      }}
                      title="Hapus filter tanggal"
                    >
                      <X size={12} />
                    </span>
                  </span>
                )}
                {urlSearch && (
                  <span className={styles.filterPill}>
                    Query: "{urlSearch}"
                    <span className={styles.filterPillClose} onClick={clearSearchImmediate}><X size={12} /></span>
                  </span>
                )}
              </div>
              <button type="button" onClick={clearFilters} className={styles.clearAllButton}>
                Reset all filters
              </button>
            </div>
          )}
        </div>
      </div>

      {/* 4. Table with In-Header Column Filter Popovers */}
      <div className={`${styles.tableContainer} ${isFetchingTickets ? styles.tableLoading : ""}`} ref={tableRef}>
        <div className={styles.tableWrapper} ref={tableWrapperRef}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th style={{ width: '110px' }}>Key</th>
                <th>Summary</th>

                {/* ASSIGNEE Column Header with Popover Filter */}
                <th style={{ width: '160px' }}>
                  <div className={styles.thFilterContainer}>
                    <button
                      ref={(el) => { dropdownTriggerRefs.current.assignee = el; }}
                      type="button"
                      className={`${styles.thFilterButton} ${currentAssignedTo ? styles.thFilterButtonActive : ""}`}
                      onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "assignee" ? null : "assignee")}
                    >
                      <span>
                        Assignee
                        {currentAssignedTo && <span className={styles.filterBadgeDot} />}
                      </span>
                      <ChevronDown size={14} className={styles.thChevron} style={{ transform: activeHeaderDropdown === "assignee" ? "rotate(180deg)" : "none" }} />
                    </button>
                  </div>
                </th>

                <th style={{ width: '140px' }}>Submitter</th>

                {/* PRIORITY Column Header with Popover Filter */}
                <th style={{ width: '120px' }}>
                  <div className={styles.thFilterContainer}>
                    <button
                      ref={(el) => { dropdownTriggerRefs.current.priority = el; }}
                      type="button"
                      className={`${styles.thFilterButton} ${currentPriority ? styles.thFilterButtonActive : ""}`}
                      onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "priority" ? null : "priority")}
                    >
                      <span>
                        Priority
                        {currentPriority && <span className={styles.filterBadgeDot} />}
                      </span>
                      <ChevronDown size={14} className={styles.thChevron} style={{ transform: activeHeaderDropdown === "priority" ? "rotate(180deg)" : "none" }} />
                    </button>
                  </div>
                </th>

                {/* STATUS Column Header — teks saja, tanpa dropdown */}
                <th style={{ width: '130px' }}>Status</th>

                {/* CATEGORY Column Header with Popover Filter */}
                <th style={{ width: '140px' }}>
                  <div className={styles.thFilterContainer}>
                    <button
                      ref={(el) => { dropdownTriggerRefs.current.category = el; }}
                      type="button"
                      className={`${styles.thFilterButton} ${currentCategory ? styles.thFilterButtonActive : ""}`}
                      onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "category" ? null : "category")}
                    >
                      <span>
                        Category
                        {currentCategory && <span className={styles.filterBadgeDot} />}
                      </span>
                      <ChevronDown size={14} className={styles.thChevron} style={{ transform: activeHeaderDropdown === "category" ? "rotate(180deg)" : "none" }} />
                    </button>
                  </div>
                </th>

                {/* OUTPUT Column Header with Popover Filter */}
                <th style={{ width: '135px' }}>
                  <div className={styles.thFilterContainer}>
                    <button
                      ref={(el) => { dropdownTriggerRefs.current.output = el; }}
                      type="button"
                      className={`${styles.thFilterButton} ${currentOutput ? styles.thFilterButtonActive : ""}`}
                      onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "output" ? null : "output")}
                    >
                      <span>
                        Output
                        {currentOutput && <span className={styles.filterBadgeDot} />}
                      </span>
                      <ChevronDown size={14} className={styles.thChevron} style={{ transform: activeHeaderDropdown === "output" ? "rotate(180deg)" : "none" }} />
                    </button>
                  </div>
                </th>

                {/* CREATED Column Header with Popover Filter */}
                <th style={{ width: '140px' }}>
                  <div className={styles.thFilterContainer}>
                    <button
                      ref={(el) => { dropdownTriggerRefs.current.created = el; }}
                      type="button"
                      className={`${styles.thFilterButton} ${(currentStartDate || currentEndDate) ? styles.thFilterButtonActive : ""}`}
                      onClick={() => setActiveHeaderDropdown(activeHeaderDropdown === "created" ? null : "created")}
                    >
                      <span>
                        Created
                        {(currentStartDate || currentEndDate) && <span className={styles.filterBadgeDot} />}
                      </span>
                      <ChevronDown size={14} className={styles.thChevron} style={{ transform: activeHeaderDropdown === "created" ? "rotate(180deg)" : "none" }} />
                    </button>
                  </div>
                </th>
                {isAdministrator && <th style={{ width: '60px', textAlign: 'center' }}>Aksi</th>}
              </tr>
            </thead>
            <tbody>
              {sortedTickets.length === 0 ? (
                <tr>
                  <td colSpan={isAdministrator ? 10 : 9}>
                    <div className={styles.emptyState}>
                      <Inbox className={styles.emptyIcon} />
                      <p>No tickets found matching your filters</p>
                    </div>
                  </td>
                </tr>
              ) : (
                sortedTickets.map((ticket) => (
                  <tr 
                    key={ticket.id} 
                    className={styles.tableRow}
                    onClick={() => navigate(`/ticket/${ticket.ticketCode || ticket.id}`)}
                  >
                    <td><span className={styles.ticketKey}>{ticket.ticketCode || ticket.id}</span></td>
                    <td><span className={styles.ticketSummary}>{ticket.title}</span></td>
                    <td>
                      {ticket.assignedTo ? (
                        <div className={styles.assignedWrapper}>
                          <UserCheck size={14} className={styles.assignedIcon} />
                          {ticket.assignedTo}
                        </div>
                      ) : (
                        <div className={styles.takeAction}>
                          <span className={styles.unassignedText}>Unassigned</span>
                          {(session.userRole === 'Staff' || session.userRole === 'Administrator') && canTakeTicket(ticket.status) && (
                            <Button
                              size="sm"
                              className={styles.miniTakeButton}
                              disabled={currentUserIsOnBreak}
                              title={currentUserIsOnBreak ? "Tidak bisa ambil tiket saat sedang break" : ""}
                              style={currentUserIsOnBreak ? { filter: 'brightness(0.6)', cursor: 'not-allowed' } : {}}
                              onClick={(e) => {
                                e.stopPropagation();
                                handleTakeTicket(ticket.id);
                              }}
                            >
                              Take
                            </Button>
                          )}
                        </div>
                      )}
                    </td>
                    <td>{ticket.submitterName}</td>
                    <td>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        {getPriorityIcon(ticket.priority)}
                        <span style={{ fontSize: '0.8rem' }}>{ticket.priority}</span>
                      </div>
                    </td>
                    <td>
                      <span className={`${styles.statusBadge} ${getStatusClass(ticket.status)}`}>
                        {ticket.status}
                      </span>
                    </td>
                    <td>
                      <span style={{ fontSize: '0.8rem', color: 'var(--color-neutral-11)' }}>
                        {ticket.category}
                      </span>
                    </td>
                    <td>
                      {ticket.output ? (
                        <span className={styles.outputBadge}>{ticket.output}</span>
                      ) : (
                        <span style={{ fontSize: '0.8rem', color: 'rgba(148, 163, 184, 0.55)' }}>—</span>
                      )}
                    </td>
                    <td>
                      {new Date(ticket.createdAt).toLocaleDateString('id-ID', {
                        day: '2-digit',
                        month: 'short',
                        year: 'numeric'
                      })}
                    </td>
                    {isAdministrator && (
                      <td onClick={(e) => e.stopPropagation()} style={{ textAlign: 'center' }}>
                        <button 
                          type="button" 
                          className={styles.deleteRedBtn}
                          onClick={() => handleDeleteTicket(ticket.id)}
                          title="Hapus ticket"
                          aria-label="Hapus ticket"
                        >
                          <Trash2 size={16} />
                        </button>
                      </td>
                    )}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Mobile Ticket Cards View */}
        <div className={styles.mobileCardList}>
          {sortedTickets.length === 0 ? (
            <div className={styles.emptyState}>
              <Inbox className={styles.emptyIcon} />
              <p>No tickets found matching your filters</p>
            </div>
          ) : (
            sortedTickets.map((ticket) => (
              <div
                key={ticket.id}
                className={styles.mobileCard}
                onClick={() => navigate(`/ticket/${ticket.ticketCode || ticket.id}`)}
              >
                <div className={styles.mobileCardHeader}>
                  <div className={styles.mobileCardCodeGroup}>
                    <span className={styles.ticketKey}>{ticket.ticketCode || ticket.id}</span>
                    {ticket.category && (
                      <span className={styles.mobileCategoryBadge}>{ticket.category}</span>
                    )}
                    {ticket.output && (
                      <span className={styles.mobileOutputBadge}>{ticket.output}</span>
                    )}
                  </div>
                  <div className={styles.mobileCardStatusGroup}>
                    <div className={styles.mobilePriorityBadge}>
                      {getPriorityIcon(ticket.priority)}
                      <span>{ticket.priority}</span>
                    </div>
                    <span className={`${styles.statusBadge} ${getStatusClass(ticket.status)}`}>
                      {ticket.status}
                    </span>
                  </div>
                </div>

                <div className={styles.mobileCardBody}>
                  <h3 className={styles.mobileCardTitle}>{ticket.title}</h3>
                </div>

                <div className={styles.mobileCardFooter}>
                  <div className={styles.mobileCardMeta}>
                    <span className={styles.mobileMetaText}>By {ticket.submitterName}</span>
                    <span className={styles.mobileMetaDot}>•</span>
                    <span className={styles.mobileMetaText}>
                      {new Date(ticket.createdAt).toLocaleDateString('id-ID', {
                        day: '2-digit',
                        month: 'short',
                        year: 'numeric'
                      })}
                    </span>
                  </div>

                  <div className={styles.mobileCardActions} onClick={(e) => e.stopPropagation()}>
                    {ticket.assignedTo ? (
                      <div className={styles.assignedWrapper}>
                        <UserCheck size={13} className={styles.assignedIcon} />
                        <span>{ticket.assignedTo}</span>
                      </div>
                    ) : (
                      <div className={styles.takeAction}>
                        <span className={styles.unassignedText}>Unassigned</span>
                        {(session.userRole === 'Staff' || session.userRole === 'Administrator') && canTakeTicket(ticket.status) && (
                          <Button
                            size="sm"
                            className={styles.miniTakeButton}
                            disabled={currentUserIsOnBreak}
                            title={currentUserIsOnBreak ? "Tidak bisa ambil tiket saat sedang break" : ""}
                            style={currentUserIsOnBreak ? { filter: 'brightness(0.6)', cursor: 'not-allowed' } : {}}
                            onClick={() => handleTakeTicket(ticket.id)}
                          >
                            Take
                          </Button>
                        )}
                      </div>
                    )}

                    {isAdministrator && (
                      <button
                        type="button"
                        className={styles.deleteRedBtn}
                        onClick={() => handleDeleteTicket(ticket.id)}
                        title="Hapus ticket"
                        aria-label="Hapus ticket"
                      >
                        <Trash2 size={15} />
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ))
          )}
        </div>

        <TicketPagination
          currentPage={currentPage}
          totalPages={totalPages}
          totalItems={totalTickets}
          pageSize={initialFilters.per_page}
          onPageChange={(p) => handleFilterChange("page", p.toString())}
        />
      </div>
      {activeDropdownPortal}
    </div>
  );
}
