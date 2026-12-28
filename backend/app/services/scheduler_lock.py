"""Singleton scheduler antar-proses (satu worker gunicorn saja yang menjalankan).

MASALAH: backend berjalan sebagai beberapa worker gunicorn; setiap worker
memanggil create_app() sehingga thread scheduler (SLA, break auto-end,
feedback auto-close, holiday cron) hidup di SEMUA worker. Advisory lock di
dalam tick mencegah kerja dobel untuk sebagian scheduler, tetapi semua
worker tetap bangun dan query berkala, menambah antrean di 8 slot request.

SOLUSI: file lock (flock) per nama scheduler. Hanya proses yang memegang
lock yang menjalankan loop scheduler; proses lain menunggu dan mencoba
lagi berkala. Bila worker pemegang lock mati/restart, lock terlepas
otomatis oleh OS dan worker lain mengambil alih dalam <=30 detik —
restart-safe tanpa konfigurasi per-worker dan tanpa env flag.

Di platform tanpa fcntl (Windows dev) loop dijalankan langsung.
"""
import os
import re
import tempfile
import threading
import time

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

RETRY_SECONDS = 30


def _lock_path(name: str) -> str:
    safe = re.sub(r'[^A-Za-z0-9_.-]+', '-', name)
    lock_dir = os.environ.get('SCHEDULER_LOCK_DIR') or tempfile.gettempdir()
    return os.path.join(lock_dir, f'it-ticket-scheduler-{safe}.lock')


def _try_acquire(name: str):
    """Return file object pemegang lock, atau None bila proses lain memegangnya."""
    if fcntl is None:
        return object()  # tanpa flock: anggap selalu pemegang (dev 1 proses)
    fd = open(_lock_path(name), 'a+')
    try:
        fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fd.close()
        return None
    return fd


def _release(fd) -> None:
    if fcntl is None or fd is None:
        return
    try:
        fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        fd.close()
    except Exception:
        pass


def run_scheduler_singleton(name: str, thread_name: str, loop_fn) -> threading.Thread:
    """Jalankan loop_fn() hanya di satu proses; proses lain siaga mengambil alih.

    loop_fn adalah loop scheduler yang sudah ada (umumnya tak pernah kembali).
    Bila loop_fn kembali/raise, lock dilepas dan dicoba lagi setelah jeda,
    sehingga scheduler tidak mati permanen karena satu kegagalan.
    """

    def _supervisor():
        while True:
            fd = _try_acquire(name)
            if fd is None:
                time.sleep(RETRY_SECONDS)
                continue
            threading.current_thread().name = thread_name
            try:
                loop_fn()
            except Exception as exc:  # loop scheduler tidak boleh membunuh supervisor
                print(f"[SCHEDULER] {name} berhenti karena error: {exc}; mencoba lagi.")
            finally:
                _release(fd)
            time.sleep(RETRY_SECONDS)

    thread = threading.Thread(
        target=_supervisor, name=f'SchedWait-{name}'[:15], daemon=True
    )
    thread.start()
    return thread
