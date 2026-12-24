#!/bin/bash
# Runs CompoundOS for the Mac app and stops it when the app (process $1) is gone.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export LANG=en_US.UTF-8
"$(dirname "$0")/../start-local.sh" &
server=$!
while kill -0 "$server" 2>/dev/null; do
  if ! kill -0 "$1" 2>/dev/null; then
    kill "$server" 2>/dev/null
    break
  fi
  sleep 1
done
wait "$server"
