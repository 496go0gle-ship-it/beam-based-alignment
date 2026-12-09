"""Design (model) response data for BBA, computed in an RF-Track twin of the connected machine.

The twin is the one "Preview in simulation" uses: an RF-Track interface loaded with the
connected machine's magnet settings. When the connected interface is the real machine, the
twin converts corrector currents with the magnet calibration, so it reads and sets the
correctors in the same unit as the machine (A for ATF2).

Each selected corrector is kicked by +kick and -kick in the twin and the two snapshots are
saved with the SysID file names (DATA_<corrector>_p0000.pkl / DATA_<corrector>_m0000.pkl).
Quadrupole movers (2026-12-09) are moved by +/-mover_step_um in x and then in y
(DATA_<quadrupole>_<x|y>_<p|m>0000.pkl), as the correctors + movers SysID does.
The folder therefore loads into BBA, Orbit Bump and the Response Matrix GUI exactly like a
measured SysID folder. Nothing is sent to the connected machine.
"""

import os
from datetime import datetime

import numpy as np


def align_model(twin):
    """Put every element of an RF-Track twin on the design line (2026-12-10). Returns True if it did.

    The ATF2 Ext model scatters its quadrupoles and BPMs by 0.1 mm (random, seed 5489) when it is built, which gives
    an orbit of tens of mm in the FF and makes the response depend on that made-up orbit. The scatter is not the
    machine's, so the design response is taken on the aligned lattice (as the SysID simulation does,
    system-identification/tests/sim_bounded_sysid.py make_interface). Movers set to 0 as well."""
    lattice = getattr(twin, "lattice", None)
    if lattice is None or not hasattr(lattice, "align_elements"):
        return False
    lattice.align_elements()
    for table in ("qmag_xdes", "qmag_ydes", "qmag_rolldes"):
        values = getattr(twin, table, None)
        if isinstance(values, dict):
            for name in values:
                values[name] = 0.0
    return True


def _single_value(values):
    return float(np.ravel(np.asarray(values, dtype=float))[0])


def write_model_response(twin, correctors, bpms, directory, kick, log=print, should_stop=lambda: False,
                         movers=(), mover_step_um=100.0):
    """Write a SysID-style DATA folder from the twin and return the actuators written (correctors, then movers).

    The twin's correctors and movers are set back to their starting values after each pair.
    """
    if not kick or not np.isfinite(kick) or kick <= 0:
        raise ValueError(f"The model kick must be a positive number, got {kick!r}.")
    os.makedirs(directory, exist_ok=True)
    # SysID measures, and BBA corrects, with the sextupoles switched off (except where the
    # interface keeps them on, e.g. the damping ring): compute the model in the same optics.
    twin.switch_off_sextupoles()
    try:
        return _write_pairs(twin, correctors, bpms, directory, kick, log, should_stop, movers, mover_step_um)
    finally:
        twin.reset_sextupoles()


def _write_pairs(twin, correctors, bpms, directory, kick, log, should_stop, movers=(), mover_step_um=100.0):
    twin.get_state().save(filename=os.path.join(directory, "machine_status.pkl"))

    known = {str(name) for name in twin.get_correctors()["names"]}
    missing = [name for name in correctors if name not in known]
    if missing:
        log(f"Model response: the simulation has no corrector {', '.join(missing)}; left out.")

    written = []
    for name in correctors:
        if should_stop():
            log("Model response: stopped.")
            break
        if name not in known:
            continue
        initial = _single_value(twin.get_correctors([name])["bdes"])
        try:
            for sign, tag in ((1.0, "p"), (-1.0, "m")):
                twin.set_correctors([name], [initial + sign * kick])
                twin.get_state().save(filename=os.path.join(directory, f"DATA_{name}_{tag}0000.pkl"))
        finally:
            twin.set_correctors([name], [initial])
        written.append(name)

    moved = []
    if movers:
        if not mover_step_um or not np.isfinite(mover_step_um) or mover_step_um <= 0:
            raise ValueError(f"The mover step must be a positive number of um, got {mover_step_um!r}.")
        quads = twin.get_quadrupoles()
        index = {str(name): i for i, name in enumerate(quads["names"])}
        for name in movers:
            if should_stop():
                log("Model response: stopped.")
                break
            i = index.get(str(name))
            x0, y0, r0 = ((float(np.ravel(np.asarray(quads[key], dtype=float))[i]) if i is not None else np.nan)
                          for key in ("xdes", "ydes", "rolldes"))
            if i is None or not (np.isfinite(x0) and np.isfinite(y0)):
                log(f"Model response: the simulation has no mover on {name}; left out.")
                continue
            r0 = r0 if np.isfinite(r0) else 0.0
            try:
                for axis, (dx, dy) in (("x", (mover_step_um, 0.0)), ("y", (0.0, mover_step_um))):
                    for sign, tag in ((1.0, "p"), (-1.0, "m")):
                        twin.apply_qmag_xyroll(name, x0 + sign * dx, y0 + sign * dy, r0)
                        twin.get_state().save(filename=os.path.join(directory, f"DATA_{name}_{axis}_{tag}0000.pkl"))
            finally:
                twin.apply_qmag_xyroll(name, x0, y0, r0)
            moved.append(name)

    recorded_bpms = {str(name) for name in twin.get_bpms()["names"]}
    with open(os.path.join(directory, "correctors.txt"), "w") as file:
        file.writelines(f"{name}\n" for name in written)
    with open(os.path.join(directory, "quadrupole_movers.txt"), "w") as file:
        file.writelines(f"{name}\n" for name in moved)
    with open(os.path.join(directory, "actuators.txt"), "w") as file:
        file.writelines(f"{name}\n" for name in written + moved)
    with open(os.path.join(directory, "bpms.txt"), "w") as file:
        file.writelines(f"{name}\n" for name in bpms if name in recorded_bpms)
    with open(os.path.join(directory, "kicks.txt"), "w") as file:
        file.writelines(f"{name} {kick} {kick}\n" for name in written)
        file.writelines(f"{name} {mover_step_um} {mover_step_um}\n" for name in moved)
    return written + moved


def model_response_folder(base_dir, interface_name, now=None):
    """Folder name next to the SysID folders: <interface>_<time>_ModelResponse."""
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    return os.path.join(os.path.expanduser(base_dir), f"{interface_name}_{stamp}_ModelResponse")


def write_readme(directory, interface_name, twin, kick, kick_unit, written, energy_change=None, movers=(),
                 mover_step_um=None, extra=(), noise="noise as in the simulation"):
    correctors = [name for name in written if name not in set(movers)]
    lines = [
        "MODEL RESPONSE - computed in simulation, not measured.",
        f"Connected interface: {interface_name}",
        f"Simulation: {type(twin).__module__}.{type(twin).__name__}",
        f"Lattice: {getattr(twin, 'twiss_path', 'not given')}",
        f"Created: {datetime.now().isoformat(timespec='seconds')}",
        f"Kick: +/-{kick:g} {kick_unit} per corrector, one pair each, {noise}",
        f"Correctors: {', '.join(correctors)}",
    ]
    if movers:
        lines += [f"Mover step: +/-{mover_step_um:g} um in x, then in y",
                  f"Quadrupole movers: {', '.join(movers)}"]
    lines += list(extra) + [
        "orbit/  : nominal beam (load as Trajectory data in BBA)",
    ]
    if energy_change is not None:
        lines.append(f"energy/ : simulation energy changed, dP/P = {energy_change:+.4g} (load as DFS data)")
    with open(os.path.join(directory, "README_MODEL.txt"), "w") as file:
        file.write("\n".join(lines) + "\n")
