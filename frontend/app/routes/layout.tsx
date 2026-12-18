import { useState, useEffect, useRef, useMemo } from "react";
import { Outlet, useNavigate, Form, redirect, NavLink, useLocation, type ShouldRevalidateFunctionArgs } from "react-router";
import {
  User,
  Users,
  BarChart3,
  Settings,
  LogOut,
  Inbox,
  Kanban,
  Calendar
} from "lucide-react";
import { NotificationBell } from "~/components/notification-bell";
import { getUserSession, logout } from "~/services/session.service";
import { clearAuthToken, getAuthToken, setAuthToken, usersApi } from "~/services/api.service";
import { settingsApi } from "~/services/settings.service";
import { setWorkingHours } from "~/utils/date";
import { publicAsset } from "~/utils/asset";
import type { Route } from "./+types/layout";
import { getActiveTeamIdFromRequest, setActiveTeamId, getActiveTeamIdClient } from "~/utils/team-cookie";
import styles from "./layout.module.css";
import { useIdleTimeout } from "~/hooks/use-idle-timeout";
import { SessionWarningModal } from "~/components/session-warning-modal";
import { StaffStatusWidget } from "~/components/staff-status-widget";
import { GlobalBreakModal } from "~/components/global-break-modal";

export async function loader({ request }: Route.LoaderArgs) {
  const session = await getUserSession(request);
  const activeTeamId = getActiveTeamIdFromRequest(request);
  return { session, activeTeamId };
}

export function shouldRevalidate({
  currentUrl,
  nextUrl,
  formMethod,
  defaultShouldRevalidate,
}: ShouldRevalidateFunctionArgs) {
  if (formMethod) return defaultShouldRevalidate;
  if (currentUrl.pathname !== nextUrl.pathname) return defaultShouldRevalidate;
  if (currentUrl.href === nextUrl.href) return defaultShouldRevalidate;
  if (currentUrl.searchParams.get("teamId") !== nextUrl.searchParams.get("teamId")) {
    return defaultShouldRevalidate;
  }
  return false;
}

export async function action({ request }: Route.ActionArgs) {
  if (request.method === 'POST') {
    const formData = await request.formData();
    const intent = formData.get('intent');

    if (intent === 'logout') {
      return redirect('/login', {
        headers: await logout(request),
      });
    }
  }

  return null;
}

