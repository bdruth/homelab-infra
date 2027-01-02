"""Keep external WeeWX publisher intervals across engine reinitialization."""

from contextlib import closing
from pathlib import Path
import sqlite3
from threading import Event
import time

from weewx.restx import AbortedPost, FailedPost, StdAWEKAS, StdStationRegistry


STATE_PATH = "/var/lib/weewx/publisher-pacing.sqlite3"
BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
AWEKAS_MIN_SECONDS = 300
AWEKAS_RETRY_WAIT_SECONDS = 8


def boot_seconds():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def claim_awekas_request(state_path, boot_id, interval):
    """Return seconds until eligible, or atomically reserve the request."""
    with closing(sqlite3.connect(state_path, timeout=1)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        database.execute(
            "CREATE TABLE IF NOT EXISTS awekas_request_pacing "
            "(id INTEGER PRIMARY KEY CHECK (id = 1), boot_id TEXT NOT NULL, "
            "started REAL NOT NULL)"
        )
        previous = database.execute(
            "SELECT boot_id, started FROM awekas_request_pacing WHERE id = 1"
        ).fetchone()
        now = boot_seconds()
        # A request from a previous boot could have occurred just before reboot.
        earliest = previous[1] + interval if previous and previous[0] == boot_id else interval
        if now < earliest:
            return earliest - now
        database.execute(
            "INSERT INTO awekas_request_pacing VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET boot_id = excluded.boot_id, started = excluded.started",
            (boot_id, now),
        )
        return 0.0


def reserve_post(state_path, publisher, archive_time, interval):
    """Claim the next posting slot for a real archive record."""
    with closing(sqlite3.connect(state_path, timeout=1)) as database, database:
        database.execute(
            "CREATE TABLE IF NOT EXISTS publisher_posts "
            "(publisher TEXT PRIMARY KEY, archive_time INTEGER NOT NULL)"
        )
        result = database.execute(
            "INSERT INTO publisher_posts VALUES (?, ?) "
            "ON CONFLICT(publisher) DO UPDATE SET archive_time = excluded.archive_time "
            "WHERE excluded.archive_time - publisher_posts.archive_time >= ?",
            (publisher, archive_time, interval),
        )
        if result.rowcount == 1:
            return True, archive_time
        (last_time,) = database.execute(
            "SELECT archive_time FROM publisher_posts WHERE publisher = ?", (publisher,)
        ).fetchone()
        return False, last_time


class RememberPublisherSchedule:
    """Reuse the normal WeeWX upload and retries after claiming a posting slot."""

    state_path = STATE_PATH

    def __init__(self, engine, config_dict):
        super().__init__(engine, config_dict)
        thread = getattr(self, "archive_thread", None)
        if thread is None or not thread.post_interval:
            return

        post = thread.post_with_retries
        last_attempt = 0

        def paced_post(request, data=None):
            nonlocal last_attempt
            try:
                allowed, last_attempt = reserve_post(
                    self.state_path, thread.protocol_name, thread.lastpost, thread.post_interval
                )
            except sqlite3.Error as error:
                thread.lastpost = last_attempt
                raise AbortedPost("Could not record the publisher schedule") from error
            if not allowed:
                thread.lastpost = last_attempt
                raise AbortedPost("The publisher interval has not elapsed")
            return post(request, data)

        thread.post_with_retries = paced_post


class PacedAWEKAS(RememberPublisherSchedule, StdAWEKAS):
    """Pace both AWEKAS archive selection and actual request starts."""

    def __init__(self, engine, config_dict):
        self._request_stop = Event()
        super().__init__(engine, config_dict)
        thread = getattr(self, "archive_thread", None)
        if thread is None:
            return
        request_post = thread.post_request
        interval = max(AWEKAS_MIN_SECONDS, thread.post_interval or 0)
        last_started_archive = None

        def paced_request(request, data=None):
            nonlocal last_started_archive
            if self._request_stop.is_set():
                raise AbortedPost("AWEKAS publisher is stopping")
            archive_time = thread.lastpost
            # Give a fresh record time to reach the next ordinary request slot.
            # A transport retry may only use a slot that is already close.
            wait_budget = AWEKAS_RETRY_WAIT_SECONDS if archive_time == last_started_archive else interval
            deadline = boot_seconds() + wait_budget
            try:
                boot_id = BOOT_ID_PATH.read_text().strip()
                if not boot_id:
                    raise OSError("Boot identity is unavailable")
                while wait := claim_awekas_request(self.state_path, boot_id, interval):
                    if boot_seconds() + wait > deadline:
                        raise FailedPost("AWEKAS request deferred by minimum request spacing")
                    if self._request_stop.wait(wait):
                        raise AbortedPost("AWEKAS publisher is stopping")
            except (OSError, sqlite3.Error) as error:
                raise FailedPost("Could not record the AWEKAS request schedule") from error
            if self._request_stop.is_set():
                raise AbortedPost("AWEKAS publisher is stopping")
            last_started_archive = archive_time
            return request_post(request, data)

        thread.post_request = paced_request

    def shutDown(self):
        self._request_stop.set()
        super().shutDown()


class PacedStationRegistry(RememberPublisherSchedule, StdStationRegistry):
    """Keep the daily StationRegistry interval."""
