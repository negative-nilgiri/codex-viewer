#!/usr/bin/env bash
# Print the PID of this instance's run_viewer.sh and exit 0, or exit 1 when it isn't running.
# An instance is its run folder, VIEWER_RUN_DIR: run_viewer.sh writes its PID there, in the folder
# it checked is yours with mode 0700. The mode keeps out other users only: workers run as the
# owner, and what keeps them from writing the file is hive's sandbox denying writes under ~/.hive,
# the default folder (F2524). Other viewers on the Mac (the live one, a worker's, a decoy) are
# never matched. The command check guards against the PID's reuse after a crash or a reboot left
# the file behind. `just up` and `just down` run it.
set -eu -o pipefail
folder=$VIEWER_RUN_DIR
pid_file="$folder/viewer.pid"
[[ $(stat -f '%u %Lp' "$folder" 2>/dev/null) == "$(id -u) 700" && -s $pid_file ]] || exit 1
pid=$(<"$pid_file")
[[ $pid =~ ^[0-9]+$ && $(ps -o command= -p "$pid" 2>/dev/null) == *scripts/run_viewer.sh* ]] || exit 1
# An exited process its parent has not reaped (state Z) is stopped: just down waits on this script.
[[ $(ps -o stat= -p "$pid" 2>/dev/null) != *Z* ]] || exit 1
echo "$pid"
