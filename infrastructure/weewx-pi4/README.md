# WeeWX export maintenance

The WeeWX Pi records weather in MariaDB once a minute. Its InfluxDB writer
uses the existing restricted account for the pre-created `weewx` database.
Grafana’s configured reader can verify new `record` timestamps without
reading or exposing the writer credential.

## InfluxDB extension

`influx-create-database.patch` applies to the installed weewx-influx 0.17
from [upstream 28595e8][influx-upstream]. The original `influx.py` SHA-256 is
`8e8a08625f0a2307b8c83cb675a9efe5e3b565aeeb4bbc6f7877fae812792085`.
The extension needs to parse `create_database` as a Boolean because WeeWX
loads the configured `False` as text. Keep database creation disabled.

Apply the patch to a copy of `/etc/weewx/bin/user/influx.py` after verifying
the original hash. Test with text and Boolean values for both true and false.
For a newer extension release, check whether upstream already parses the
option before rebasing the patch.

## External publishers

Keep the `WOW` stanza in `/etc/weewx/weewx.conf` with `enable = false`.
The [Met Office closed WOW][wow]. Preserve the configured AWEKAS interval and
StationRegistry schedule. Use `log_success = true` in those two stanzas so
their ordinary scheduled submissions can be verified from the WeeWX journal.
Automatic submissions remain tied to real station observations.

Keep private copies of both original files and retain their ownership and
permissions. Install the validated copies and restart only `weewx.service`.
Confirm new MariaDB archive rows, matching InfluxDB timestamps, working MQTT
and no new database-creation errors. Check the next normal AWEKAS submission
and the next daily StationRegistry update. If archive capture or local exports
fail, restore both original files and restart the unit again.

[influx-upstream]: https://github.com/matthewwall/weewx-influx/tree/28595e873bb97b9c407e449f87748f5e68211abf
[wow]: https://wow.metoffice.gov.uk/

### Publisher timing across engine restarts

WeeWX reinitializes its publisher threads after a Vantage driver I/O error.
The new threads otherwise treat the next archive record as their first post.
Install `publisher_pacing.py` under `/etc/weewx/bin/user/` and replace
`weewx.restx.StdAWEKAS` and `weewx.restx.StdStationRegistry` in
`restful_services` with `user.publisher_pacing.PacedAWEKAS` and
`user.publisher_pacing.PacedStationRegistry`. Preserve the two publishers'
existing settings.

The extension records an attempted archive timestamp per publisher in
`/var/lib/weewx/publisher-pacing.sqlite3`. AWEKAS also records request starts against
the Linux boot clock. The gate covers retries and enforces at least 300 seconds
between requests. A fresh archive record can wait up to one configured request
interval, with a minimum interval of 300 seconds. A retry waits up to eight
seconds. Shutdown interrupts an eligibility wait. On first installation, seed each
publisher from its most recent actual attempt in the journal before activating
the extension. Keep the database across service restarts and upgrades.

Verify ordinary archive ingestion and each publisher on its existing cadence.
Restore the saved `restful_services` configuration for rollback.
