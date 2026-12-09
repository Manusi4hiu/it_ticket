import { useEffect, useState } from "react";
import { BellRing, X } from "lucide-react";
import { toast } from "sonner";
import { getAuthToken } from "~/services/api.service";
import { getPushStatus, subscribePushDetailed } from "~/services/push.service";
import styles from "./push-enable-banner.module.css";

const DISMISS_KEY = "push-enable-banner-dismissed";

/**
 * Banner pengingat aktivasi push untuk staff yang sudah login.
 * - Hanya muncul bila user login (ada token), push didukung browser,
 *   dan perangkat ini belum berlangganan push.
 * - Tombol "Aktifkan" menjalankan alur subscribe yang sama dengan
 *   lonceng notifikasi (subscribePushDetailed).
 * - Ditunda ("Nanti saja") hanya menyembunyikan banner untuk sesi ini
 *   (sessionStorage) — banner muncul lagi pada login berikutnya selama
 *   push belum aktif.
 * - Bila izin notifikasi sudah diblokir browser (permission "denied"),
 *   banner menampilkan panduan mengaktifkan lewat pengaturan situs.
 */
export function PushEnableBanner() {
  const [visible, setVisible] = useState(false);
  const [denied, setDenied] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined") return;
    if (!getAuthToken()) return;
    try {
      if (sessionStorage.getItem(DISMISS_KEY)) return;
    } catch {
      // sessionStorage tidak tersedia — tetap tampilkan banner.
    }
    let active = true;
    void (async () => {
      const status = await getPushStatus();
      if (!active || !status.supported || status.subscribed) return;
      setDenied(status.permission === "denied");
      setVisible(true);
    })();
    return () => {
      active = false;
    };
  }, []);

  const dismiss = () => {
    try {
      sessionStorage.setItem(DISMISS_KEY, "1");
    } catch {
      // Abaikan — banner cukup disembunyikan untuk render ini.
    }
    setVisible(false);
  };

  const enable = async () => {
    setBusy(true);
    const res = await subscribePushDetailed();
    setBusy(false);
    if (res.ok) {
      toast.success("Notifications enabled", {
        description: "You'll receive push alerts even when app is closed.",
      });
      setVisible(false);
      return;
    }
    if (res.reason === "permission_denied") {
      setDenied(true);
    }
    toast.error("Failed to enable notifications", {
      description: res.message || "Check browser permission settings.",
    });
  };

  if (!visible) return null;

  return (
    <div className={styles.banner} role="region" aria-label="Pengingat notifikasi push">
      <div className={styles.content}>
        <BellRing className={styles.icon} aria-hidden />
        <div className={styles.texts}>
          {denied ? (
            <>
              <p className={styles.title}>Notifikasi diblokir browser</p>
              <p className={styles.desc}>
                Buka pengaturan situs di browser, izinkan Notifikasi untuk
                it-ticket.ani.co.id, lalu muat ulang halaman ini.
              </p>
            </>
          ) : (
            <>
              <p className={styles.title}>Notifikasi push belum aktif</p>
              <p className={styles.desc}>
                Aktifkan agar tiket baru langsung muncul di HP kamu, walau
                aplikasi sedang ditutup.
              </p>
            </>
          )}
        </div>
      </div>
      <div className={styles.actions}>
        {!denied && (
          <button
            type="button"
            className={styles.enableBtn}
            onClick={() => void enable()}
            disabled={busy}
          >
            {busy ? "Mengaktifkan…" : "Aktifkan"}
          </button>
        )}
        <button
          type="button"
          className={styles.dismissBtn}
          onClick={dismiss}
          aria-label="Nanti saja"
        >
          <X size={16} aria-hidden />
        </button>
      </div>
    </div>
  );
}
