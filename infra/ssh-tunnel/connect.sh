#!/bin/sh
set -eu
case "$SSH_PORT:$VLLM_REMOTE_PORT" in
  *[!0-9:]*) echo "Invalid SSH or vLLM port" >&2; exit 1 ;;
esac
umask 077
mkdir -p /run/tunnel
cp /run/secrets/ssh_identity /run/tunnel/identity
cp /run/secrets/ssh_known_hosts /run/tunnel/known_hosts
chown -R tunnel:tunnel /run/tunnel
exec su-exec tunnel ssh -F /dev/null -N -T \
  -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile=/run/tunnel/known_hosts -o GlobalKnownHostsFile=/dev/null \
  -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
  -o ConnectTimeout=10 -i /run/tunnel/identity \
  -L "0.0.0.0:18000:127.0.0.1:$VLLM_REMOTE_PORT" \
  -p "$SSH_PORT" -l "$SSH_USER" -- "$SSH_HOST"
