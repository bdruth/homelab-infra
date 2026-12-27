# MagLit on Beelink

Install this Compose override alongside the existing private
`/etc/docker/compose/maglit/docker-compose.yml`. The base file supplies the
existing Firestore configuration. The override pins the release and connects
the backend to nginx on `authelia_net` through its internal DNS alias.

Before starting `docker-compose@maglit.service`, render the pair with
`docker compose config` and check that MagLit has no published host ports.
Verify the two nginx site files with `nginx -t` before reloading nginx.
Updates to the reverse proxy sites use the manual rollout path for
`services/authelia-proxy`.

The public `lh-show.me` site serves short links and the assets and password
verification used by protected links. MagLit link management stays behind
Authelia at `maglit.cusack-ruth.name`.
