"""S/N of each element of the combined response matrix, and the response kept only where S/N >= a lower value
(2026-12-10, for the run of 12/11).

Definition (as in the SysID, corrector-mover-bba-notes/snr-definition.md):
    dO_ij  = (O+_i - O-_i) / 2   orbit change at BPM i (row plane) in the +/- pair of actuator column j
                                  (mean over the shots of each state; mean over the pairs if there are several)
    sigma_i                       noise of BPM i in that plane: the sigma table the SysID used
    S/N_ij = |dO_ij| / sigma_i

Where the sigma table comes from (the same order as the SysID window): the file named in the folder's record
(sysid_settings.json, "noise_table_file") if it is on this computer, else the newest bpm_noise_*.csv that the
SysID measured into the folder; for a <folder>_jitter_subtracted folder the original folder is looked at too.

The cut: an element with S/N below the lower value (or without a sigma) is not used. In the least-squares
correction an element that is not used is the same as a response of 0 (the matrix is also put through
np.nan_to_num before solving), so it is written as 0; a BPM row with no element left is left out of the
correction, as a BPM that no actuator moves. The S/N of every element and which ones were kept are written next
to the matrix (combined_response_snr.csv).
"""

import csv
import glob
import json
import os
import re

import numpy as np

UNIT_PER_UM = {"mm": 1e-3, "um": 1.0, "m": 1e-6}
JITTER_SUFFIX = "_jitter_subtracted"


def read_noise_table(path, bpm_unit="mm"):
    """(sigma_x, sigma_y) dicts {BPM: sigma in the BPM unit} from a table with the columns of
    corrector-mover-bba-notes/bpm-noise/bpm-1450-1500.csv or of a bpm_noise_*.csv of the SysID (raw_um_X/Y, um).
    A BPM whose status is neither "ok" nor "reference" has no sigma."""
    factor = UNIT_PER_UM[bpm_unit]
    sx, sy = {}, {}
    with open(path, newline="") as file:
        for row in csv.DictReader(file):
            for plane, out in (("X", sx), ("Y", sy)):
                status = row.get(f"status_{plane}", "ok") or "ok"
                value = row.get(f"raw_um_{plane}", "")
                if status in ("ok", "reference") and value not in ("", None):
                    out[row["BPM"]] = float(value) * factor
    if not sx and not sy:
        raise ValueError(f"no sigma in {path} (columns raw_um_X/Y with status ok)")
    return sx, sy


def find_noise_table(folder):
    """The sigma table the SysID of this folder used, or "" (see the module text)."""
    folders = [folder]
    if folder.rstrip(os.sep).endswith(JITTER_SUFFIX):
        folders.append(folder.rstrip(os.sep)[: -len(JITTER_SUFFIX)])
    for place in folders:
        record = os.path.join(place, "sysid_settings.json")
        if os.path.isfile(record):
            try:
                with open(record) as handle:
                    named = (json.load(handle).get("settings") or {}).get("noise_table_file")
            except Exception:
                named = None
            if named and os.path.isfile(os.path.expanduser(named)):
                return os.path.expanduser(named)
        found = sorted(glob.glob(os.path.join(place, "bpm_noise_*.csv")))
        if found:
            return found[-1]
    return ""


def column_tag(kind, name, plane):
    """The tag of the DATA files of one column: ZH1X, or QF9AFF_x for a mover in x."""
    return f"{name}_{plane}" if kind == "mover" else str(name)


