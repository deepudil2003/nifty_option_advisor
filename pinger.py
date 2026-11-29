"""External pinger: the thing that actually starts an intraday session.

WHY THIS EXISTS
---------------
GitHub's own ``schedule:`` trigger on this repo queues work but hands it to a
runner 7-9 hours late (data/run_log.jsonl: the 03:22/03:42 UTC ticks executed at
12:04Z and 11:55Z - after the close). A ``workflow_dispatch`` run, by contrast,
is picked up within seconds. So something *outside* GitHub has to make that POST
at 09:00 IST, and this script is that something.

It runs on the machine that is already on during market hours (``--install-task``
registers a Windows Task Scheduler job for 08:55), stays resident until the EOD
slot, and dispatches:

  09:00  cover_session=true  -> one run polls from the open to the 15:30 close,
                                sending Telegram signals and letting
                                paper180_engine manage the paper trades
  09:10  retry, only if the 09:00 dispatch never reached GitHub
  09:25  last retry
  15:35  a cheap 10-minute run -> end-of-day summary + Paper180 report, in case
                                the cover run died mid-session

No broker, no order placement: a dispatch only tells GitHub to poll.

SETUP - PICK ONE
----------------
A. CLOUD CRON (this one - the laptop can be off)
   A free scheduled-request service makes the POST from its own servers.
   cron-job.org, Mon-Fri, every job with header ``Authorization: Bearer <PAT>``
   and ``Accept: application/vnd.github+json``:
     09:00 IST  body {"ref":"main","inputs":{"cover_session":"true"}}
     09:20 IST  body {"ref":"main","inputs":{}}   (safety net, cheap)
     15:35 IST  body {"ref":"main","inputs":{"loop_seconds":"600","poll_interval":"60"}}
   The PAT still has to exist (fine-grained, repo nifty_option_advisor,
   Actions: Read and write); it lives in the cron service's header field.

B. THIS SCRIPT ON A MACHINE THAT IS ON
   1. Put the PAT in ``.pinger_token`` next to this file (gitignored) or in
      the ``GH_PAT`` environment variable. It is only ever sent in the
      Authorization header and is never printed or logged.
   2. ``python pinger.py --check``         proves the token can see the workflow
   3. ``python pinger.py --install-task``  daily 08:55 task; it then runs itself
      ...or just leave ``python pinger.py`` running in a terminal for today.
      A scheduler that fires once at 09:00 can instead call ``--once``.

USEFUL FLAGS
------------
  --once               dispatch one cover run now if the session is still on
  --short              with --once: send the ~80-minute rationed run instead
  --dry-run            simulate the whole day, print every action, no network
  --now HH:MM          start the simulation at another time (tests late starts)
  --test               dispatch one immediate run with test_mode=true
  --no-eod             skip the 15:35 safety dispatch
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

try:  # part of the repo; fall back to weekdays only
    from holidays import is_trading_day
except Exception:  # pragma: no cover
    def is_trading_day(d):
        return d.weekday() < 5

REPO = os.getenv("GH_REPO", "deepudil2003/nifty_option_advisor")
WORKFLOW = os.getenv("GH_WORKFLOW", "nifty_monitor.yml")
REF = os.getenv("GH_REF", "main")
API = "https://api.github.com"

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, ".pinger_token")
LOG_PATH = os.path.join(HERE, "logs", "pinger.log")
TASK_NAME = "NiftyMonitorPinger_0855"

# The close is 15:30 IST; the last useful moment to start a cover run is well
# before that, and after 15:00 the EOD dispatch below is the cheaper answer.
COVER_WINDOW_END = (15, 0)
DAY_END = (15, 40)


def _ist_now():
    """Current IST wall clock as a naive datetime (this machine may not be in IST).

    Every scheduling decision in the monitor is expressed in IST, so the pinger
    converts once here rather than trusting the host clock's timezone.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=5, minutes=30)


def _log(message, error=False):
    stamp = _ist_now().strftime("%Y-%m-%d %H:%M:%S")
    line = "%s IST %s%s" % (stamp, "ERROR " if error else "", message)
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:
        pass  # logging must never break the dispatch


def _token():
    for name in ("GH_PAT", "GITHUB_PAT", "GH_TOKEN"):
        value = (os.getenv(name) or "").strip()
        if value:
            return value, "environment variable %s" % name
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r", encoding="utf-8") as handle:
            value = handle.read().strip()
        if value:
            return value, TOKEN_FILE
    return "", ""


def _http(method, path, token, payload=None):
    """Returns (status, body). status 0 means the request never got an answer."""
    url = API + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "nifty-pinger",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:500]
    except Exception as exc:  # DNS, timeout, proxy...
        return 0, str(exc)


def _last_run(token):
    status, body = _http(
        "GET", "/repos/%s/actions/workflows/%s/runs?per_page=1" % (REPO, WORKFLOW), token)
    if status != 200:
        return "could not read run history (HTTP %s)" % status
    try:
        runs = json.loads(body).get("workflow_runs", [])
    except Exception:
        return "could not parse run history"
    if not runs:
        return "no runs yet"
    run = runs[0]
    return "latest run %s: %s / %s (created %s)" % (
        run.get("id"), run.get("status"), run.get("conclusion"), run.get("created_at"))


