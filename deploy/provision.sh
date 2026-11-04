#!/usr/bin/env bash
# Provision Oracle Always Free infrastructure for Krishna GPT.
# Idempotent: re-running reuses existing resources by display name.
# Attempts A1 (1 OCPU / 2GB) first; falls back to E2.1.Micro on capacity failure.
set -uo pipefail
export SUPPRESS_LABEL_WARNING=True PYTHONWARNINGS=ignore
PATH="/opt/homebrew/bin:$PATH"

T="${OCI_TENANCY:-ocid1.tenancy.oc1..aaaaaaaa42p5wr4ef5w2yawxjda3rx4ettukwpglebzi6ehqskgkzgt4uvra}"
AD="${OCI_AD:-KRjj:AP-MUMBAI-1-AD-1}"
IMG_A1="ocid1.image.oc1.ap-mumbai-1.aaaaaaaadbqkxbn6t5cmsmqstmesfpipvcoc22aqtm6riatx6kxph5dr6c3a"
IMG_X86="ocid1.image.oc1.ap-mumbai-1.aaaaaaaa4cg3vgwzjjhw72bq62iumzh3fipleglsskhauhhbpmieqf5pkubq"
PUBKEY="$HOME/.ssh/krishna_oracle.pub"
BOOT_GB=50
OUT="$(cd "$(dirname "$0")" && pwd)/oci-env.sh"

q() { oci "$@" 2>/dev/null; }
say() { printf '>> %s\n' "$*"; }

# ---------- VCN ----------
VCN=$(q network vcn list -c "$T" --display-name krishna-vcn --query 'data[0].id' --raw-output)
if [ -z "$VCN" ]; then
  say "creating VCN"
  VCN=$(oci network vcn create -c "$T" --display-name krishna-vcn --cidr-blocks '["10.0.0.0/16"]' \
        --dns-label krishnavcn --wait-for-state AVAILABLE --query 'data.id' --raw-output) || exit 1
fi
say "VCN $VCN"

# ---------- Internet gateway ----------
IGW=$(q network internet-gateway list -c "$T" --vcn-id "$VCN" --query 'data[0].id' --raw-output)
if [ -z "$IGW" ]; then
  say "creating internet gateway"
  IGW=$(oci network internet-gateway create -c "$T" --vcn-id "$VCN" --is-enabled true \
        --display-name krishna-igw --wait-for-state AVAILABLE --query 'data.id' --raw-output) || exit 1
fi
say "IGW $IGW"

# ---------- Route table (default route via IGW) ----------
RT=$(q network vcn get --vcn-id "$VCN" --query 'data."default-route-table-id"' --raw-output)
oci network route-table update --rt-id "$RT" --force \
  --route-rules "[{\"cidrBlock\":\"0.0.0.0/0\",\"networkEntityId\":\"$IGW\"}]" >/dev/null 2>&1
say "route table $RT -> default route via IGW"

# ---------- Security list: ingress TCP 22 ONLY ----------
SL=$(q network vcn get --vcn-id "$VCN" --query 'data."default-security-list-id"' --raw-output)
oci network security-list update --security-list-id "$SL" --force \
  --ingress-security-rules '[{"protocol":"6","source":"0.0.0.0/0","isStateless":false,
      "tcpOptions":{"destinationPortRange":{"min":22,"max":22}}}]' \
  --egress-security-rules '[{"protocol":"all","destination":"0.0.0.0/0","isStateless":false}]' \
  >/dev/null 2>&1
say "security list $SL -> ingress TCP 22 only"

# ---------- Public subnet ----------
SUBNET=$(q network subnet list -c "$T" --vcn-id "$VCN" --display-name krishna-subnet --query 'data[0].id' --raw-output)
if [ -z "$SUBNET" ]; then
  say "creating subnet"
  SUBNET=$(oci network subnet create -c "$T" --vcn-id "$VCN" --display-name krishna-subnet \
          --cidr-block 10.0.1.0/24 --dns-label krishnasub --route-table-id "$RT" \
          --security-list-ids "[\"$SL\"]" --prohibit-public-ip-on-vnic false \
          --wait-for-state AVAILABLE --query 'data.id' --raw-output) || exit 1
fi
say "subnet $SUBNET"

# ---------- Existing instance? ----------
EXIST=$(q compute instance list -c "$T" --display-name krishna-bot \
        --lifecycle-state RUNNING --query 'data[0].id' --raw-output)
if [ -n "$EXIST" ]; then
  say "instance already running: $EXIST"
  INST="$EXIST"
  SHAPE=$(q compute instance get --instance-id "$INST" --query 'data.shape' --raw-output)
else
  launch() { # $1=shape  $2=image  $3=shape-config-json-or-empty
    local extra=()
    [ -n "$3" ] && extra=(--shape-config "$3")
    oci compute instance launch -c "$T" --availability-domain "$AD" \
      --display-name krishna-bot --shape "$1" --image-id "$2" \
      --subnet-id "$SUBNET" --assign-public-ip true \
      --boot-volume-size-in-gbs "$BOOT_GB" \
      --ssh-authorized-keys-file "$PUBKEY" \
      ${extra[@]+"${extra[@]}"} --wait-for-state RUNNING \
      --query 'data.id' --raw-output 2>&1 | grep -oE 'ocid1\.instance[a-z0-9.\-]*|Out of host capacity|LimitExceeded' | head -1
  }

  say "attempting A1.Flex 1 OCPU / 2 GB"
  RES=$(launch VM.Standard.A1.Flex "$IMG_A1" '{"ocpus":1,"memoryInGBs":2}')
  if printf '%s' "$RES" | grep -qE '^ocid1\.instance'; then
    INST="$RES"; SHAPE="VM.Standard.A1.Flex"; say "A1 LAUNCHED"
  else
    say "A1 unavailable: $(printf '%s' "$RES" | grep -oiE 'out of host capacity|limitexceeded|quota' | head -1)"
    if [ "${A1_ONLY:-0}" = "1" ]; then echo "A1_ONLY set; not falling back"; exit 2; fi
    say "falling back to E2.1.Micro"
    RES=$(launch VM.Standard.E2.1.Micro "$IMG_X86" '')
    if printf '%s' "$RES" | grep -qE '^ocid1\.instance'; then
      INST="$RES"; SHAPE="VM.Standard.E2.1.Micro"; say "MICRO LAUNCHED"
    else
      echo "BOTH SHAPES FAILED:"; printf '%s\n' "$RES" | tail -5; exit 1
    fi
  fi
fi

IP=$(q compute instance list-vnics --instance-id "$INST" --query 'data[0]."public-ip"' --raw-output)
case "$SHAPE" in *A1*) TAG=a1;; *) TAG=micro;; esac
cat > "$OUT" <<ENV
# Generated by provision.sh - gitignored: holds account identifiers.
export KRISHNA_INSTANCE="$INST"
export KRISHNA_HOST="$IP"
export KRISHNA_SHAPE="$TAG"
export KRISHNA_SHAPE_FULL="$SHAPE"
export KRISHNA_SSH_KEY="\$HOME/.ssh/krishna_oracle"
export OCI_TENANCY="$T"
export OCI_AD="$AD"
export OCI_SUBNET="$SUBNET"
export OCI_IMAGE_A1="$IMG_A1"
export OCI_IMAGE_X86="$IMG_X86"
ENV
say "shape=$SHAPE ip=$IP -> $OUT"
