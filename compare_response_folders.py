"""Compare the response of two SysID-style folders column by column (2026-12-09). Moves nothing.

Typical use: a measured SysID folder against a model folder of make_model_response.py, before correcting the machine
with the model. Both are read with the code the BBA uses (response-matrix: correctors without the triangular cut,
movers with it, as the correctors + movers BBA does), on the BPMs both folders recorded (the first folder's bpms.txt
if it has one), for the actuators both folders hold. Both folders must use the same corrector unit (a model folder
made from a machine snapshot works in A, as the machine).

Per column, in the moved plane, on the BPMs where the model column is not zero:
  scale  least-squares factor: first folder ~ scale x second folder (1 = same size; negative = opposite sign)
  cos    cosine of the angle between the two columns (1 = same shape)
  error  |first - second| / |second|

Usage (from beam-based-alignment/):
    ../venv/bin/python compare_response_folders.py MEASURED_FOLDER MODEL_FOLDER [--readings raw|jitter_subtracted]
        [--csv FILE]
"""
import argparse
import contextlib
import csv
import io
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from machine_interfaces.Backend.State import State  # noqa: E402
from response_matrix.ResponseMatrix_DFS_WFS import ResponseMatrix_DFS_WFS  # noqa: E402


def read_names(path):
    if not os.path.isfile(path):
        return []
    with open(path) as file:
        return [line.split()[0] for line in file if line.strip() and not line.lstrip().startswith("#")]


def columns_of(folder, correctors, movers, bpms, readings):
    """{(name, plane): (x column, y column)} on bpms, per unit of the actuator's setting."""
    reader = ResponseMatrix_DFS_WFS()
    reader.response_readings = readings
    pairs = reader._find_useful_files(folder)["pairs"]
    out = {}
    with contextlib.redirect_stdout(io.StringIO()):
        if correctors:
            Rxx, Ryy, Rxy, Ryx, _bx, _by, hcorrs, vcorrs, used = reader._compute_response_matrix(
                pairs=pairs, correctors=correctors, bpms=bpms, triangular=False)
            rows = [list(used).index(b) if b in used else None for b in bpms]
            for j, name in enumerate(hcorrs):
                out[(name, "x")] = (pick(Rxx[:, j], rows), pick(Ryx[:, j], rows))
            for j, name in enumerate(vcorrs):
                out[(name, "y")] = (pick(Rxy[:, j], rows), pick(Ryy[:, j], rows))
        if movers:
            reader.sequence = State(filename=pairs[0][0]).get_sequence()
            Rxx, Ryy, Rxy, Ryx, _bx, _by, qx, qy, used = reader._compute_qm_response_matrix(
                pairs=pairs, qcorrs=movers, bpms=bpms, triangular=True)
            rows = [list(used).index(b) if b in used else None for b in bpms]
            for j, name in enumerate(qx):
                out[(name, "x")] = (pick(Rxx[:, j], rows), pick(Ryx[:, j], rows))
            for j, name in enumerate(qy):
                out[(name, "y")] = (pick(Rxy[:, j], rows), pick(Ryy[:, j], rows))
    return out


def pick(column, rows):
    column = np.asarray(column, float)
    return np.array([column[i] if i is not None else np.nan for i in rows])


def recorded_bpms(folder):
    import glob
    files = sorted(glob.glob(os.path.join(folder, "DATA_*.pkl")))
    with contextlib.redirect_stdout(io.StringIO()):
        return [str(n) for n in State(filename=files[0]).get_bpms()["names"]] if files else []


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("first", help="usually the measured SysID folder")
    parser.add_argument("second", help="usually the model folder (make_model_response.py: <out>/orbit)")
    parser.add_argument("--readings", choices=("raw", "jitter_subtracted"), default="raw",
                        help="readings of the first folder (jitter_subtracted: a folder of jitter_subtract_sysid.py)")
    parser.add_argument("--csv", default="", help="also write the table as CSV")
    args = parser.parse_args()
    first, second = (os.path.abspath(os.path.expanduser(f)) for f in (args.first, args.second))

    in_both = set(recorded_bpms(first)) & set(recorded_bpms(second))
    bpms = [b for b in (read_names(os.path.join(first, "bpms.txt")) or recorded_bpms(first)) if b in in_both]
    actuators = read_names(os.path.join(first, "actuators.txt")) or read_names(os.path.join(second, "actuators.txt"))
    movers_first = set(read_names(os.path.join(first, "quadrupole_movers.txt")))
    movers_second = set(read_names(os.path.join(second, "quadrupole_movers.txt")))
    movers = [a for a in actuators if a in movers_first | movers_second]
    correctors = [a for a in actuators if a not in movers]

    a = columns_of(first, correctors, movers, bpms, args.readings)
    b = columns_of(second, correctors, movers, bpms, "raw")
    keys = [k for k in a if k in b]
    print(f"{os.path.basename(first)}  vs  {os.path.basename(second)}: {len(keys)} columns in both, {len(bpms)} BPMs")
    print(f"{'actuator':10s} {'plane':5s} {'BPMs':>4s} {'scale':>7s} {'cos':>6s} {'error':>7s}")
    rows = []
    for name, plane in keys:
        m = a[(name, plane)][0 if plane == "x" else 1]
        d = b[(name, plane)][0 if plane == "x" else 1]
        peak = np.nanmax(np.abs(d)) if np.any(np.isfinite(d)) else 0.0
        use = np.isfinite(m) & np.isfinite(d) & (np.abs(d) > 1e-3 * peak) if peak > 0 else np.zeros_like(d, bool)
        if use.sum() < 2:
            continue
        mu, du = m[use], d[use]
        scale = float(mu @ du / (du @ du))
        cos = float(mu @ du / (np.linalg.norm(mu) * np.linalg.norm(du)))
        error = float(np.linalg.norm(mu - du) / np.linalg.norm(du))
        rows.append((name, plane, int(use.sum()), scale, cos, error))
        flag = "  <- opposite sign" if scale < 0 else ("  <- other shape" if cos < 0.8 else "")
        print(f"{name:10s} {plane:5s} {int(use.sum()):4d} {scale:7.3f} {cos:6.3f} {error:7.1%}{flag}")
    if rows:
        scales, coss, errors = (np.array([r[i] for r in rows]) for i in (3, 4, 5))
        print(f"median: scale {np.median(scales):.3f}, cos {np.median(coss):.3f}, error {np.median(errors):.1%}; "
              f"opposite sign: {int(np.sum(scales < 0))} of {len(rows)}; cos below 0.8: {int(np.sum(coss < 0.8))}")
    if args.csv:
        with open(args.csv, "w", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["actuator", "plane", "bpms", "scale", "cos", "error"])
            writer.writerows(rows)


if __name__ == "__main__":
    main()