def _dispatch(payload, token, dry_run=False, label="", when=""):
    """POST the dispatch endpoint. True only when GitHub accepted the request."""
    at = (when + " IST ") if when else ""
    if dry_run:
        _log("%swould dispatch %s -> inputs %s" % (at, label, json.dumps(payload)))
        return True
    body = {"ref": REF, "inputs": payload}
    status, text = _http(
        "POST", "/repos/%s/actions/workflows/%s/dispatches" % (REPO, WORKFLOW), token, body)
    if status in (201, 204):
        _log("%sdispatched %s (HTTP %s); %s" % (at, label, status, _last_run(token)))
        return True
    hint = ""
    if status in (401, 403):
        hint = " - token missing, expired or without Actions: write"
    elif status == 404:
        hint = " - repo/workflow not found or the token cannot see it"
    _log("%sdispatch FAILED %s: HTTP %s %s%s" % (at, label, status, text, hint), error=True)
    return False


def _payload(kind):
    if kind in ("cover", "cover_retry"):
        return {"cover_session": "true"}
    return {"loop_seconds": "600", "poll_interval": "60"}


def _events(with_eod):
    events = [
        {"at": (9, 0), "name": "market open cover run", "kind": "cover"},
        {"at": (9, 10), "name": "cover retry 1", "kind": "cover_retry"},
        {"at": (9, 25), "name": "cover retry 2", "kind": "cover_retry"},
    ]
    if with_eod:
        events.append({"at": (15, 35), "name": "end-of-day safety run", "kind": "eod"})
    return events


class _SimClock:
    """Dry-run clock: sleeping advances the simulated time instead of waiting."""

    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += timedelta(seconds=max(30, int(seconds)))
        return None


def run_day(token, dry_run=False, with_eod=True, now_fn=None, sleep_fn=None,
            start=None):
    """Run one trading day's dispatch schedule.

    Returns 0 when the session was covered (or the day was not a trading day)
    and 1 when every cover attempt failed - a red exit keeps a silent failure
    from looking like a quiet market, the same rule the monitor itself follows.
    """
    if dry_run:
        clock = _SimClock(start or datetime.combine(date.today(), datetime.min.time())
                          .replace(hour=8, minute=50))
        now_fn, sleep_fn = clock, clock.sleep
    now_fn = now_fn or _ist_now
    sleep_fn = sleep_fn or time.sleep

    today = now_fn().date()
    if not is_trading_day(today):
        _log("%s is not an NSE trading day - pinger idle." % today.isoformat())
        return 0

    events = _events(with_eod)
    covered = False
    end = now_fn().replace(hour=DAY_END[0], minute=DAY_END[1], second=0, microsecond=0)
    _log("pinger up for %s (%s); GitHub trigger for %s/%s"
         % (today.isoformat(), "dry run" if dry_run else "live", REPO, WORKFLOW))

    while events:
        now = now_fn()
        if now >= end:
            break
        event = events[0]
        hour, minute = event["at"]
        due_at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

        if now < due_at:
            sleep_fn(min(30, (due_at - now).total_seconds()))
            continue

        events.pop(0)

        if event["kind"] == "cover_retry" and covered:
            _log("%s skipped - the session is already covered." % event["name"])
            continue
        if event["kind"] in ("cover", "cover_retry"):
            cover_end = now.replace(hour=COVER_WINDOW_END[0], minute=COVER_WINDOW_END[1],
                                    second=0, microsecond=0)
            if now > cover_end:
                _log("%s skipped - too late to cover a session that closes at 15:30."
                     % event["name"])
                continue

        ok = _dispatch(_payload(event["kind"]), token, dry_run=dry_run,
                       label=event["name"], when=now.strftime("%H:%M"))
        if ok and event["kind"] in ("cover", "cover_retry"):
            covered = True

    if not covered:
        _log("no cover run was dispatched today - no intraday signals will be sent.",
             error=True)
        return 1
    _log("pinger done for %s." % today.isoformat())
    return 0


def dispatch_once(token, now_fn=None, dry_run=False, short=False):
    """One-shot cover dispatch for a scheduler that cannot stay resident.

    A cloud cron (or any scheduler that only fires once a day) calls this at
    09:00; the resident loop above is for machines that are on all session.
    Returns 0 when a cover run was sent, 1 when it was needed but rejected.
    """
    now = (now_fn or _ist_now)()
    if not is_trading_day(now.date()):
        _log("%s is not an NSE trading day - nothing to dispatch." % now.date().isoformat())
        return 0
    minutes = now.hour * 60 + now.minute
    cover_end = COVER_WINDOW_END[0] * 60 + COVER_WINDOW_END[1]
    if minutes > cover_end:
        _log("%s IST is past the %02d:%02d cover cut-off - not starting a session."
             % (now.strftime("%H:%M"), COVER_WINDOW_END[0], COVER_WINDOW_END[1]),
             error=True)
        return 1
    if minutes < 9 * 60:
        _log("%s IST is before the open - dispatch at 09:00 instead."
             % now.strftime("%H:%M"))
        return 0
    # ``short`` is for the private-repo minute allowance: an 80-minute run
    # instead of the whole session, which is what ~1,850 min/month buys.
    payload = {"loop_seconds": "4800"} if short else _payload("cover")
    label = "rationed session run" if short else "market open cover run"
    ok = _dispatch(payload, token, dry_run=dry_run, label=label,
                   when=now.strftime("%H:%M"))
    return 0 if ok else 1


