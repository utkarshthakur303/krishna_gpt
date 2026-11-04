#!/usr/bin/env bash
# End-to-end verification: service health, what Oracle actually measures,
# Always Free envelope, and automatic crash recovery.
set -uo pipefail
export SUPPRESS_LABEL_WARNING=True PYTHONWARNINGS=ignore
PATH="/opt/homebrew/bin:$PATH"

HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/oci-env.sh"
T="${OCI_TENANCY:?run provision.sh first}"
SSHC="ssh -i $KRISHNA_SSH_KEY -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15"
fail=0
hdr() { printf '\n=== %s ===\n' "$*"; }
ok()  { printf '  PASS  %s\n' "$*"; }
bad() { printf '  FAIL  %s\n' "$*"; fail=1; }

hdr "1. services"
for unit in krishna-bot krishna-keeper; do
  s=$($SSHC ubuntu@"$KRISHNA_HOST" "systemctl is-active $unit" 2>/dev/null)
  e=$($SSHC ubuntu@"$KRISHNA_HOST" "systemctl is-enabled $unit" 2>/dev/null)
  [ "$s" = "active" ] && ok "$unit active" || bad "$unit is '$s'"
  [ "$e" = "enabled" ] && ok "$unit enabled at boot" || bad "$unit not enabled ('$e')"
done

hdr "2. retrieval is grounded (not silently empty)"
probe=$($SSHC ubuntu@"$KRISHNA_HOST" \
  'sudo -u krishna env -C /opt/krishna-gpt HOME=/opt/krishna-gpt KRISHNA_CHROMA_DIR=/var/lib/krishna-gpt/chroma \
   /opt/krishna-gpt/.venv/bin/python -c "
import sys; sys.path.insert(0,\"/opt/krishna-gpt\")
from services.vector_store import get_relevant_passages as g, index_ready
print(\"index_ready=\" + str(index_ready()))
print(g(\"I am afraid of death\",k=1).replace(chr(10),\" | \")[:140])"' 2>/dev/null)
if printf '%s' "$probe" | grep -q 'index_ready=False'; then
  bad "index is NOT ready - the bot is running without scripture grounding"
elif printf '%s' "$probe" | grep -q 'English:'; then
  ok "retrieval grounded: $(printf '%s' "$probe" | tail -1 | cut -c1-80)"
else bad "retrieval returned nothing usable: '$probe'"; fi

hdr "3. heartbeat (event loop alive)"
age=$($SSHC ubuntu@"$KRISHNA_HOST" \
  'sudo test -f /var/lib/krishna-gpt/heartbeat && echo $(( $(date +%s) - $(sudo stat -c %Y /var/lib/krishna-gpt/heartbeat) ))' 2>/dev/null)
if [ -n "$age" ] && [ "$age" -lt 300 ]; then ok "heartbeat ${age}s old"
else bad "heartbeat missing or stale (${age:-none})"; fi

hdr "4. what Oracle actually measures (the idle-reclamation audit)"
end=$(date -u +%Y-%m-%dT%H:%M:%SZ)
start=$(date -u -v-2H +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d '2 hours ago' +%Y-%m-%dT%H:%M:%SZ)
for metric in CpuUtilization MemoryUtilization; do
  val=$(oci monitoring metric-data summarize-metrics-data -c "$T" \
        --namespace oci_computeagent \
        --query-text "${metric}[5m]{resourceId = \"$KRISHNA_INSTANCE\"}.mean()" \
        --start-time "$start" --end-time "$end" \
        --query 'data[0]."aggregated-datapoints"[-1].value' --raw-output 2>/dev/null)
  if [ -n "$val" ] && [ "$val" != "null" ]; then
    printf '  Oracle reports %-18s %.1f%%\n' "$metric" "$val"
    awk -v v="$val" -v m="$metric" 'BEGIN{
      if (v+0 >= 20) printf "  PASS  %s is above the 20%% idle threshold\n", m;
      else printf "  NOTE  %s is below 20%% (only matters if ALL of cpu/network/memory are)\n", m }'
  else
    printf '  NOTE  %s unavailable (monitoring plugin may still be warming up)\n' "$metric"
  fi
done
echo "  local view:"
$SSHC ubuntu@"$KRISHNA_HOST" "free -m | sed -n '2p'; uptime" 2>/dev/null | sed 's/^/    /'

hdr "5. Always Free envelope (must survive trial expiry)"
oci compute instance list -c "$T" --all \
  --query 'data[?"lifecycle-state"!=`TERMINATED`].{name:"display-name",shape:shape,ocpus:"shape-config".ocpus,memGB:"shape-config"."memory-in-gbs",state:"lifecycle-state"}' \
  --output table 2>/dev/null
tot=$(oci bv boot-volume list -c "$T" --availability-domain "$OCI_AD" \
      --query 'sum(data[?"lifecycle-state"==`AVAILABLE`]."size-in-gbs")' --raw-output 2>/dev/null)
echo "  boot volume total: ${tot:-?} GB (Always Free allows 200)"
awk -v t="${tot:-0}" 'BEGIN{ if (t+0<=200) print "  PASS  within the 200GB block storage allowance";
                             else print "  FAIL  exceeds the Always Free storage allowance" }'

hdr "6. crash recovery"
pid_before=$($SSHC ubuntu@"$KRISHNA_HOST" 'systemctl show -p MainPID --value krishna-bot' 2>/dev/null)
$SSHC ubuntu@"$KRISHNA_HOST" 'sudo systemctl kill -s SIGKILL krishna-bot' 2>/dev/null
sleep 20
pid_after=$($SSHC ubuntu@"$KRISHNA_HOST" 'systemctl show -p MainPID --value krishna-bot' 2>/dev/null)
state=$($SSHC ubuntu@"$KRISHNA_HOST" 'systemctl is-active krishna-bot' 2>/dev/null)
if [ "$state" = "active" ] && [ "$pid_after" != "$pid_before" ] && [ "$pid_after" != "0" ]; then
  ok "SIGKILL recovered automatically (pid $pid_before -> $pid_after)"
else
  bad "did not recover: state=$state pid $pid_before -> $pid_after"
fi

hdr "result"
[ "$fail" -eq 0 ] && echo "ALL CHECKS PASSED" || echo "SOME CHECKS FAILED"
exit "$fail"
