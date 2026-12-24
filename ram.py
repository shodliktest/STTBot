"""Ilova egallagan RAM'ni o'lchaydi va chegaraga yaqinlashganda adminni ogohlantiradi.

Limit tartibi: secrets `RAM_LIMIT_MB` -> konteyner (cgroup) limiti -> 2700 MB
(Streamlit Community Cloud hujjatidagi taxminiy maksimum).
"""
from __future__ import annotations

import asyncio
import os
import time

ALERT_PERCENT = 80      # shu foizdan boshlab adminga xabar
RESET_PERCENT = 70      # shundan pastga tushsa, keyingi oshish yana darhol xabar qilinadi
ALERT_COOLDOWN = 15 * 60
CHECK_INTERVAL = 5      # Whisper paytidagi cho'qqini ko'rish uchun tez-tez o'lchanadi
DEFAULT_LIMIT_MB = 2700
CGROUP = "/sys/fs/cgroup"
MB = 1024 * 1024

peak_mb = 0             # bot ishga tushgandan beri eng yuqori qiymat


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _cgroup_limit_mb() -> int:
    for path in (f"{CGROUP}/memory.max", f"{CGROUP}/memory/memory.limit_in_bytes"):
        value = _read(path).strip()
        if value.isdigit() and int(value) < 64 * 1024 * MB:  # "cheksiz" qiymatlar hisobga olinmaydi
            return int(value) // MB
    return 0


def _cgroup_used_mb() -> int:
    """Konteynerdagi ishchi xotira (bo'shatsa bo'ladigan fayl keshisiz)."""
    for current, stat, key in (
        (f"{CGROUP}/memory.current", f"{CGROUP}/memory.stat", "inactive_file"),
        (f"{CGROUP}/memory/memory.usage_in_bytes", f"{CGROUP}/memory/memory.stat", "total_inactive_file"),
    ):
        value = _read(current).strip()
        if value.isdigit():
            cache = next((int(l.split()[1]) for l in _read(stat).splitlines() if l.startswith(key + " ")), 0)
            return max(0, int(value) - cache) // MB
    return 0


def _rss_mb(pid: int) -> int:
    for line in _read(f"/proc/{pid}/status").splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) // 1024
    return 0


def _process_tree_mb() -> int:
    """Shu jarayon va uning bolalari (Whisper, ffmpeg)."""
    parents: dict[int, int] = {}
    for name in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if name.isdigit():
            stat = _read(f"/proc/{name}/stat")
            if ")" in stat:
                parents[int(name)] = int(stat.rsplit(")", 1)[1].split()[1])
    tree = {os.getpid()}
    while True:
        extra = {pid for pid, ppid in parents.items() if ppid in tree} - tree
        if not extra:
            break
        tree |= extra
    return sum(_rss_mb(pid) for pid in tree)


def usage(limit_override: int = 0) -> dict:
    global peak_mb
    cgroup_limit = _cgroup_limit_mb()
    limit = limit_override or cgroup_limit or DEFAULT_LIMIT_MB
    used = (_cgroup_used_mb() if cgroup_limit else 0) or _process_tree_mb()
    peak_mb = max(peak_mb, used)
    source = "secrets" if limit_override else "konteyner" if cgroup_limit else "Streamlit taxminiy limiti"
    return {"used": used, "limit": limit, "percent": round(used * 100 / limit), "peak": peak_mb, "source": source}


def report(info: dict, busy: bool, queued: int) -> str:
    filled = min(10, round(info["percent"] / 10))
    icon = "🔴" if info["percent"] >= ALERT_PERCENT else "🟡" if info["percent"] >= RESET_PERCENT else "🟢"
    return (
        f"🧠 <b>RAM holati</b>\n\n"
        f"{icon} <code>{'█' * filled}{'░' * (10 - filled)}</code> <b>{info['percent']}%</b>\n"
        f"Band: <b>{info['used']} MB</b> / {info['limit']} MB\n"
        f"Eng yuqori: {info['peak']} MB\n"
        f"Limit manbasi: {info['source']}\n\n"
        f"⚙️ Hozir: {'audio qayta ishlanmoqda' if busy else 'bo‘sh'}\n"
        f"⏳ Navbatda: {queued} ta\n"
        f"🕒 {time.strftime('%H:%M:%S', time.gmtime(time.time() + 5 * 3600))}"
    )


class Alert:
    """80% dan oshganda bir marta, baland qolsa har 15 daqiqada qayta signal beradi."""

    def __init__(self) -> None:
        self.last: float | None = None

    def should_send(self, percent: int, now: float) -> bool:
        if percent < RESET_PERCENT:
            self.last = None
        if percent < ALERT_PERCENT or (self.last is not None and now - self.last < ALERT_COOLDOWN):
            return False
        self.last = now
        return True


async def monitor(send, state, limit_override: int = 0) -> None:
    """`send(matn)` — adminga yuborish, `state()` — (band, navbat soni)."""
    alert = Alert()
    while True:
        try:
            info = usage(limit_override)
            if alert.should_send(info["percent"], time.monotonic()):
                await send(f"⚠️ <b>Diqqat: RAM {info['percent']}% band!</b>\n\n" + report(info, *state()))
        except Exception as e:
            print(f"RAM monitor error: {e}")
        await asyncio.sleep(CHECK_INTERVAL)
