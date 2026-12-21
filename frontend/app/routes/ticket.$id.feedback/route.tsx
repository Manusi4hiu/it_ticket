/**
 * route.tsx — Public Ticket Feedback Page
 *
 * Route: /ticket/:id/feedback?token=...&action=satisfied|reopen
 *
 * Halaman konfirmasi publik dari email resolved+feedback:
 * - loader memvalidasi token via GET /api/tickets/:code/feedback (read-only —
 *   GET tidak mengubah state; aman untuk prefetch/scanner email).
 * - Mutasi hanya lewat POST konfirmasi dari halaman ini.
 * - action=satisfied: rating bintang 1-5 WAJIB, komentar opsional -> tiket Closed.
 * - action=reopen   : alasan WAJIB, rating/komentar opsional -> status kerja.
 */

import { useState } from "react";
import { Link } from "react-router";
import {
  Star,
  CheckCircle2,
  RotateCcw,
  AlertTriangle,
  ClipboardCheck,
  Home,
} from "lucide-react";
import { Button } from "~/components/ui/button/button";
import {
  getTicketFeedbackInfo,
  submitTicketFeedback,
  type TicketFeedbackInfo,
} from "~/services/ticket.service";
import { runWithUserSession } from "~/services/session.service";
import type { Route } from "./+types/route";
import styles from "./style.module.css";

type FeedbackAction = "satisfied" | "reopen";

interface LoaderData {
  session: unknown;
  lookup: {
    ok: boolean;
    httpStatus?: number;
    error?: string;
    action?: FeedbackAction;
    ticket?: TicketFeedbackInfo;
  };
  token: string;
  action: FeedbackAction;
}

export async function loader({ request, params }: Route.LoaderArgs) {
  return runWithUserSession(request, async (session) => {
    const url = new URL(request.url);
    const token = (url.searchParams.get("token") || "").trim();
    const rawAction = (url.searchParams.get("action") || "satisfied").trim().toLowerCase();
    const action: FeedbackAction = rawAction === "reopen" ? "reopen" : "satisfied";
    const ticketCode = params.id!.trim();

    if (/^\d+$/.test(ticketCode) || !token) {
      return {
        session,
        lookup: {
          ok: false,
          httpStatus: 404,
          error: !token
            ? "Link feedback tidak lengkap — token tidak ditemukan."
            : "Link feedback tidak valid.",
        },
        token,
        action,
      } satisfies LoaderData;
    }

    const lookup = await getTicketFeedbackInfo(ticketCode, token, action);
    return { session, lookup, token, action } satisfies LoaderData;
  });
}

export function meta() {
  return [{ title: "Ticket Feedback — IT Aero Support" }];
}

// ─────────────────────────────────────────────
// Error state helper
// ─────────────────────────────────────────────

function errorContent(httpStatus: number | undefined, error?: string) {
  switch (httpStatus) {
    case 410:
      return {
        title: "Link Sudah Kedaluwarsa",
        body:
          error ||
          "Masa konfirmasi feedback telah berakhir — tiket telah ditutup otomatis.",
      };
    case 409:
      return {
        title: "Feedback Sudah Terkirim",
        body:
          error ||
          "Anda sudah pernah mengirim feedback untuk penyelesaian ini. Terima kasih!",
      };
    default:
      return {
        title: "Link Tidak Valid",
        body:
          error ||
          "Link feedback tidak valid atau tiket tidak ditemukan. Periksa kembali link di email Anda.",
      };
  }
}

// ─────────────────────────────────────────────
// Star rating input
// ─────────────────────────────────────────────

