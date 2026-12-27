"""Send alerts about new jobs: desktop pop-up, phone push (ntfy), Telegram, email."""

from __future__ import annotations

import base64
import html
import logging
import os
import smtplib
import ssl
import subprocess
import sys
from email.message import EmailMessage
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from .alert_text import describe, freshness
from .config import ConfigError, resolve_secret
from .http import post_json
from .models import Job

log = logging.getLogger(__name__)

# Up to this many different new jobs at one company get one notification each (each with its own
# link); any beyond that come in one extra notification that lists each job with its link.
MAX_SEPARATE = 10


def _line(job: Job) -> str:
    text = f"{job.title} – {job.employer}" if job.employer else job.title
    if job.location:
        text += f" ({job.location})"
    return f"{text} · {freshness(job)}"


class NotSent(Exception):
    """Some of the jobs could not be sent; the others were."""

    def __init__(self, jobs: list[Job], reason: Exception) -> None:
        super().__init__(str(reason))
        self.jobs = jobs


class Notifier:
    name = "notifier"

    def send(self, company: str, jobs: list[Job]) -> None:
        raise NotImplementedError


class PushStyle(Notifier):
    """Channels that show short pop-ups: one notification (with its own link) per job.

    Identical openings (same title and place, e.g. six "alternance" posts in Aramon) become one
    notification saying how many there are. Past MAX_SEPARATE different jobs in one round, the
    rest arrive in one more notification that still lists every job with its own link.
    """

    def send(self, company: str, jobs: list[Job]) -> None:
        groups: dict[tuple[str, str, str], list[Job]] = {}
        for job in jobs:
            groups.setdefault((job.employer.strip().casefold(), job.title.strip().casefold(), job.location.strip().casefold()), []).append(job)
        ordered = list(groups.values())
        failed: list[Job] = []
        reason: Exception | None = None
        for same in ordered[:MAX_SEPARATE]:
            job = same[0]
            title, message = describe(company, job, openings=len(same))
            try:
                self.push(title, message, job.url)
            except Exception as e:  # noqa: BLE001 - the next job may still get through
                failed += same
                reason = e
        rest = ordered[MAX_SEPARATE:]
        if rest:
            try:
                self.push_list(f"{sum(len(g) for g in rest)} more new jobs at {company}", [g[0] for g in rest])
            except Exception as e:  # noqa: BLE001
                failed += [j for g in rest for j in g]
                reason = e
        if reason:
            raise NotSent(failed, reason)

    def push(self, title: str, message: str, url: str) -> None:
        raise NotImplementedError

    def push_list(self, title: str, jobs: list[Job]) -> None:
        """One notification listing several jobs, each with its own link."""
        lines = [f"• {_line(j)}\n  {j.url}" for j in jobs]
        self.push(title, "\n".join(lines), jobs[0].url)


class Desktop(PushStyle):
    name = "desktop"
    # Windows shows toasts only for a registered app; PowerShell's own id is always present.
    _APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

    def push(self, title: str, message: str, url: str) -> None:
        if sys.platform == "win32":
            self._windows(title, message, url)
        elif sys.platform == "darwin":
            script = f'display notification {_applescript(message)} with title {_applescript(title)}'
            subprocess.run(["osascript", "-e", script], check=True, timeout=30)
        else:
            subprocess.run(["notify-send", title, message], check=True, timeout=30)

    def _windows(self, title: str, message: str, url: str) -> None:
        def x(s: str) -> str:
            return xml_escape(s, {'"': "&quot;", "'": "&apos;"})

        actions = ""
        launch = ""
        if url:
            launch = f' activationType="protocol" launch="{x(url)}"'
            actions = (f'<actions><action content="Open job" activationType="protocol" '
                       f'arguments="{x(url)}"/></actions>')
        toast = (
            f'<toast{launch} scenario="reminder"><visual><binding template="ToastGeneric">'
            f"<text>{x(title)}</text><text>{x(message)}</text>"
            f"</binding></visual>{actions}"
            '<audio src="ms-winsoundevent:Notification.Default"/></toast>'
        )
        script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
            "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
            f"$xml.LoadXml(@'\n{toast}\n'@)\n"
            "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml\n"
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{self._APP_ID}').Show($toast)\n"
        )
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-EncodedCommand", encoded],
            capture_output=True, text=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "PowerShell could not show the notification")