def check(token):
    status, body = _http(
        "GET", "/repos/%s/actions/workflows/%s" % (REPO, WORKFLOW), token)
    if status != 200:
        print("Cannot read %s/%s: HTTP %s %s" % (REPO, WORKFLOW, status, body))
        if status in (401, 403):
            print("The token is missing, expired or lacks Actions: Read.")
        elif status == 404:
            print("The token cannot see this repo/workflow (fine-grained tokens "
                  "must list the repository explicitly).")
        return 2
    try:
        info = json.loads(body)
    except Exception:
        print("Unexpected response from GitHub.")
        return 2
    print("OK: workflow '%s' (state: %s)" % (info.get("name"), info.get("state")))
    print(_last_run(token))
    return 0


def install_task():
    if os.name != "nt":
        print("--install-task is Windows only; use cron on other platforms.")
        return 2
    script = os.path.abspath(__file__)
    python = sys.executable
    xml = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Dispatches the Nifty monitor workflow at the 09:00 IST open</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T08:55:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <DaysInterval>1</DaysInterval>
        <WeeksInterval>1</WeeksInterval>
        <DaysOfWeek><Monday /><Tuesday /><Wednesday /><Thursday /><Friday /></DaysOfWeek>
      </ScheduleByWeek>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <ExecutionTimeLimit>PT8H</ExecutionTimeLimit>
  </Settings>
  <Actions>
    <Exec>
      <Command>"%s"</Command>
      <Arguments>"%s"</Arguments>
      <WorkingDirectory>%s</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
""" % (python, script, HERE)
    xml_path = os.path.join(HERE, "_pinger_task.xml")
    with open(xml_path, "w", encoding="utf-16") as handle:
        handle.write(xml)
    try:
        result = subprocess.run(
            ["schtasks", "/Create", "/TN", TASK_NAME, "/XML", xml_path, "/F"],
            capture_output=True, text=True)
    finally:
        try:
            os.remove(xml_path)
        except OSError:
            pass
    if result.returncode != 0:
        print("schtasks failed:\n%s\n%s" % (result.stdout, result.stderr))
        return 1
    print("Installed scheduled task %s: Mon-Fri 08:55 local time." % TASK_NAME)
    print("It runs: \"%s\" \"%s\"" % (python, script))
    print("Remove it with: schtasks /Delete /TN %s /F" % TASK_NAME)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="simulate the day and print actions without calling GitHub")
    parser.add_argument("--now", default="",
                        help="with --dry-run: simulated start time, e.g. 11:05")
    parser.add_argument("--date", default="",
                        help="with --dry-run: simulated date, e.g. 2026-11-30")
    parser.add_argument("--no-eod", action="store_true", help="skip the 15:35 dispatch")
    parser.add_argument("--once", action="store_true",
                        help="dispatch a single cover run now, then exit")
    parser.add_argument("--short", action="store_true",
                        help="with --once: dispatch the rationed ~80-minute run instead")
    parser.add_argument("--test", action="store_true",
                        help="dispatch one immediate test run (test_mode=true)")
    parser.add_argument("--check", action="store_true",
                        help="verify the token can see the workflow, then exit")
    parser.add_argument("--install-task", action="store_true",
                        help="register the Windows Task Scheduler job for 08:55")
    args = parser.parse_args(argv)

    if args.install_task:
        return install_task()

    token, source = _token()

    if args.dry_run:
        start = None
        day = date.today()
        if args.date:
            day = datetime.strptime(args.date, "%Y-%m-%d").date()
        hour, minute = 8, 50
        if args.now:
            parsed = datetime.strptime(args.now, "%H:%M")
            hour, minute = parsed.hour, parsed.minute
        start = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)
        print("(dry run - nothing is sent to GitHub)")
        if args.once:
            return dispatch_once("", now_fn=lambda: start, dry_run=True, short=args.short)
        return run_day("", dry_run=True, with_eod=not args.no_eod, start=start)

    if not token:
        print("No token. Put a fine-grained PAT (Actions: Read and write) in %s "
              "or set GH_PAT.\nRun `python pinger.py --check` once it is there."
              % TOKEN_FILE)
        return 2
    print("Using token from %s." % source)

    if args.check:
        return check(token)

    if args.test:
        ok = _dispatch({"test_mode": "true", "loop_seconds": "300", "poll_interval": "60"},
                       token, label="manual test run")
        return 0 if ok else 1

    if args.once:
        return dispatch_once(token, short=args.short)

    return run_day(token, with_eod=not args.no_eod)


if __name__ == "__main__":
    sys.exit(main())
