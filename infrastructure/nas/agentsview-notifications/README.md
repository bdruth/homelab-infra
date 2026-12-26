# AgentsView standby notifications on DSM

The `HomelabAgentsViewNotices` package provides localized DSM desktop
notifications to `@administrators`. It adds an **AgentsView standby** entry
to the DSM administrator menu. The entry opens a static help page, and the
package runs no daemon or network listener.

Build the package with Python 3.

```sh
python3 build-package.py HomelabAgentsViewNotices-1.0.1-0001.spk
```

Install the package through DSM Package Center in an idle NAS window. Confirm
the package is started and its DSM application resolves the title and all
five preloaded notification bodies. Verify delivery to the administrators
group before releasing the monitor change.

The monitor records its current observation before delivery and retries
eligible alerts if delivery fails. To roll back, first revert the monitor
through the normal AgentsView service deployment, then uninstall the package
in Package Center.

See the [DSM desktop notification command](https://help.synology.com/developer-guide/synology_package/show_massage.html)
and [DSM application configuration](https://help.synology.com/developer-guide/integrate_dsm/config.html).
