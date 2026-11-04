#!/usr/bin/env python3
"""
Idle-reclamation keeper.

Oracle reclaims an Always Free instance only when CPU **and** network **and**
memory are all under 20% across a 7-day window (memory counts on A1 shapes
only). Holding any single one above the line is enough.

Strategy depends on the shape:

* **A1** - the app's own memory use against a small RAM allocation already sits
  near 30%. Verify it, and allocate inert ballast only if it has dipped.
* **AMD micro** - memory does not count, so CPU is the only practical lever.
  Note the E2.1.Micro baseline is 1/8 OCPU, so sustained utilisation may be
  throttled below the threshold. That is why this is best-effort and why the
  audit logs what Oracle actually sees.
"""

import logging
import os
import sys
import time
from pathlib import Path

logging.basicConfig(format="%(asctime)s | keeper | %(levelname)s | %(message)s",
                    level=logging.INFO, stream=sys.stdout)
log = logging.getLogger("keeper")

SHAPE = (Path("/etc/krishna-gpt/shape").read_text().strip()
         if Path("/etc/krishna-gpt/shape").exists() else "micro")
CPU_TARGET = float(os.getenv("KRISHNA_CPU_TARGET_PCT", "26"))
MEM_FLOOR = float(os.getenv("KRISHNA_MEM_FLOOR_PCT", "25"))


def mem_utilisation() -> float:
    """Percentage in use, counting cache as available (as `free` does)."""
    info = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, _, rest = line.partition(":")
        info[key] = float(rest.split()[0])
    total, avail = info["MemTotal"], info.get("MemAvailable", info["MemFree"])
    return (total - avail) / total * 100.0


def hold_memory() -> None:
    """A1 path: top up to the floor with inert pages, then idle."""
    ballast = []
    while True:
        used = mem_utilisation()
        if used < MEM_FLOOR:
            total_kb = float(Path("/proc/meminfo").read_text().split()[1])
            need = int((MEM_FLOOR - used) / 100.0 * total_kb * 1024)
            ballast.append(bytearray(max(need, 8 << 20)))
            log.info("memory %.1f%% below floor %.1f%% -> ballast now %d MB",
                     used, MEM_FLOOR, sum(len(b) for b in ballast) >> 20)
        else:
            log.info("memory %.1f%% (floor %.1f%%) - no ballast needed",
                     used, MEM_FLOOR)
        time.sleep(300)


def hold_cpu() -> None:
    """Micro path: duty-cycled spin so total utilisation approaches target."""
    ncpu = os.cpu_count() or 1
    duty = min(0.95, CPU_TARGET * ncpu / 100.0)
    period = 0.2
    log.info("cpu keeper: target %.1f%% across %d cpu(s) -> %.0f%% duty on one core",
             CPU_TARGET, ncpu, duty * 100)
    last_report = 0.0
    while True:
        start = time.perf_counter()
        while time.perf_counter() - start < period * duty:
            pass
        idle = period * (1.0 - duty)
        if idle > 0:
            time.sleep(idle)
        if time.time() - last_report > 900:
            log.info("cpu keeper alive; memory at %.1f%%", mem_utilisation())
            last_report = time.time()


if __name__ == "__main__":
    log.info("shape=%s", SHAPE)
    if SHAPE == "a1":
        hold_memory()
    else:
        hold_cpu()
