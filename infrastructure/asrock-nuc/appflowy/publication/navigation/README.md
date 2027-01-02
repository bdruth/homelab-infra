# Public page navigation

On Web 0.18.4 the desktop drawer and its folders have separate preferences.
Mobile uses a different component with an initially collapsed folder.
The Asrock gateway inserts an import map before module loading only on
published HTML under the configured namespace. It points two modules at
versioned aliases with a different initial state for General. The signed-in
editor and the original cached modules are unchanged.

General opens by default on wide screens. Desktop remembers a visitor's
explicit collapse. Mobile keeps the top menu closed until tapped, with
General already expanded inside. A visitor can still toggle the folder.
This change has no effect on publication permissions.

## Recovery

After configuring the [reader](../refresh/README.md), obtain the Public
namespace from its private configuration. Read the existing signed-out
`/api/workspace/published-outline/{namespace}` response and match the
top-level General child by name. Use its `view_id` as `GENERAL_ID`.
From this directory, render the original private gateway into a new file.

```sh
umask 077
python3 render.py "$NAMESPACE" "$GENERAL_ID" < original.conf > candidate.conf
```

Review the diff. Follow the [gateway procedure](../../README.md) to test
and reload the candidate in place. Roll back by removing the three added
locations together. Verify that login and other namespaces receive no
navigation import map.

The module filenames and substitution strings are specific to this build.
Recheck them after any Web upgrade. Bump both alias URLs and their import
map entries on changes because browsers cache static assets for 30 days.
The mobile folder receives no variant prop in this release, so it checks
the publication path and General UUID. Desktop also checks the Publish variant.

## Verify

Use Playwright Core with WebKit installed. Pass a public page URL and
the exact title of a different page under General. The test opens isolated
contexts, blocks third-party requests and follows a link after exercising
the toggles. It uses the pinned build's menu position and selectors.

```sh
node check.cjs "$PUBLIC_URL" "$OTHER_PAGE_TITLE"
```
