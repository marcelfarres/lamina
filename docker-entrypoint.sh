#!/bin/sh
# The image starts as root only for this (098): a folder mounted from the host that belongs to root (Docker makes a
# missing one so, and user 1000 cannot write it) is given to user 1000, and then the server runs as that user. Only the
# folder, not the files in it: a write is a side file renamed into the folder, which needs the folder alone.
# Started as another user (`user:` in the compose file), or where root is not the host's root (rootless Docker,
# Podman, userns-remap), nothing is changed; the page then names the fix if the folder cannot be written.
if [ "$(id -u)" = 0 ]; then
    read -r inside outside count < /proc/self/uid_map
    if [ "$inside $outside $count" = "0 0 4294967295" ]; then
        for d in /app/working-files "${LAMINA_LIBRARY:-/library}"; do
            [ -d "$d" ] && [ "$(stat -c %u "$d")" = 0 ] && chown 1000:1000 "$d" 2>/dev/null   # read-only, NFS: left as it is
        done
    fi
    export HOME=/home/lamina
    exec setpriv --reuid=1000 --regid=1000 --init-groups "$@"
fi
exec "$@"
