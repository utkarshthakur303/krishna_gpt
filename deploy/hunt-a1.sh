#!/usr/bin/env bash
# Retry the A1 launch until capacity appears. Runs from the laptop, so no
# Oracle credentials ever land on the instance.
set -uo pipefail
export SUPPRESS_LABEL_WARNING=True PYTHONWARNINGS=ignore
PATH="/opt/homebrew/bin:$PATH"
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/oci-env.sh"
T="${OCI_TENANCY:?run provision.sh first}"
AD="${OCI_AD:?}"
IMG="${OCI_IMAGE_A1:?}"
SUBNET="${OCI_SUBNET:?}"
ATTEMPTS="${1:-40}"
SLEEP="${2:-45}"

for i in $(seq 1 "$ATTEMPTS"); do
  if oci compute instance list -c "$T" --display-name krishna-a1 \
       --lifecycle-state RUNNING --query 'data[0].id' --raw-output 2>/dev/null | grep -q ocid1; then
    echo "A1 ALREADY RUNNING"; exit 0
  fi
  OUT=$(oci compute instance launch -c "$T" --availability-domain "$AD" \
        --display-name krishna-a1 --shape VM.Standard.A1.Flex \
        --shape-config '{"ocpus":1,"memoryInGBs":2}' \
        --image-id "$IMG" --subnet-id "$SUBNET" --assign-public-ip true \
        --boot-volume-size-in-gbs 50 \
        --ssh-authorized-keys-file "$HOME/.ssh/krishna_oracle.pub" \
        --query 'data.id' --raw-output 2>&1)
  if printf '%s' "$OUT" | grep -qE 'ocid1\.instance'; then
    echo "A1 LAUNCHED on attempt $i: $(printf '%s' "$OUT" | grep -oE 'ocid1\.instance[a-z0-9.]*' | head -1)"
    exit 0
  fi
  reason=$(printf '%s' "$OUT" | grep -oiE 'out of host capacity|limitexceeded|quota[^"]*' | head -1)
  echo "attempt $i/$ATTEMPTS: ${reason:-unknown}"
  sleep "$SLEEP"
done
echo "gave up after $ATTEMPTS attempts"; exit 1
