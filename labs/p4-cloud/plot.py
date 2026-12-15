#!/usr/bin/env python3
"""Export performance figures from measured cloud evidence (requires matplotlib)."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def a1(folder, output, title):
    rows = json.loads((folder / "runs.json").read_text())
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.titleweight": "bold"})
    fig, axes = plt.subplots(2, 2, figsize=(12, 7.6), layout="constrained")
    for replicas, color, marker in ((1, "#2563eb", "o"), (2, "#ea8c19", "s")):
        group = sorted((row for row in rows if row["replicas"] == replicas), key=lambda r: r["tasa"])
        label = f"{replicas} Gateway" + ("s" if replicas == 2 else "")
        for ax, key in ((axes[0, 0], "p95_ms"), (axes[0, 1], "completas_por_s"), (axes[1, 0], "error_pct")):
            ax.plot([r["tasa"] for r in group], [r[key] for r in group], marker=marker,
                    color=color, linewidth=2, label=label)
            ax.set_xticks(sorted({r["tasa"] for r in rows}))
            ax.set_xlabel("Solicitudes ofrecidas por segundo")
            ax.set_ylim(bottom=0)
            ax.grid(alpha=.2)
    axes[0, 0].set(title="Latencia HTTP", ylabel="p95 (ms)")
    axes[0, 0].legend(frameon=False)
    axes[0, 1].set(title="Rendimiento útil", ylabel="Respuestas completas por segundo")
    axes[0, 1].axvline(10, color="#64748b", linestyle=":", linewidth=1)
    axes[1, 0].set(title="Errores funcionales", ylabel="Solicitudes incompletas (%)")
    axes[1, 0].axhline(1, color="#64748b", linestyle=":", linewidth=1)
    group = sorted((r for r in rows if r["replicas"] == 2), key=lambda r: r["tasa"])
    x = [str(r["tasa"]) for r in group]
    first = [100 * r["gateway"] / (r["gateway"] + r["gateway_2"]) for r in group]
    axes[1, 1].bar(x, first, color="#2563eb", label="Gateway 1")
    axes[1, 1].bar(x, [100-v for v in first], bottom=first, color="#ea8c19", label="Gateway 2")
    axes[1, 1].set(title="Reparto con dos réplicas", ylabel="Solicitudes observadas (%)", xlabel="Solicitudes ofrecidas por segundo", ylim=(0, 100))
    axes[1, 1].legend(frameon=False, loc="lower right")
    fig.suptitle(title + " · Explorar", fontsize=18, weight="bold")
    fig.supxlabel("Piloto: 1 corrida por punto · 60 s medidos · TLS/WAF activos · 8 EC2, generador separado\n"
                  "Un HTTP 200 parcial cuenta como error. Los parciales a 12/s coinciden con 429 de Discovery (600/min).", fontsize=10)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--title", default="A1 · Piloto cloud")
    args = parser.parse_args()
    a1(args.folder, args.output, args.title)
