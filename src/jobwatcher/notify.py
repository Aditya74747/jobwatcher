"""Send alerts about new jobs: desktop pop-up, phone push (ntfy), Telegram, email."""

from __future__ import annotations

import base64
import hashlib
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
from .http import FetchError, NotReached, RoundOver, SitePaused, post_json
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

    def __init__(self, failed: list[tuple[Job, Exception]]) -> None:
        super().__init__(str(failed[-1][1]))
        self.failed = failed                   # each job with its own reason


def refused(e: Exception) -> bool:
    """The channel said no (403, 429) or still has to be left alone after that: it did not take the alert."""
    return isinstance(e, SitePaused) or getattr(e, "status", 0) in (403, 429)


def not_delivered(e: Exception) -> bool:
    """Certainly not delivered. False when nobody knows, such as after a timeout while waiting for the answer."""
    return refused(e) or isinstance(e, (NotReached, RoundOver)) or 400 <= getattr(e, "status", 0) < 500


class Notifier:
    name = "notifier"
    backup: Notifier | None = None             # gets what this channel refuses, and only that
    handed_over = 0                            # alerts that went to the backup instead
    in_doubt = 0                               # of those, the ones without an answer: perhaps not delivered

    def send(self, company: str, jobs: list[Job]) -> None:
        raise NotImplementedError


class PushStyle(Notifier):
    """Channels that show short pop-ups: one notification (with its own link) per job.

    Identical openings (same title and place, e.g. six "alternance" posts in Aramon) become one
    notification saying how many there are. Past MAX_SEPARATE different jobs in one round, the
    rest arrive in one more notification that still lists every job with its own link.
    """

    list_size = 0                              # most jobs in one such list; 0: no limit

    def send(self, company: str, jobs: list[Job]) -> None:
        groups: dict[tuple[str, str, str], list[Job]] = {}
        for job in jobs:
            groups.setdefault((job.employer.strip().casefold(), job.title.strip().casefold(), job.location.strip().casefold()), []).append(job)
        ordered = list(groups.values())
        failed: list[tuple[Job, Exception]] = []
        for same in ordered[:MAX_SEPARATE]:
            job = same[0]
            title, message = describe(company, job, openings=len(same))
            try:
                self.push(title, message, job.url)
            except Exception as e:  # noqa: BLE001 - the next job may still get through
                failed += [(j, e) for j in same]
        rest = ordered[MAX_SEPARATE:]
        size = self.list_size or len(rest) or 1
        for some in (rest[i:i + size] for i in range(0, len(rest), size)):
            try:
                self.push_list(f"{sum(len(g) for g in some)} more new jobs at {company}", [g[0] for g in some])
            except Exception as e:  # noqa: BLE001
                failed += [(j, e) for g in some for j in g]
        if failed:
            raise NotSent(failed)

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


def _sequence(*parts: str) -> str:
    """The same alert sent again (its first answer got lost) replaces the first one on the phone."""
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:24]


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
            "priority": self.priority, "sequence_id": _sequence(url, title, message.partition("\n")[0]),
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
                                "sequence_id": _sequence(*(j.url + j.title for j in jobs)),
                                "click": jobs[0].url}, headers=headers)


class Telegram(PushStyle):
    name = "telegram"
    list_size = 15                             # a message holds 4,096 characters

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.token = str(resolve_secret(cfg.get("bot_token") or ""))
        self.chat_id = str(resolve_secret(cfg.get("chat_id") or ""))
        if not self.token or not self.chat_id:
            raise ConfigError("[notify.telegram] needs bot_token and chat_id")

    def push(self, title: str, message: str, url: str) -> None:
        link = f'\n<a href="{html.escape(url, quote=True)}">Open job</a>' if url else ""
        self._post(f"<b>{html.escape(title[:200])}</b>\n{html.escape(message[:3000])}{link}")

    def push_list(self, title: str, jobs: list[Job]) -> None:
        lines = [f'• <a href="{html.escape(j.url, quote=True)}">{html.escape(j.title[:120])}</a>'
                 + (f" ({html.escape(j.location[:60])})" if j.location else "") + f" · {freshness(j)}" for j in jobs]
        self._post("\n".join([f"<b>{html.escape(title[:200])}</b>", *lines]))

    def _post(self, text: str) -> None:
        try:
            post_json(f"https://api.telegram.org/bot{self.token}/sendMessage", {
                "chat_id": self.chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}, once=True)
        except FetchError as e:                # the address holds the bot's token, and logs are public
            e.args = (str(e).replace(self.token, "<token>"),)
            raise e from None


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
    backup: Notifier | None = None
    for name, cfg in notify_cfg.items():
        if name not in _CHANNELS:
            raise ConfigError(f'Unknown notifier [notify.{name}]; use one of: {", ".join(_CHANNELS)}')
        if not cfg.get("enabled", False):
            continue
        cls = _CHANNELS[name]
        if cls is Desktop and not desktop_available():
            log.debug("No desktop here (server or GitHub Actions); skipping pop-up alerts")
            continue
        if cfg.get("backup"):                  # used only when ntfy refuses; without its secrets there is none
            try:
                backup = cls(cfg)
            except ConfigError as e:
                log.info("No backup channel: %s", e)
            continue
        notifiers.append(cls() if cls is Desktop else cls(cfg))
    for n in notifiers:
        if isinstance(n, Ntfy):
            n.backup = backup
    return notifiers


UNCLEAR = "?"   # after a channel's name in `unsent`: an earlier try may have arrived


def send_all(notifiers: list[Notifier], company: str, jobs: list[Job], unclear: bool = False) -> list[tuple[str, Job]]:
    """Send to every channel; one failing channel does not stop the others.
    Returns what could not be sent, as (channel, job), so it can be sent again later.

    A job goes to a channel or to its backup, never to both: the backup gets only what the channel
    certainly did not take. `unclear`: an earlier try may have arrived, so the backup gets none of it."""
    unsent: list[tuple[str, Job]] = []
    for n in notifiers:
        over: list[Job] = []
        for j, e in _try(n, company, jobs):
            if n.backup and refused(e) and not unclear:
                over.append(j)
            else:
                unsent.append((n.name + ("" if not_delivered(e) and not unclear else UNCLEAR), j))
        if over and n.backup:
            failed = _try(n.backup, company, over)
            unsent += [(n.name, j) for j, e in failed if not_delivered(e)]
            # No answer from the backup: it probably arrived, and it can't be taken back. Sent again it
            # would be there twice; the job is on the page of open jobs in any case.
            n.in_doubt += sum(not not_delivered(e) for _, e in failed)
            n.handed_over += len(over) - sum(not_delivered(e) for _, e in failed)
    return unsent


def _try(n: Notifier, company: str, jobs: list[Job]) -> list[tuple[Job, Exception]]:
    try:
        n.send(company, jobs)
    except NotSent as e:
        log.error("Could not send %s alert: %s", n.name, e)
        return e.failed
    except Exception as e:  # noqa: BLE001 - report and carry on
        log.error("Could not send %s alert: %s", n.name, e)
        return [(j, e) for j in jobs]
    return []
