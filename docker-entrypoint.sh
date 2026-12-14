#!/bin/sh
# The image runs as user 1000. Started as root (`user: root` in docker-compose.yml, 098), it first gives the folders
# that Docker made for bind mounts to that user, then runs the server as that user: Docker makes a missing folder as
# root, and user 1000 cannot write it. Only a folder that belongs to root and is empty, as Docker makes it; a folder
# that holds files was put there on purpose and is left as it is, and the page names the fix.
# Where root is not the host's root (rootless Docker, Podman, unprivileged LXC), nothing is changed.
if [ "$(id -u)" = 0 ]; then
    read -r inside outside count < /proc/self/uid_map
    if [ "$inside $outside $count" = "0 0 4294967295" ]; then
        for d in /app/working-files "${LAMINA_LIBRARY:-/library}"; do
            if [ -d "$d" ] && [ "$(stat -c %u "$d")" = 0 ] && [ -z "$(ls -A "$d")" ] && chown 1000:1000 "$d" 2>/dev/null; then
                echo "Lamina: $d belonged to root and was empty: given to user 1000"
            fi
        done
    fi
    export HOME=/home/lamina
    setpriv --reuid=1000 --regid=1000 --init-groups true || {   # cap_drop: ALL takes the right to change user
        echo 'Lamina cannot switch from root to its user 1000 (cap_drop removes SETUID and SETGID, for example). Remove  user: root  from the compose file.' >&2
        exit 1
    }
    exec setpriv --reuid=1000 --regid=1000 --init-groups "$@"
fi
exec "$@"