def pair_changes(pairs, bpms, tags, load_state):
    """{tag: {"x": dO, "y": dO}} in bpms order, the mean over the pairs of that tag (DATA_<tag>_p/m<iteration>)."""
    wanted = set(tags)
    sums = {}
    for pair in pairs:
        fp, fm = pair[0], pair[1]
        tag = pair[2] if len(pair) > 2 else re.sub(r"^DATA_(.+)_p\d+\.pkl$", r"\1", os.path.basename(fp))
        if tag not in wanted:
            continue
        orbits = []
        for path in (fp, fm):
            orbit = load_state(path).get_orbit(list(bpms))
            order = {str(n): i for i, n in enumerate(orbit["names"])}
            orbits.append({p: np.array([np.asarray(orbit[p], float)[order[b]] if b in order else np.nan for b in bpms])
                           for p in "xy"})
        change = {p: (orbits[0][p] - orbits[1][p]) / 2.0 for p in "xy"}
        total = sums.setdefault(tag, {"x": np.zeros(len(bpms)), "y": np.zeros(len(bpms)), "n": 0})
        total["x"] = total["x"] + change["x"]
        total["y"] = total["y"] + change["y"]
        total["n"] += 1
    return {tag: {p: total[p] / total["n"] for p in "xy"} for tag, total in sums.items()}


def snr_matrices(columns, bpms, changes, sigma_x, sigma_y):
    """(Sx, Sy): S/N of each element, rows = bpms, columns = columns [(kind, name, plane)]; NaN when the pair or the
    sigma is missing. Also (Dx, Dy): the dO used."""
    sx = np.array([sigma_x.get(str(b), np.nan) for b in bpms], float)
    sy = np.array([sigma_y.get(str(b), np.nan) for b in bpms], float)
    n, m = len(bpms), len(columns)
    dx, dy = np.full((n, m), np.nan), np.full((n, m), np.nan)
    for j, (kind, name, plane) in enumerate(columns):
        change = changes.get(column_tag(kind, name, plane))
        if change is not None:
            dx[:, j], dy[:, j] = change["x"], change["y"]
    with np.errstate(divide="ignore", invalid="ignore"):
        snr_x = np.abs(dx) / np.where(sx > 0, sx, np.nan)[:, None]
        snr_y = np.abs(dy) / np.where(sy > 0, sy, np.nan)[:, None]
    return snr_x, snr_y, dx, dy


def keep_above(Rx, Ry, snr_x, snr_y, snr_min):
    """Rx, Ry with the elements below snr_min (or with no S/N) set to 0, and the masks of the elements kept."""
    keep_x = np.isfinite(snr_x) & (snr_x >= snr_min)
    keep_y = np.isfinite(snr_y) & (snr_y >= snr_min)
    return np.where(keep_x, Rx, 0.0), np.where(keep_y, Ry, 0.0), keep_x, keep_y


def summary_lines(labels, bpms, Rx, Ry, keep_x, keep_y, snr_min):
    """Log lines: elements kept per column (only the elements that were not 0 before the cut are counted)."""
    lines = []
    total_before = total_kept = 0
    for j, label in enumerate(labels):
        nonzero = np.concatenate([Rx[:, j] != 0, Ry[:, j] != 0])
        kept = np.concatenate([keep_x[:, j], keep_y[:, j]]) & nonzero
        total_before += int(nonzero.sum())
        total_kept += int(kept.sum())
        lines.append(f"    {label:<14} {int(kept.sum()):>3} of {int(nonzero.sum()):>3} elements at S/N >= {snr_min:g}")
    lines.insert(0, f"  S/N >= {snr_min:g}: {total_kept} of {total_before} elements kept "
                    f"(the others are set to 0, as a response that is not used)")
    return lines


def write_snr_csv(path, labels, bpms, snr_x, snr_y, keep_x, keep_y, snr_min, noise_file):
    """S/N of each element (rows BPM:x then BPM:y), with '*' after the S/N of the elements that were cut."""
    with open(path, "w", newline="") as file:
        file.write(f"# S/N = |dO| / sigma of each element; '*' = below {snr_min:g} (set to 0 in the matrix). "
                   f"sigma from {noise_file}\n")
        writer = csv.writer(file)
        writer.writerow(["row"] + list(labels))
        for plane, snr, keep in (("x", snr_x, keep_x), ("y", snr_y, keep_y)):
            for i, bpm in enumerate(bpms):
                cells = []
                for j in range(len(labels)):
                    value = snr[i, j]
                    text = f"{value:.3g}" if np.isfinite(value) else "nan"
                    cells.append(text if keep[i, j] else text + "*")
                writer.writerow([f"{bpm}:{plane}"] + cells)