export default function AppLayout({ loaderData }: Route.ComponentProps) {
  const { session, activeTeamId: initialActiveTeamId } = loaderData;
  const navigate = useNavigate();
  const location = useLocation();
  const isAdministrator = session?.userRole === 'Administrator';

  // ── Team branding: ikuti team yang aktif dipilih (IT -> IT Aero Support, COC -> CORCOM) ──
  const teams = (session?.teams || []) as { id: string | number; name: string; code: string }[];
  const [storedTeamId, setStoredTeamId] = useState<string | null>(initialActiveTeamId || null);

  useEffect(() => {
    const saved = getActiveTeamIdClient();
    if (saved) {
      setStoredTeamId(saved);
      setActiveTeamId(saved);
    }
    const handler = (e: any) => {
      const newId = e.detail?.teamId;
      if (!newId || newId === "all") {
        setStoredTeamId(null);
        setActiveTeamId(null);
      } else {
        setStoredTeamId(String(newId));
      }
    };
    window.addEventListener("app-team-changed", handler);
    return () => window.removeEventListener("app-team-changed", handler);
  }, []);

  const searchParams = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const rawUrlTeamId = searchParams.get('teamId');
  const urlTeamId = rawUrlTeamId && rawUrlTeamId !== "all" ? rawUrlTeamId : null;

  useEffect(() => {
    if (urlTeamId) {
      setActiveTeamId(urlTeamId);
      setStoredTeamId(urlTeamId);
    } else if (rawUrlTeamId === "all") {
      setActiveTeamId(null);
      setStoredTeamId(null);
    }
  }, [urlTeamId, rawUrlTeamId]);

  const activeTeamId = urlTeamId || storedTeamId || initialActiveTeamId;
  const teamQuery = activeTeamId ? `?teamId=${activeTeamId}` : "";
  const isPathActive = (p: string) => location.pathname === p || (p !== "/" && location.pathname.startsWith(p + "/"));
  const activeTeam = useMemo(() => {
    if (activeTeamId) {
      return teams.find(t => String(t.id) === String(activeTeamId));
    }
    return null;
  }, [teams, activeTeamId]);

  const isCorcomRoute = location.pathname.includes('/corcom/');
  const isCoc = activeTeam
    ? activeTeam.code === 'COC'
    : (isCorcomRoute || (teams.some(t => t.code === 'COC') && !teams.some(t => t.code === 'IT')));

  const L = {
    headerSupport: isCoc ? "CORCOM" : "IT Aero Support",
    headerDev: isCoc ? "CORCOM" : "IT Aero Dev",
    helpdeskToggle: isCoc ? "Ticket" : "Helpdesk",
    devToggle: isCoc ? "Board" : "Dev Team",
    devBoardNav: isCoc ? "Board" : "Dev Board",
  };

  // Role yang boleh melihat Dev Board (Management view-only) — HANYA jika workspace IT aktif
  const isInIT = activeTeam ? activeTeam.code === 'IT' : teams.some(t => t.code === 'IT');
  // Calendar di navbar mode helpdesk: workspace COC (semua role) + workspace IT untuk Staff/Administrator.
  const showHelpdeskCalendar = isCoc || (isInIT && (session?.userRole === 'Staff' || isAdministrator));
  const canAccessDevBoard = isAdministrator || ((session?.userRole === 'Staff' || session?.userRole === 'Management') && isInIT && !isCoc);

  const [isDevMode, setIsDevMode] = useState(false);
  const [, forceWorkHoursUpdate] = useState(0);
  const mainRef = useRef<HTMLElement>(null);

  // Reset scroll container to top whenever pathname changes
  useEffect(() => {
    if (mainRef.current) {
      mainRef.current.scrollTo({ top: 0, left: 0, behavior: "instant" });
    }
  }, [location.pathname]);

  useEffect(() => {
    const saved = localStorage.getItem("app_mode_dev");
    // Jangan izinkan mode Dev tersimpan untuk role tanpa akses dev board
    // (localStorage persist antar sesi/user — guard agar Management tidak terjebak)
    if (saved === "true" && canAccessDevBoard) {
      setIsDevMode(true);
    } else {
      if (saved === "true") {
        localStorage.removeItem("app_mode_dev");
      }
      setIsDevMode(false);
    }
  }, [canAccessDevBoard]);

  // ── KRITIS: Sync JWT token dari SSR session ke in-memory client-side (BUG 5 fix)
  // `getUserSession()` hanya berjalan di server. Setelah browser hydration,
  // `authToken` di api.service.ts kembali null. Sync secara sinkron saat render
  // agar child fetch di render pertama sudah dapat token (hindari race 401).
  if (typeof window !== "undefined") {
    setAuthToken(session?.authToken ?? null);
  }
  useEffect(() => {
    setAuthToken(session?.authToken ?? null);
  }, [session]);

  // Sinkronkan jam kerja operasional (Settings > Break) ke utils tanggal
  // agar badge/batas jam resolve di frontend mengikuti backend.
  useEffect(() => {
    if (!session?.authToken) return;
    settingsApi.getBreakSetting()
      .then((res) => {
        const bs = res.data?.data;
        if (bs) {
          setWorkingHours(bs.workStartTime, bs.workEndTime);
          forceWorkHoursUpdate((v) => v + 1);
        }
      })
      .catch(() => {});
  }, [session?.authToken]);

  const handleToggleMode = (dev: boolean) => {
    setIsDevMode(dev);
    localStorage.setItem("app_mode_dev", String(dev));
    if (dev) {
      navigate("/dev-dashboard");
    } else {
      navigate("/dashboard");
    }
  };

  const WARNING_MINUTES = 2; // tampilkan warning 2 menit sebelum logout
  const { showWarning, secondsLeft, extendSession, logoutNow } = useIdleTimeout(
    480,
    !!session,
    WARNING_MINUTES
  );

  // Ref untuk track status break — diperbarui via event 'break-toggled'.
  // Dipakai oleh auto-idle agar tidak overwrite presence saat staff sedang break.
  const isOnBreakRef = useRef(false);

  useEffect(() => {
    if (!session?.userId) return;
    // Cek status break awal dari backend
    usersApi.getById(String(session.userId))
      .then(res => {
        if (res.success && res.data?.user) {
          isOnBreakRef.current =
            res.data.user.isOnBreak || res.data.user.presenceStatus === 'break';
        }
      })
      .catch(() => {});

    const onBreakToggled = () => {
      // Re-check backend setelah toggle break
      usersApi.getById(String(session.userId))
        .then(res => {
          if (res.success && res.data?.user) {
            isOnBreakRef.current =
              res.data.user.isOnBreak || res.data.user.presenceStatus === 'break';
          }
        })
        .catch(() => {});
    };
    window.addEventListener('break-toggled', onBreakToggled);
    return () => window.removeEventListener('break-toggled', onBreakToggled);
  }, [session?.userId]);

  // Auto-Idle detection (5 minutes) — dinonaktifkan saat staff sedang break
  useEffect(() => {
    if (!session?.userId) return;

    let idleTimer: NodeJS.Timeout;
    let isIdle = false;

    const handleActivity = () => {
      // Jangan ubah presence apapun selama staff sedang break
      if (isOnBreakRef.current) {
        clearTimeout(idleTimer);
        return;
      }

      if (isIdle) {
        isIdle = false;
        usersApi.setPresenceStatus(session.userId, 'online').catch(() => {});
      }

      clearTimeout(idleTimer);
      idleTimer = setTimeout(() => {
        // Double-check break status sebelum set idle
        if (isOnBreakRef.current) return;
        isIdle = true;
        usersApi.setPresenceStatus(session.userId, 'idle').catch(() => {});
      }, 5 * 60 * 1000); // 5 minutes
    };

    let throttleTimer: NodeJS.Timeout | null = null;
    const throttledActivity = () => {
      if (!throttleTimer) {
        throttleTimer = setTimeout(() => {
          handleActivity();
          throttleTimer = null;
        }, 2000);
      }
      if (isIdle) handleActivity(); // break out immediately
    };

    const events = ['mousedown', 'mousemove', 'keydown', 'scroll', 'touchstart'];
    events.forEach(e => document.addEventListener(e, throttledActivity));

    handleActivity();

    return () => {
      events.forEach(e => document.removeEventListener(e, throttledActivity));
      clearTimeout(idleTimer);
      if (throttleTimer) clearTimeout(throttleTimer);
    };
  }, [session?.userId]);

  return (
    <div className={`${styles.container} ${isCoc ? styles.containerCoc : ''}`}>
      <header className={`${styles.header} ${isCoc ? styles.headerCoc : ''}`}>
        <div className={styles.headerContent}>
          <div className={styles.headerTopRow}>
            <div
              className={styles.headerLeft}
              onClick={() => navigate(canAccessDevBoard && isDevMode ? "/dev-dashboard" : "/dashboard")}
              style={{ cursor: "pointer" }}
            >
              <div className={styles.logoContainer}>
                <img src={publicAsset("logo/logo itani.png")} alt="Logo" className={styles.headerIcon} />
              </div>
              <h1 className={styles.headerTitle}>
                {isDevMode ? L.headerDev : L.headerSupport}
              </h1>
            </div>

            {session && (
              <div className={styles.navActionGroup}>
                <NotificationBell userId={session.userId} />
                <Form
                  method="post"
                  action="/dashboard"
                  className={styles.logoutForm}
                  onSubmit={() => {
                    const tokenSnapshot = getAuthToken();
                    clearAuthToken();
                    void import('~/services/push.service')
                      .then(({ cleanupClientOnLogout }) => cleanupClientOnLogout(tokenSnapshot))
                      .catch(() => {});
                  }}
                >
                  <input type="hidden" name="intent" value="logout" />
                  <button className={styles.logoutBtn} type="submit" title="Logout">
                    <LogOut className={styles.navIcon} />
                    <span className={styles.logoutText}>Logout</span>
                  </button>
                </Form>
              </div>
            )}
          </div>

          {session && (
            <nav className={styles.navBar}>
              {/* Dev Team toggle hanya untuk Administrator & Staff (Management view-only helpdesk) */}
              {canAccessDevBoard && (
                <div className={styles.modeToggle}>
                  <button
                    type="button"
                    className={`${styles.toggleBtn} ${!isDevMode ? styles.toggleBtnActive : ''}`}
                    onClick={() => handleToggleMode(false)}
                  >
                    {L.helpdeskToggle}
                  </button>
                  <button
                    type="button"
                    className={`${styles.toggleBtn} ${isDevMode ? styles.toggleBtnActive : ''}`}
                    onClick={() => handleToggleMode(true)}
                  >
                    {L.devToggle}
                  </button>
                </div>
              )}

              {canAccessDevBoard && <div className={styles.navDivider} />}

              <div className={styles.navGroup}>
                {!isDevMode ? (
                  <>
                    <NavLink
                      to={`/tickets${teamQuery}`}
                      className={() => `${styles.navLink} ${isPathActive('/tickets') ? styles.navLinkActive : ''}`}
                    >
                      <Inbox className={styles.navIcon} />
                      <span className={styles.navLabel}>Tickets</span>
                    </NavLink>
                    <NavLink
                      to={`/profile/${session.userId}`}
                      className={() => `${styles.navLink} ${isPathActive('/profile') ? styles.navLinkActive : ''}`}
                    >
                      <User className={styles.navIcon} />
                      <span className={styles.navLabel}>Profile</span>
                    </NavLink>
                    <NavLink
                      to={`/staff-performance${teamQuery}`}
                      className={() => `${styles.navLink} ${isPathActive('/staff-performance') ? styles.navLinkActive : ''}`}
                    >
                      <Users className={styles.navIcon} />
                      <span className={styles.navLabel}>Performance</span>
                    </NavLink>
                    {showHelpdeskCalendar && (
                      <NavLink
                        to={`/calendar${teamQuery}`}
                        className={() => `${styles.navLink} ${isPathActive('/calendar') ? styles.navLinkActive : ''}`}
                      >
                        <Calendar className={styles.navIcon} />
                        <span className={styles.navLabel}>Calendar</span>
                      </NavLink>
                    )}
                    {(isAdministrator || session.userRole === 'Management') && (
                      <NavLink
                        to={`/analytics${teamQuery}`}
                        className={() => `${styles.navLink} ${isPathActive('/analytics') ? styles.navLinkActive : ''}`}
                      >
                        <BarChart3 className={styles.navIcon} />
                        <span className={styles.navLabel}>Analytics</span>
                      </NavLink>
                    )}
                    {isAdministrator && (
                      <NavLink
                        to="/settings/role-management"
                        className={({ isActive }) => `${styles.navLink} ${isActive ? styles.navLinkActive : ''}`}
                      >
                        <Settings className={styles.navIcon} />
                        <span className={styles.navLabel}>Settings</span>
                      </NavLink>
                    )}
                  </>
                ) : (
                  <>
                    <NavLink
                      to="/dev-dashboard"
                      className={() => `${styles.navLink} ${isPathActive('/dev-dashboard') ? styles.navLinkActive : ''}`}
                    >
                      <Kanban className={styles.navIcon} />
                      <span className={styles.navLabel}>{L.devBoardNav}</span>
                    </NavLink>
                    <NavLink
                      to={`/staff-performance${teamQuery}`}
                      className={() => `${styles.navLink} ${isPathActive('/staff-performance') ? styles.navLinkActive : ''}`}
                    >
                      <Users className={styles.navIcon} />
                      <span className={styles.navLabel}>Performance</span>
                    </NavLink>
                    {isAdministrator && (
                      <NavLink
                        to="/settings/role-management"
                        className={({ isActive }) => `${styles.navLink} ${isActive ? styles.navLinkActive : ''}`}
                      >
                        <Settings className={styles.navIcon} />
                        <span className={styles.navLabel}>Settings</span>
                      </NavLink>
                    )}
                  </>
                )}
              </div>
            </nav>
          )}
        </div>
      </header>

      <main ref={mainRef} className={styles.main}>
        <Outlet />
      </main>

      {showWarning && (
        <SessionWarningModal
          secondsLeft={secondsLeft}
          totalSeconds={WARNING_MINUTES * 60}
          onExtend={extendSession}
          onLogout={logoutNow}
        />
      )}

      {session && <StaffStatusWidget />}
      {session?.userId && !isCoc && <GlobalBreakModal userId={session.userId} />}
    </div>
  );
}