function StarRating({
  value,
  onChange,
  idPrefix,
}: {
  value: number;
  onChange: (v: number) => void;
  idPrefix: string;
}) {
  const [hover, setHover] = useState(0);
  const shown = hover || value;
  return (
    <div className={styles.starRow} role="radiogroup" aria-label="Rating">
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          id={`${idPrefix}-${n}`}
          type="button"
          className={`${styles.starButton} ${n <= shown ? styles.starActive : ""}`}
          onMouseEnter={() => setHover(n)}
          onMouseLeave={() => setHover(0)}
          onClick={() => onChange(n)}
          aria-label={`${n} star${n > 1 ? "s" : ""}`}
        >
          <Star
            className={styles.starIcon}
            fill={n <= shown ? "currentColor" : "none"}
          />
        </button>
      ))}
      <span className={styles.starLabel}>
        {value > 0 ? `${value}/5` : "Pilih rating"}
      </span>
    </div>
  );
}

// ─────────────────────────────────────────────
// Component
// ─────────────────────────────────────────────

export default function TicketFeedbackPage({ loaderData }: Route.ComponentProps) {
  const { lookup, token, action } = loaderData as LoaderData;
  const ticket = lookup.ticket;

  const [mode, setMode] = useState<FeedbackAction>(
    lookup.action === "reopen" ? "reopen" : action
  );
  const [rating, setRating] = useState(0);
  const [comment, setComment] = useState("");
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [doneMessage, setDoneMessage] = useState<string | null>(null);

  const trackingHref = ticket ? `/ticket/${ticket.ticketCode}` : "/";

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ticket) return;
    if (mode === "satisfied" && (rating < 1 || rating > 5)) {
      setSubmitError("Mohon pilih rating bintang 1-5 terlebih dahulu.");
      return;
    }
    if (mode === "reopen" && !reason.trim()) {
      setSubmitError("Mohon isi alasan membuka kembali tiket.");
      return;
    }

    setSubmitting(true);
    setSubmitError(null);
    const res = await submitTicketFeedback(ticket.ticketCode, {
      token,
      action: mode,
      rating: mode === "satisfied" ? rating : rating > 0 ? rating : null,
      comment: comment.trim() || undefined,
      reason: mode === "reopen" ? reason.trim() : undefined,
    });
    setSubmitting(false);

    if (res.ok) {
      setDoneMessage(
        res.message ||
          (mode === "satisfied"
            ? "Terima kasih! Tiket Anda telah ditutup."
            : "Tiket dibuka kembali dan akan ditindaklanjuti.")
      );
    } else {
      setSubmitError(res.error || "Gagal mengirim feedback. Coba lagi.");
    }
  };

  // ── Error / not-found state ──
  if (!lookup.ok || !ticket) {
    const err = errorContent(lookup.httpStatus, lookup.error);
    return (
      <div className={styles.container}>
        <div className={styles.headerActions}>
          <Link to="/">
            <Button variant="outline" className={styles.backButton}>
              <Home className={styles.backIcon} />
              Back to Home
            </Button>
          </Link>
          <div className={styles.publicBadge}>Ticket Feedback</div>
        </div>
        <main className={styles.main}>
          <div className={styles.card}>
            <div className={styles.iconWrapError}>
              <AlertTriangle className={styles.iconError} />
            </div>
            <h1 className={styles.cardTitle}>{err.title}</h1>
            <p className={styles.cardText}>{err.body}</p>
            <Link to={ticket ? trackingHref : "/"} className={styles.linkButton}>
              {ticket ? "Lihat Status Tiket" : "Kembali ke Beranda"}
            </Link>
          </div>
        </main>
      </div>
    );
  }

  // ── Success state ──
  if (doneMessage) {
    return (
      <div className={styles.container}>
        <div className={styles.headerActions}>
          <Link to={trackingHref}>
            <Button variant="outline" className={styles.backButton}>
              <Home className={styles.backIcon} />
              Track Ticket
            </Button>
          </Link>
          <div className={styles.publicBadge}>Ticket Feedback</div>
        </div>
        <main className={styles.main}>
          <div className={styles.card}>
            <div className={styles.iconWrapSuccess}>
              <CheckCircle2 className={styles.iconSuccess} />
            </div>
            <h1 className={styles.cardTitle}>Feedback Terkirim</h1>
            <p className={styles.cardText}>{doneMessage}</p>
            <Link to={trackingHref} className={styles.linkButton}>
              Lihat Status Tiket
            </Link>
          </div>
        </main>
      </div>
    );
  }

  // ── Confirmation form ──
  return (
    <div className={styles.container}>
      <div className={styles.headerActions}>
        <Link to={trackingHref}>
          <Button variant="outline" className={styles.backButton}>
            <Home className={styles.backIcon} />
            Track Ticket
          </Button>
        </Link>
        <div className={styles.publicBadge}>Ticket Feedback</div>
      </div>

      <main className={styles.main}>
        <div className={styles.card}>
          <div className={styles.iconWrapInfo}>
            <ClipboardCheck className={styles.iconInfo} />
          </div>
          <h1 className={styles.cardTitle}>Tiket Anda Telah Diselesaikan</h1>

          <div className={styles.ticketBox}>
            <span className={styles.ticketCode}>{ticket.ticketCode}</span>
            <span className={styles.ticketTitleText}>{ticket.title}</span>
          </div>

          {ticket.resolutionSummary && (
            <div className={styles.resolutionBox}>
              <span className={styles.fieldLabel}>Ringkasan Penyelesaian</span>
              <p className={styles.resolutionText}>{ticket.resolutionSummary}</p>
            </div>
          )}

          {/* Mode toggle — dua aksi sama seperti tombol di email */}
          <div className={styles.modeRow}>
            <button
              type="button"
              className={`${styles.modeButton} ${mode === "satisfied" ? styles.modeActiveGreen : ""}`}
              onClick={() => setMode("satisfied")}
            >
              <CheckCircle2 className={styles.modeIcon} />
              Sudah Selesai
            </button>
            <button
              type="button"
              className={`${styles.modeButton} ${mode === "reopen" ? styles.modeActiveAmber : ""}`}
              onClick={() => setMode("reopen")}
            >
              <RotateCcw className={styles.modeIcon} />
              Belum Selesai — Buka Lagi
            </button>
          </div>

          <form onSubmit={handleSubmit} className={styles.form}>
            <div className={styles.fieldGroup}>
              <span className={styles.fieldLabel}>
                Rating {mode === "satisfied" ? "(wajib)" : "(opsional)"}
              </span>
              <StarRating value={rating} onChange={setRating} idPrefix="fb-star" />
            </div>

            {mode === "reopen" && (
              <div className={styles.fieldGroup}>
                <label htmlFor="fb-reason" className={styles.fieldLabel}>
                  Alasan Membuka Kembali (wajib)
                </label>
                <textarea
                  id="fb-reason"
                  className={styles.textarea}
                  rows={3}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="Jelaskan apa yang masih belum selesai…"
                  required
                />
              </div>
            )}

            <div className={styles.fieldGroup}>
              <label htmlFor="fb-comment" className={styles.fieldLabel}>
                Komentar (opsional)
              </label>
              <textarea
                id="fb-comment"
                className={styles.textarea}
                rows={3}
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                placeholder="Masukan tambahan untuk tim IT…"
              />
            </div>

            {submitError && (
              <p className={styles.errorText} role="alert">
                {submitError}
              </p>
            )}

            <Button
              type="submit"
              disabled={submitting}
              className={
                mode === "satisfied" ? styles.submitGreen : styles.submitAmber
              }
            >
              {submitting
                ? "Mengirim…"
                : mode === "satisfied"
                  ? "Konfirmasi — Tiket Selesai"
                  : "Konfirmasi — Buka Kembali Tiket"}
            </Button>

            <p className={styles.hintText}>
              {mode === "satisfied"
                ? "Dengan konfirmasi ini tiket akan ditutup (Closed)."
                : "Dengan konfirmasi ini tiket dibuka kembali dan SLA berjalan dari sisa waktu sebelumnya."}
            </p>
          </form>
        </div>
      </main>
    </div>
  );
}
