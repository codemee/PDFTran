"""Generate samples/demo.pdf: a short English technical text with paragraphs crossing page breaks."""
import sys
from pathlib import Path

import pymupdf

TEXT = """# Introduction to Container Orchestration
Container orchestration automates the deployment, scaling, and management of containerized applications. A cluster is made of nodes, and every node runs a container runtime that executes the workloads scheduled by the control plane.
Kubernetes is the most widely used orchestrator. It groups containers into Pods, the smallest deployable unit, and exposes them through Services so that other components can discover them without knowing where a Pod is currently running.
# Scheduling
The scheduler watches for newly created Pods that have no node assigned. For every Pod it finds, the scheduler becomes responsible for finding the best node for that Pod to run on, taking into account resource requirements, affinity rules, and taints and tolerations that restrict where workloads may be placed.
Operators can influence placement with node selectors. A node selector is the simplest recommended form of constraint: it matches the labels attached to a node against the labels requested by a Pod.
# Scaling
Horizontal scaling adds more replicas of a Pod when load increases. The Horizontal Pod Autoscaler observes metrics such as CPU utilization and adjusts the replica count of a Deployment accordingly, always staying between the configured minimum and maximum.
Vertical scaling instead changes the resources of an existing Pod. Because this usually requires restarting the Pod, it is mainly used for workloads that cannot be replicated easily, such as a single-instance database that holds all of its state in memory.
# Networking
Every Pod receives its own IP address, so Pods can communicate without network address translation. A Service provides a stable virtual IP and load balances traffic across the healthy Pods that match its selector, which keeps clients isolated from the churn of individual Pods being created and destroyed.
Ingress resources add HTTP routing on top of Services. An Ingress controller reads these rules and configures a reverse proxy, allowing many applications to share a single external address while still being reachable under different host names and paths.
"""

W, H, MARGIN = 420, 300, 40


def build(out: Path):
    doc = pymupdf.open()
    font = pymupdf.Font("helv")
    width = W - 2 * MARGIN

    def new_page():
        p = doc.new_page(width=W, height=H)
        p.insert_text((MARGIN, 22), "Container Handbook", fontsize=8)
        p.insert_text((W / 2 - 3, H - 14), str(p.number + 1), fontsize=8)
        return p, 50

    page, y = new_page()
    for line in TEXT.strip().splitlines():
        heading = line.startswith("# ")
        text = line[2:] if heading else line
        size = 15 if heading else 10
        lh = size * 1.35
        lines, cur = [], ""
        for w in text.split():
            t = (cur + " " + w).strip()
            if font.text_length(t, fontsize=size) > width:
                lines.append(cur)
                cur = w
            else:
                cur = t
        lines.append(cur)
        for ln in lines:
            if y + lh > H - 40:  # paragraph flows onto the next page
                page, y = new_page()
            page.insert_text((MARGIN, y + size), ln, fontsize=size, fontname="hebo" if heading else "helv")
            y += lh
        y += 6
    doc.save(out)


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "samples/demo.pdf")
    out.parent.mkdir(parents=True, exist_ok=True)
    build(out)
    print(out, pymupdf.open(out).page_count, "pages")
