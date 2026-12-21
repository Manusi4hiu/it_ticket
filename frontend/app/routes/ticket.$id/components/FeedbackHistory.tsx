/**
 * FeedbackHistory.tsx
 *
 * Riwayat feedback submitter per siklus resolve (rating, komentar, alasan
 * reopen, status). Hanya untuk staff view — data `feedbacks` memang tidak
 * dikirim ke publik oleh backend.
 */

import { Star, MessageSquareHeart } from "lucide-react";
import type { TicketFeedback } from "~/services/ticket.service";
import { formatDate } from "~/utils/date";
import styles from "../style.module.css";

interface FeedbackHistoryProps {
  feedbacks: TicketFeedback[];
}

const STATUS_LABEL: Record<string, string> = {
  pending: "Awaiting Response",
  satisfied: "Satisfied",
  reopened: "Reopened",
  auto_closed: "Auto-Closed",
};

export function FeedbackHistory({ feedbacks }: FeedbackHistoryProps) {
  if (!feedbacks || feedbacks.length === 0) return null;

  return (
    <div className={styles.section} id="feedback">
      <div className={styles.sectionHeader}>
        <h2 className={styles.sectionTitle}>
          <MessageSquareHeart className={styles.sectionIcon} />
          Submitter Feedback
        </h2>
      </div>

      <div className={styles.sectionContent}>
        <div className={styles.timeline}>
          {feedbacks.map((fb) => (
            <div key={fb.id} className={styles.timelineItem}>
              <div className={styles.timelineContent}>
                <div className={styles.timelineHeader}>
                  <span className={styles.timelineAuthor}>
                    {STATUS_LABEL[fb.status] || fb.status}
                  </span>
                  <span className={styles.timelineTime}>
                    {fb.submittedAt
                      ? formatDate(fb.submittedAt)
                      : fb.createdAt
                        ? formatDate(fb.createdAt)
                        : ""}
                  </span>
                </div>

                {fb.rating != null && (
                  <div className={styles.feedbackStars}>
                    {[1, 2, 3, 4, 5].map((n) => (
                      <Star
                        key={n}
                        size={15}
                        className={
                          n <= (fb.rating || 0)
                            ? styles.feedbackStarFilled
                            : styles.feedbackStarEmpty
                        }
                        fill={n <= (fb.rating || 0) ? "currentColor" : "none"}
                      />
                    ))}
                    <span className={styles.feedbackRatingText}>
                      {fb.rating}/5
                    </span>
                  </div>
                )}

                {fb.comment && (
                  <div className={styles.timelineText}>{fb.comment}</div>
                )}
                {fb.reopenReason && (
                  <div className={styles.timelineText}>
                    <strong>Reopen reason:</strong> {fb.reopenReason}
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
