"""Capture only public model replies for offline, explicitly labelled replay."""

from pathlib import Path
from src.inference.gateway import OpaqueGateway
from src.inference.journal import new_run_id

if __name__ == "__main__":
    gateway = OpaqueGateway(
        "configs/models/gateway_full.json", run_id=new_run_id("full")
    )
    cycle = gateway.run_cycle()
    for r in cycle.responses:
        p = Path("benchmarks/results") / f"{cycle.run_id}-{r.request_index}.json"
        p.write_bytes(r.body)
        print(p, len(r.body))
