#!/usr/bin/env python3
"""
Hunt for A1 capacity from the instance itself, authenticating as the instance
(no API key, no private key, nothing to steal from this box).

Requires the tenancy to have a dynamic group matching this instance and a
policy letting that group manage instance-family.

On success it launches VM.Standard.A1.Flex at 1 OCPU / 2 GB -- deliberately
inside the Always Free envelope -- and reports via Telegram if configured.
"""
import json
import logging
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

logging.basicConfig(format="%(asctime)s | hunter | %(levelname)s | %(message)s",
                    level=logging.INFO, stream=sys.stdout)
log = logging.getLogger("hunter")

try:
    import oci
except ImportError:
    sys.exit("oci SDK not installed: pip install oci")

INTERVAL = int(os.getenv("KRISHNA_HUNT_INTERVAL", "300"))   # seconds
# Single-shot: a systemd timer re-runs us, so the oci SDK's ~150MB is
# only resident for a few seconds on a 952MB box.
ONCE = os.getenv("KRISHNA_HUNT_ONCE", "1") == "1"
SHAPE = "VM.Standard.A1.Flex"
OCPUS = 1
MEM_GB = 2
BOOT_GB = 50
NAME = "krishna-a1"


def notify(text: str) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat = os.getenv("KRISHNA_ALERT_CHAT_ID")
    if not (token and chat):
        return
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
        urllib.request.urlopen(
            f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=20)
    except Exception as exc:
        log.warning("telegram notify failed: %s", exc)


def main() -> int:
    signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
    compute = oci.core.ComputeClient(config={}, signer=signer)
    net = oci.core.VirtualNetworkClient(config={}, signer=signer)

    # Instance metadata service v2 requires the Bearer header.
    req = urllib.request.Request("http://169.254.169.254/opc/v2/instance/",
                                 headers={"Authorization": "Bearer Oracle"})
    meta = json.load(urllib.request.urlopen(req, timeout=10))
    compartment = meta["compartmentId"]
    ad = meta["availabilityDomain"]
    log.info("compartment=%s ad=%s", compartment[-12:], ad)

    # Reuse this instance's own subnet.
    vnics = compute.list_vnic_attachments(
        compartment_id=compartment, instance_id=meta["id"]).data
    subnet_id = net.get_vnic(vnics[0].vnic_id).data.subnet_id

    image_id = os.environ["KRISHNA_A1_IMAGE"]

    attempt = 0
    while True:
        attempt += 1
        running = [i for i in compute.list_instances(
            compartment_id=compartment, display_name=NAME).data
            if i.lifecycle_state in ("RUNNING", "PROVISIONING", "STARTING")]
        if running:
            log.info("A1 already exists (%s) - nothing to do", running[0].lifecycle_state)
            # Notify ONCE. A timer re-runs this every 10 minutes, and the first
            # version messaged the owner on every single run.
            marker = Path("/var/lib/krishna-gpt/a1-found")
            if not marker.exists():
                notify(f"\u2705 Krishna GPT: A1 capacity found, instance is "
                       f"{running[0].lifecycle_state}. Migrating the bot.")
                try:
                    marker.parent.mkdir(parents=True, exist_ok=True)
                    marker.write_text(running[0].id)
                except Exception as exc:
                    log.warning("could not write found-marker: %s", exc)
            return 0

        details = oci.core.models.LaunchInstanceDetails(
            compartment_id=compartment,
            availability_domain=ad,
            display_name=NAME,
            shape=SHAPE,
            shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(
                ocpus=OCPUS, memory_in_gbs=MEM_GB),
            source_details=oci.core.models.InstanceSourceViaImageDetails(
                image_id=image_id, boot_volume_size_in_gbs=BOOT_GB),
            create_vnic_details=oci.core.models.CreateVnicDetails(
                subnet_id=subnet_id, assign_public_ip=True),
            metadata={"ssh_authorized_keys": os.environ["KRISHNA_SSH_PUBKEY"]},
        )
        try:
            inst = compute.launch_instance(details).data
            log.info("LAUNCHED %s on attempt %d", inst.id, attempt)
            notify("🎉 Krishna GPT: A1 capacity found and instance launched "
                   f"(1 OCPU / {MEM_GB}GB). The bot can migrate off the micro now.")
            return 0
        except oci.exceptions.ServiceError as exc:
            msg = (exc.message or "").strip()
            log.info("attempt %d: HTTP %s %s - %s", attempt, exc.status, exc.code, msg)
            # Back off harder when Oracle is rate-limiting rather than out of capacity
            wait = INTERVAL * 3 if exc.status == 429 else INTERVAL
        except Exception as exc:
            log.warning("attempt %d: unexpected %s: %s", attempt, type(exc).__name__, exc)
            wait = INTERVAL
        if ONCE:
            return 1
        time.sleep(wait)


if __name__ == "__main__":
    sys.exit(main())
