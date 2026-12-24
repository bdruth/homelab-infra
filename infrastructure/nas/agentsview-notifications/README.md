# AgentsView standby notifications on DSM

The `HomelabAgentsViewNotices` package registers one DSM desktop notification
template. The standby systemd monitor still runs outside the package and
delivers to the DSM administrators group using the registered
`HomelabAgentsViewStandby` key. The package adds no daemon, network listener,
credential, or backup scheduler task.

Build the package from this directory with Python 3.

```sh
python3 build-package.py HomelabAgentsViewNotices-1.0.0-0001.spk
```

Install the local package through DSM Package Center and confirm it is started
before deploying the matching AgentsView monitor. The package uses DSM's
`sysnotify` resource to register the template while it is active. Stopping
or uninstalling the package unregisters the template. The monitor preserves
its current observation and an eligible undelivered warning if DSM delivery
fails.

See the [Synology notification resource documentation](https://help.synology.com/developer-guide/resource_acquisition/sysnotify.html)
and the [DSM 7 package layout](https://help.synology.com/developer-guide/synology_package/introduction.html).
