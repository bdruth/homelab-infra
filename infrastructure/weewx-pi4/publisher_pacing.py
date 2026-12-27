"""Keep external WeeWX publisher intervals across engine reinitialization."""

from contextlib import closing
import sqlite3

from weewx.restx import AbortedPost, StdAWEKAS, StdStationRegistry


STATE_PATH = "/var/lib/weewx/publisher-pacing.sqlite3"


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
    """Keep the configured AWEKAS interval."""


class PacedStationRegistry(RememberPublisherSchedule, StdStationRegistry):
    """Keep the daily StationRegistry interval."""
