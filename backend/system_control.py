import os
import platform
import re
import subprocess
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from typing import Any, Dict, Optional

import psutil

BOOT_TIME = psutil.boot_time()

KNOWN_SITES = {
    "youtube": ("YouTube", "https://www.youtube.com"),
    "google": ("Google", "https://www.google.com"),
    "github": ("GitHub", "https://github.com"),
    "gmail": ("Gmail", "https://mail.google.com"),
    "chatgpt": ("ChatGPT", "https://chatgpt.com"),
    "spotify": ("Spotify", "https://open.spotify.com"),
    "netflix": ("Netflix", "https://www.netflix.com"),
    "reddit": ("Reddit", "https://www.reddit.com"),
    "wikipedia": ("Wikipedia", "https://www.wikipedia.org"),
    "twitter": ("X / Twitter", "https://x.com"),
    "x": ("X / Twitter", "https://x.com"),
    "whatsapp": ("WhatsApp Web", "https://web.whatsapp.com"),
    "stackoverflow": ("Stack Overflow", "https://stackoverflow.com"),
    "stack overflow": ("Stack Overflow", "https://stackoverflow.com"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com"),
    "maps": ("Google Maps", "https://maps.google.com"),
    "google maps": ("Google Maps", "https://maps.google.com"),
    "drive": ("Google Drive", "https://drive.google.com"),
    "news": ("Google News", "https://news.google.com"),
}

WINDOWS_APPS = {
    "notepad": ("Notepad", ["notepad.exe"]),
    "calculator": ("Calculator", ["calc.exe"]),
    "calc": ("Calculator", ["calc.exe"]),
    "explorer": ("File Explorer", ["explorer.exe"]),
    "file explorer": ("File Explorer", ["explorer.exe"]),
    "files": ("File Explorer", ["explorer.exe"]),
    "cmd": ("Command Prompt", ["cmd.exe", "/c", "start", "cmd.exe"]),
    "command prompt": ("Command Prompt", ["cmd.exe", "/c", "start", "cmd.exe"]),
    "terminal": ("Windows Terminal", ["cmd.exe", "/c", "start", "powershell.exe"]),
    "powershell": ("PowerShell", ["cmd.exe", "/c", "start", "powershell.exe"]),
    "task manager": ("Task Manager", ["taskmgr.exe"]),
    "paint": ("MS Paint", ["mspaint.exe"]),
    "control panel": ("Control Panel", ["control.exe"]),
    "snipping tool": ("Snipping Tool", ["snippingtool.exe"]),
    "settings": ("Windows Settings", ["cmd.exe", "/c", "start", "ms-settings:"]),
    "vs code": ("Visual Studio Code", ["cmd.exe", "/c", "code"]),
    "vscode": ("Visual Studio Code", ["cmd.exe", "/c", "code"]),
    "chrome": ("Google Chrome", ["cmd.exe", "/c", "start", "chrome"]),
    "edge": ("Microsoft Edge", ["cmd.exe", "/c", "start", "msedge"]),
    "spotify": ("Spotify", ["cmd.exe", "/c", "start", "", "spotify:"]),
}


_PROC_CACHE: Dict[str, Any] = {"ts": 0.0, "procs": []}


def get_system_telemetry(include_procs: bool = False) -> Dict[str, Any]:
    """Collect real-time Windows PC hardware and OS telemetry (skips heavy process enumeration by default)."""
    cpu_total = psutil.cpu_percent(interval=None)
    cpu_cores = psutil.cpu_percent(interval=None, percpu=True)
    mem = psutil.virtual_memory()

    try:
        disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:\\"))
        disk_percent = disk.percent
        disk_used_gb = round(disk.used / (1024**3), 1)
        disk_total_gb = round(disk.total / (1024**3), 1)
    except Exception:
        disk_percent, disk_used_gb, disk_total_gb = 0.0, 0.0, 0.0

    battery_info = {"percent": 100, "plugged": True, "present": False}
    try:
        bat = psutil.sensors_battery()
        if bat is not None:
            battery_info = {
                "percent": int(round(bat.percent)),
                "plugged": bool(bat.power_plugged),
                "present": True,
            }
    except Exception:
        pass

    net = psutil.net_io_counters()
    net_sent_mb = round(net.bytes_sent / (1024**2), 1) if net else 0.0
    net_recv_mb = round(net.bytes_recv / (1024**2), 1) if net else 0.0

    uptime_seconds = int(time.time() - BOOT_TIME)
    hours, remainder = divmod(uptime_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    uptime_str = f"{hours:02d}:{minutes:02d}:{seconds:02d}"

    now_ts = time.time()
    if include_procs and now_ts - _PROC_CACHE["ts"] > 5.0:
        try:
            procs = []
            for p in psutil.process_iter(["name", "memory_percent"]):
                try:
                    info = p.info
                    if info["name"] and info["memory_percent"] is not None:
                        procs.append(
                            {
                                "name": info["name"][:20],
                                "mem": round(info["memory_percent"], 1),
                            }
                        )
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            procs.sort(key=lambda x: x["mem"], reverse=True)
            _PROC_CACHE["procs"] = procs[:4]
            _PROC_CACHE["ts"] = now_ts
        except Exception:
            pass
    top_procs = _PROC_CACHE["procs"]

    now = datetime.now()
    return {
        "cpu": {
            "total": round(cpu_total, 1),
            "cores": [round(c, 1) for c in cpu_cores[:8]],
            "count": psutil.cpu_count(logical=True) or 4,
        },
        "ram": {
            "percent": round(mem.percent, 1),
            "used_gb": round(mem.used / (1024**3), 1),
            "total_gb": round(mem.total / (1024**3), 1),
        },
        "disk": {
            "percent": round(disk_percent, 1),
            "used_gb": disk_used_gb,
            "total_gb": disk_total_gb,
        },
        "battery": battery_info,
        "network": {
            "sent_mb": net_sent_mb,
            "recv_mb": net_recv_mb,
        },
        "system": {
            "os": f"{platform.system()} {platform.release()}",
            "hostname": platform.node(),
            "uptime": uptime_str,
            "time_local": now.strftime("%I:%M:%S %p"),
            "date_local": now.strftime("%A, %B %d, %Y"),
        },
        "processes": top_procs,
    }


def open_website(target: str) -> Dict[str, Any]:
    """Open a known website or direct domain in the user's browser without inheriting server sockets."""
    key = target.strip().lower()
    if key in KNOWN_SITES:
        name, url = KNOWN_SITES[key]
    elif "." in key and " " not in key:
        url = key if key.startswith("http") else f"https://{key}"
        name = key
    else:
        q = urllib.parse.quote_plus(target)
        url = f"https://www.google.com/search?q={q}"
        name = f"Google Search ({target})"

    try:
        subprocess.Popen(
            ["cmd.exe", "/c", "start", "", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        opened_host = True
    except Exception:
        opened_host = False

    return {
        "type": "open_url",
        "name": name,
        "url": url,
        "opened_on_host": opened_host,
    }


def search_web(query: str, engine: str = "google") -> Dict[str, Any]:
    """Perform a Google or YouTube search and open it in the browser without inheriting server sockets."""
    q = urllib.parse.quote_plus(query.strip())
    if engine.lower() == "youtube":
        url = f"https://www.youtube.com/results?search_query={q}"
        label = f"YouTube: {query}"
    else:
        url = f"https://www.google.com/search?q={q}"
        label = f"Google: {query}"

    try:
        subprocess.Popen(
            ["cmd.exe", "/c", "start", "", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        opened_host = True
    except Exception:
        opened_host = False

    return {
        "type": "search",
        "engine": engine,
        "query": query,
        "label": label,
        "url": url,
        "opened_on_host": opened_host,
    }


def _ensure_media_uia_play(target_app: str, delay_sec: float = 2.4) -> None:
    """
    In a daemon thread, wait for YouTube tab or Spotify Desktop to finish rendering and ensure playback starts
    WITHOUT clicking Pause if it is already auto-playing (inspects Windows UI Automation Play button name).
    """
    import threading

    def _worker() -> None:
        time.sleep(delay_sec)
        app_l = target_app.lower()
        if app_l == "youtube":
            ps_cmd = (
                "Add-Type -AssemblyName UIAutomationClient; "
                "$root=[System.Windows.Automation.AutomationElement]::RootElement; "
                "$wins=$root.FindAll([System.Windows.Automation.TreeScope]::Children,[System.Windows.Automation.Condition]::TrueCondition); "
                "foreach($w in $wins){ try{$n=$w.Current.Name; if($n -and $n -match 'YouTube'){ "
                "$cPlay=New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty,'Play (k)'); "
                "$btn=$w.FindFirst([System.Windows.Automation.TreeScope]::Descendants,$cPlay); "
                "if(-not $btn){ $c2=New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty,'Play keyboard shortcut k'); $btn=$w.FindFirst([System.Windows.Automation.TreeScope]::Descendants,$c2); } "
                "if($btn){ try{ $p=$btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern); $p.Invoke(); break }catch{} } "
                "} }catch{} }"
            )
        else:
            ps_cmd = (
                "Add-Type -AssemblyName UIAutomationClient; "
                "$root=[System.Windows.Automation.AutomationElement]::RootElement; "
                "for($attempt=0;$attempt -lt 6;$attempt++){ "
                "$wins=$root.FindAll([System.Windows.Automation.TreeScope]::Children,[System.Windows.Automation.Condition]::TrueCondition); "
                "$done=$false; "
                "foreach($w in $wins){ try{$n=$w.Current.Name; if($n -and $n -match 'Spotify'){ "
                "$btns=$w.FindAll([System.Windows.Automation.TreeScope]::Descendants,(New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button))); "
                "foreach($b in $btns){ $bn=$b.Current.Name; if($bn -and $bn -match '^Play(\\s|$)' -and $bn -notmatch 'Now Playing|Device|Connect|Queue'){ try{ $b.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); $done=$true; break }catch{} } } "
                "} }catch{} if($done){break} } if($done){break} Start-Sleep -Milliseconds 900 }"
            )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=8.0,
            )
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


def play_on_youtube(query: str) -> Dict[str, Any]:
    """Resolve top YouTube video over IPv4, open direct watch?v=...&autoplay=1, and ensure zero-click playback."""
    import httpx

    clean_q = query.strip() or "relaxing music"
    q_encoded = urllib.parse.quote_plus(clean_q)
    search_url = f"https://www.youtube.com/results?search_query={q_encoded}"
    watch_url = search_url
    vid = ""
    resolved_title = clean_q

    try:
        with httpx.Client(
            transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0") if False else httpx.HTTPTransport(local_address="0.0.0.0"),
            timeout=4.5,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                "Accept-Language": "en-US,en;q=0.9",
            },
        ) as c:
            r = c.get(search_url)
            if r.status_code == 200:
                m_ids = re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', r.text)
                if m_ids:
                    vid = m_ids[0]
                    watch_url = f"https://www.youtube.com/watch?v={vid}&autoplay=1"
                m_t = re.search(r'"title":\{"runs":\[\{"text":"([^"]{3,80})"\}', r.text)
                if m_t:
                    resolved_title = m_t.group(1)
    except Exception:
        watch_url = search_url

    try:
        subprocess.Popen(
            ["cmd.exe", "/c", "start", "", watch_url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        opened_host = True
        if vid:
            _ensure_media_uia_play("youtube", delay_sec=2.8)
    except Exception:
        opened_host = False

    return {
        "type": "play_youtube",
        "engine": "youtube",
        "query": clean_q,
        "video_id": vid,
        "title": resolved_title,
        "label": f"Playing on YouTube: {resolved_title}",
        "url": watch_url,
        "opened_on_host": opened_host,
    }


def play_on_spotify(query: str) -> Dict[str, Any]:
    """Launch Spotify Desktop on the requested track/artist and trigger automatic playback without manual clicking."""
    import httpx

    clean_q = (query or "").strip()
    is_generic = not clean_q or clean_q.lower() in {"music", "song", "songs", "spotify", "track", "playlist"}
    spotify_exe = os.path.expandvars(r"%APPDATA%\Spotify\Spotify.exe")
    has_desktop = os.path.exists(spotify_exe)
    cover_url = ""
    track_label = clean_q or "Spotify Music"

    if not is_generic:
        try:
            with httpx.Client(transport=httpx.HTTPTransport(local_address="0.0.0.0"), timeout=3.0) as c:
                r = c.get("https://itunes.apple.com/search", params={"term": clean_q, "limit": 1, "entity": "song"})
                if r.status_code == 200:
                    res = (r.json().get("results") or [])
                    if res:
                        track_label = f"{res[0].get('artistName', '')} - {res[0].get('trackName', clean_q)}".strip(" -")
                        cover_url = res[0].get("artworkUrl100", "")
        except Exception:
            pass

    if has_desktop:
        uri = "spotify:" if is_generic else f"spotify:search:{urllib.parse.quote(clean_q)}"
        try:
            subprocess.Popen(
                ["cmd.exe", "/c", "start", "", uri],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if is_generic:
                def _resume_sp():
                    time.sleep(2.0)
                    _tap_vk(0xB3, 1)
                import threading
                threading.Thread(target=_resume_sp, daemon=True).start()
            else:
                _ensure_media_uia_play("spotify", delay_sec=2.1)
            opened_host = True
        except Exception:
            opened_host = False
        url = f"https://open.spotify.com/search/{urllib.parse.quote(clean_q)}" if clean_q else "https://open.spotify.com"
    else:
        url = f"https://open.spotify.com/search/{urllib.parse.quote(clean_q)}" if clean_q else "https://open.spotify.com"
        subprocess.Popen(
            ["cmd.exe", "/c", "start", "", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        opened_host = True

    return {
        "type": "play_spotify",
        "engine": "spotify",
        "query": clean_q or "music",
        "title": track_label,
        "cover": cover_url,
        "label": f"Playing on Spotify: {track_label}",
        "url": url,
        "opened_on_host": opened_host,
    }


def launch_windows_app(app_key: str) -> Optional[Dict[str, Any]]:
    """Launch a whitelisted Windows application safely."""
    key = app_key.strip().lower()
    matched = None
    for candidate, (friendly_name, cmd) in WINDOWS_APPS.items():
        if key == candidate or candidate in key:
            matched = (friendly_name, cmd)
            break

    if not matched:
        return None

    friendly_name, cmd = matched
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return {
            "type": "launch_app",
            "app": friendly_name,
            "status": "LAUNCHED",
        }
    except Exception as exc:
        return {
            "type": "launch_app",
            "app": friendly_name,
            "status": f"ERROR ({exc})",
        }


CLOSEABLE_APP_PROCESSES = {
    "spotify": ("Spotify", ["Spotify.exe", "SpotifyMigrator.exe", "SpotifyWebHelper.exe"]),
    "calculator": ("Calculator", ["CalculatorApp.exe", "calc.exe"]),
    "calc": ("Calculator", ["CalculatorApp.exe", "calc.exe"]),
    "notepad": ("Notepad", ["Notepad.exe", "notepad.exe"]),
    "paint": ("MS Paint", ["mspaint.exe"]),
    "task manager": ("Task Manager", ["Taskmgr.exe"]),
    "cmd": ("Command Prompt", ["cmd.exe"]),
    "command prompt": ("Command Prompt", ["cmd.exe"]),
}


def is_app_running(app_name: str) -> bool:
    """Check in real time via psutil whether any Windows process or window for app_name is active."""
    needle = (app_name or "").strip().lower()
    if not needle:
        return False
    try:
        for p in psutil.process_iter(["name"]):
            pname = (p.info.get("name") or "").lower()
            if needle in pname:
                return True
    except Exception:
        pass
    return False


def _tap_vk(vk_code: int, count: int = 1) -> None:
    """Send a hardware virtual key code instantly via Windows user32.dll (<1ms)."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        for _ in range(max(1, count)):
            user32.keybd_event(vk_code, 0, 0, 0)
            user32.keybd_event(vk_code, 0, 2, 0)
    except Exception:
        pass


def control_system_volume(action: str, level: Optional[int] = None) -> Dict[str, Any]:
    """
    Control Windows master speaker volume in <10ms using hardware VK codes:
    0xAD = Volume Mute, 0xAE = Volume Down, 0xAF = Volume Up (each step is 2%).
    """
    act = action.lower().strip()
    if level is not None:
        clamped = max(0, min(100, int(level)))
        _tap_vk(0xAE, 50)
        if clamped > 0:
            _tap_vk(0xAF, max(1, round(clamped / 2)))
        return {"type": "volume_control", "action": "set", "level": clamped}
    if act in ("mute", "unmute", "toggle_mute"):
        _tap_vk(0xAD, 1)
        return {"type": "volume_control", "action": act}
    if act in ("up", "louder", "increase", "raise"):
        _tap_vk(0xAF, 6)  # +12%
        return {"type": "volume_control", "action": "up"}
    if act in ("down", "lower", "quieter", "decrease", "softer"):
        _tap_vk(0xAE, 6)  # -12%
        return {"type": "volume_control", "action": "down"}
    return {"type": "volume_control", "action": act}


def control_media_playback(action: str) -> Dict[str, Any]:
    """
    Control system-wide media / YouTube / Spotify playback in <2ms:
    0xB3 = Play/Pause, 0xB2 = Stop, 0xB0 = Next Track, 0xB1 = Previous Track.
    """
    act = action.lower().strip()
    if act in ("next", "skip"):
        _tap_vk(0xB0, 1)
    elif act in ("previous", "prev", "back"):
        _tap_vk(0xB1, 1)
    elif act in ("stop",):
        _tap_vk(0xB2, 1)
    else:
        _tap_vk(0xB3, 1)
    return {"type": "media_control", "action": act}


def close_app_or_tab(target: str) -> Dict[str, Any]:
    """
    Safely close a Windows application (including Spotify Desktop/UWP) or a background YouTube/browser tab
    without ever closing the J.A.R.V.I.S. / N.O.R.A. Executive HUD window.
    """
    low = target.lower().strip()

    for key, (friendly, exes) in CLOSEABLE_APP_PROCESSES.items():
        if key in low:
            _tap_vk(0xB2, 1)
            for exe in exes:
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/IM", exe, "/T"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        timeout=2.0,
                    )
                except Exception:
                    pass
            try:
                for p in psutil.process_iter(["name", "pid"]):
                    pname = (p.info.get("name") or "").lower()
                    if key in pname:
                        try:
                            p.kill()
                        except Exception:
                            pass
            except Exception:
                pass
            if key == "spotify":
                # Also close any open.spotify.com browser tab if open
                _close_browser_tab_by_hint("spotify")
            still_up = is_app_running(key)
            return {
                "type": "close_target",
                "target": friendly,
                "status": "STILL_RUNNING" if still_up else "CLOSED",
            }

    # Stop any playing media first
    _tap_vk(0xB2, 1)

    # Locate any visible non-HUD browser window (e.g., YouTube tab or matching song keyword) and close that tab via Ctrl+W
    hint = "youtube"
    for tok in re.findall(r"[a-z0-9]{2,}", low):
        if tok not in {"close", "shut", "exit", "quit", "kill", "stop", "tutup", "matikan", "tab", "window", "music", "song", "video", "browser", "the", "that", "about", "talk", "mean"}:
            hint = tok
            break
    closed_window_title = _close_browser_tab_by_hint(hint)

    return {
        "type": "close_target",
        "target": closed_window_title or "YouTube / Active Media Tab",
        "status": "CLOSED" if closed_window_title else "MEDIA_STOPPED",
    }


def _close_browser_tab_by_hint(hint: str = "youtube") -> Optional[str]:
    """Close a visible non-HUD browser tab prioritizing window titles matching hint (or YouTube)."""
    closed_window_title = None
    hint_l = (hint or "youtube").lower()
    try:
        import ctypes
        user32 = ctypes.windll.user32
        jarvis_hwnd = user32.GetForegroundWindow()
        target_hwnds = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum_cb(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title_str = buf.value
                    t_low = title_str.lower()
                    if "j.a.r.v.i.s" not in t_low and "n.o.r.a" not in t_low and any(
                        k in t_low for k in (hint_l, "youtube", "spotify", "google", "edge", "chrome")
                    ):
                        target_hwnds.append((hwnd, title_str))
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        target_hwnds.sort(key=lambda x: (0 if hint_l in x[1].lower() else (1 if "youtube" in x[1].lower() else 2)))

        if target_hwnds:
            yt_hwnd, yt_title = target_hwnds[0]
            closed_window_title = yt_title
            user32.SetForegroundWindow(yt_hwnd)
            time.sleep(0.06)
            user32.keybd_event(0x11, 0, 0, 0)
            user32.keybd_event(0x57, 0, 0, 0)
            user32.keybd_event(0x57, 0, 2, 0)
            user32.keybd_event(0x11, 0, 2, 0)
            time.sleep(0.05)
            if jarvis_hwnd:
                user32.SetForegroundWindow(jarvis_hwnd)
    except Exception:
        pass
    return closed_window_title


def take_system_screenshot() -> Dict[str, Any]:
    """Capture the Windows screen to the user's Pictures folder in <350ms."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    pictures_dir = os.path.join(os.path.expanduser("~"), "Pictures")
    os.makedirs(pictures_dir, exist_ok=True)
    out_path = os.path.join(pictures_dir, f"JARVIS_Capture_{ts}.png")
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
        "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); "
        f"$bmp.Save('{out_path}'); $g.Dispose(); $bmp.Dispose()"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=3.0,
        )
        return {"type": "screenshot", "path": out_path, "status": "CAPTURED"}
    except Exception as exc:
        return {"type": "screenshot", "path": out_path, "status": f"ERROR ({exc})"}
