# Asrock Vulkan library resolution

Ubuntu Mesa's Radeon Vulkan driver requires the Wayland client symbol
`wl_fixes_interface`. Asrock's older AMD bundle provides an earlier library
under `/opt/amdgpu`. The loader rule selects Ubuntu's `libwayland-client.so.0`
for new processes. The alias follows Ubuntu's package-managed SONAME symlink.

Install the rule on `asrock-nuc` from this directory after confirming that
`libwayland-client0` is installed and the two destination paths are available.

```sh
(
    set -eu
    test "$(hostname -s)" = asrock-nuc
    test -r /usr/lib/x86_64-linux-gnu/libwayland-client.so.0
    test ! -e /etc/ld.so.conf.d/16-asrock-prefer-ubuntu-wayland.conf
    test ! -e /usr/local/lib/asrock-preferred-wayland
    sudo install -d -m 0755 /usr/local/lib/asrock-preferred-wayland
    sudo ln -s /usr/lib/x86_64-linux-gnu/libwayland-client.so.0 \
        /usr/local/lib/asrock-preferred-wayland/libwayland-client.so.0
    sudo install -m 0644 16-asrock-prefer-ubuntu-wayland.conf /etc/ld.so.conf.d/
    sudo ldconfig -X
)
```

Check that `ldconfig -p` lists the Ubuntu alias first for
`libwayland-client.so.0`. Verify normal RADV and software Vulkan execution and
an FFmpeg VA-API encode and decode. Existing or newly launched applications
can still select a specific library through their own loader settings.

To roll back, remove the rule and its alias, then rebuild the cache.

```sh
sudo rm -f /etc/ld.so.conf.d/16-asrock-prefer-ubuntu-wayland.conf
sudo rm -f /usr/local/lib/asrock-preferred-wayland/libwayland-client.so.0
sudo rmdir /usr/local/lib/asrock-preferred-wayland
sudo ldconfig -X
```