def _applescript(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Ntfy(PushStyle):
    """Push to your phone through the free ntfy app (https://ntfy.sh)."""

    name = "ntfy"

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.topic = str(resolve_secret(cfg.get("topic") or ""))
        if not self.topic:
            raise ConfigError("[notify.ntfy] needs a topic")
        self.server = str(cfg.get("server") or "https://ntfy.sh").rstrip("/")
        self.token = resolve_secret(cfg.get("token")) if cfg.get("token") else None
        self.priority = int(cfg.get("priority", 4))

    def push(self, title: str, message: str, url: str) -> None:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else None
        payload: dict[str, Any] = {
            "topic": self.topic, "title": title, "message": message,
            "priority": self.priority,
        }
        if url:
            payload["click"] = url
            payload["actions"] = [{"action": "view", "label": "Open job", "url": url}]
        post_json(self.server, payload, headers=headers)

    def push_list(self, title: str, jobs: list[Job]) -> None:
        def md(text: str) -> str:
            return text.replace("[", "(").replace("]", ")")
        lines = [f"- [{md(j.title)}]({j.url})" + (f" – {md(j.employer)}" if j.employer else "")
                 + (f" ({md(j.location)})" if j.location else "") + f" · {freshness(j)}" for j in jobs]
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else None
        post_json(self.server, {"topic": self.topic, "title": title, "message": "\n".join(lines),
                                "markdown": True, "priority": self.priority,
                                "click": jobs[0].url}, headers=headers)


class Telegram(Notifier):
    name = "telegram"

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.token = str(resolve_secret(cfg.get("bot_token") or ""))
        self.chat_id = str(resolve_secret(cfg.get("chat_id") or ""))
        if not self.token or not self.chat_id:
            raise ConfigError("[notify.telegram] needs bot_token and chat_id")

    def send(self, company: str, jobs: list[Job]) -> None:
        head = f"<b>{len(jobs)} new job{'s' if len(jobs) != 1 else ''} at {html.escape(company)}</b>"
        lines = []
        for j in jobs:
            loc = f" ({html.escape(j.location)})" if j.location else ""
            lines.append(f'• <a href="{html.escape(j.url, quote=True)}">{html.escape(j.title)}</a>{loc} · {freshness(j)}')
        # Telegram messages are limited to 4096 characters.
        chunk = head
        for line in lines:
            if len(chunk) + len(line) + 1 > 4000:
                self._post(chunk)
                chunk = ""
            chunk = f"{chunk}\n{line}" if chunk else line
        if chunk:
            self._post(chunk)

    def _post(self, text: str) -> None:
        post_json(
            f"https://api.telegram.org/bot{self.token}/sendMessage",
            {"chat_id": self.chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
        )


class Email(Notifier):
    name = "email"

    def __init__(self, cfg: dict[str, Any]) -> None:
        try:
            self.host = str(cfg["smtp_host"])
            self.port = int(cfg.get("smtp_port", 465))
            self.username = str(resolve_secret(cfg["username"]))
            self.password = str(resolve_secret(cfg["password"]))
            self.to = cfg["to"] if isinstance(cfg["to"], list) else [cfg["to"]]
        except KeyError as e:
            raise ConfigError(f"[notify.email] needs {e.args[0]}") from e
        self.sender = str(cfg.get("from") or self.username)

    def send(self, company: str, jobs: list[Job]) -> None:
        msg = EmailMessage()
        msg["Subject"] = (f"New job at {company}: {jobs[0].title}" if len(jobs) == 1
                          else f"{len(jobs)} new jobs at {company}")
        msg["From"] = self.sender
        msg["To"] = ", ".join(self.to)
        msg.set_content("\n\n".join(f"{_line(j)}\n{j.url}" for j in jobs))
        items = "".join(
            f'<li><a href="{html.escape(j.url, quote=True)}">{html.escape(j.title)}</a>'
            f'{" — " + html.escape(j.location) if j.location else ""} · {freshness(j)}</li>'
            for j in jobs
        )
        msg.add_alternative(f"<p>New at <b>{html.escape(company)}</b>:</p><ul>{items}</ul>", subtype="html")
        context = ssl.create_default_context()
        if self.port == 465:
            with smtplib.SMTP_SSL(self.host, self.port, context=context, timeout=30) as s:
                s.login(self.username, self.password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(self.host, self.port, timeout=30) as s:
                s.starttls(context=context)
                s.login(self.username, self.password)
                s.send_message(msg)


def desktop_available() -> bool:
    """False on servers and CI runners, where a pop-up has nowhere to appear."""
    if os.environ.get("CI") or os.environ.get("JOBWATCHER_NO_DESKTOP"):
        return False
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


_CHANNELS = {"desktop": Desktop, "ntfy": Ntfy, "telegram": Telegram, "email": Email}


def build(notify_cfg: dict[str, dict[str, Any]]) -> list[Notifier]:
    notifiers: list[Notifier] = []
    for name, cfg in notify_cfg.items():
        if name not in _CHANNELS:
            raise ConfigError(f'Unknown notifier [notify.{name}]; use one of: {", ".join(_CHANNELS)}')
        if not cfg.get("enabled", False):
            continue
        cls = _CHANNELS[name]
        if cls is Desktop and not desktop_available():
            log.debug("No desktop here (server or GitHub Actions); skipping pop-up alerts")
            continue
        notifiers.append(cls() if cls is Desktop else cls(cfg))
    return notifiers


def send_all(notifiers: list[Notifier], company: str, jobs: list[Job]) -> list[tuple[str, Job]]:
    """Send to every channel; one failing channel does not stop the others.
    Returns what could not be sent, as (channel, job), so it can be sent again later."""
    unsent: list[tuple[str, Job]] = []
    for n in notifiers:
        try:
            n.send(company, jobs)
        except Exception as e:  # noqa: BLE001 - report and carry on
            log.error("Could not send %s alert: %s", n.name, e)
            unsent += [(n.name, j) for j in (e.jobs if isinstance(e, NotSent) else jobs)]
    return unsent
