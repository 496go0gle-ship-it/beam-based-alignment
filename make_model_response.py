"""Model (design) response folder for the correctors + movers BBA, from the twiss lattice (2026-12-09).

Nothing is sent to the machine. What it does:
  1. builds the RF-Track model of the machine (for ATF2 Ext: InterfaceATF2_Ext_RFTrack, whose lattice is read from the
     MAD-X twiss file Ext_ATF2/atf2_full_twiss.tfs), noise-free: one shot per state, no jitter, no BPM resolution,
     every element on the design line (the 0.1 mm random scatter of the model is taken away, 2026-12-10)
  2. loads a machine snapshot (machine_status.pkl of a SysID or BBA folder): the quadrupole currents become strengths
     and, when the snapshot is from the machine, the correctors are read and set in A with the magnet calibration
  3. switches the sextupoles off (as SysID and BBA), kicks every corrector by +/- --kick (unit of the snapshot:
     A for the machine) and moves every quadrupole mover by +/- --mover-step um in x, then in y
  4. writes the states with the SysID file names in <out>/orbit (DATA_<corrector>_p0000.pkl,
     DATA_<quadrupole>_<x|y>_p0000.pkl, ... plus correctors.txt, quadrupole_movers.txt, actuators.txt, bpms.txt,
     kicks.txt, machine_status.pkl) and <out>/README_MODEL.txt

Load <out>/orbit as Trajectory data in the correctors + movers BBA: it builds R from it as from a measured SysID
folder. Compare it with a measured folder first (compare_response_folders.py): the model knows nothing of the
machine's errors (quadrupole strengths, BPM scales, mover and BPM signs).

Usage (from beam-based-alignment/):
    ../venv/bin/python make_model_response.py --like SYSID_FOLDER [--kick 0.01] [--mover-step 100] [--out DIR]
      (snapshot, actuators and BPMs from that folder: machine_status.pkl, actuators.txt, bpms.txt)
    ../venv/bin/python make_model_response.py --state machine_status.pkl --actuators actuators.txt --bpms bpms.txt
"""
import argparse
import contextlib
import importlib
import inspect
import io
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from beam_based_alignment.BBA_helpers.ModelResponse import (align_model, model_response_folder,  # noqa: E402
                                                             write_model_response, write_readme)
from machine_interfaces.Backend.State import State  # noqa: E402


def read_names(path):
    with open(path) as file:
        return [line.split()[0] for line in file if line.strip() and not line.lstrip().startswith("#")]


def twin_for(state):
    """The RF-Track model of the interface that recorded the snapshot (as 'Preview in simulation' builds it)."""
    interface_id = state.get_interface_id() if hasattr(state, "get_interface_id") else getattr(state, "interface_id", "")
    if not interface_id:
        raise RuntimeError("The snapshot does not say which interface recorded it (interface_id).")
    module_name, class_name = interface_id.rsplit(".", 1)
    module_name = module_name.removesuffix("_RFTrack") + "_RFTrack"
    class_name = class_name.removesuffix("_RFTrack") + "_RFTrack"
    cls = getattr(importlib.import_module(module_name), class_name)
    options = {"nsamples": 1, "jitter": 0.0, "bpm_resolution": 0.0}
    with contextlib.redirect_stdout(io.StringIO()):
        twin = cls(**{key: value for key, value in options.items() if key in inspect.signature(cls).parameters})
        align_model(twin)
        if hasattr(twin, "load_machine_state"):
            twin.load_machine_state(state)
        else:
            twin.restore_quadrupoles_state(state)
            twin.restore_correctors_state(state)
    return twin


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--like", default="", help="SysID folder: machine_status.pkl, actuators.txt and bpms.txt from it")
    parser.add_argument("--state", default="", help="machine snapshot (machine_status.pkl)")
    parser.add_argument("--actuators", default="", help="correctors and quadrupole movers, one per line")
    parser.add_argument("--bpms", default="", help="BPMs, one per line (default: every BPM of the model)")
    parser.add_argument("--kick", type=float, default=None,
                        help="corrector half step (default 0.01 A for a machine snapshot, 0.136 gauss*m otherwise)")
    parser.add_argument("--mover-step", type=float, default=100.0, help="mover half step [um] (default 100)")
    parser.add_argument("--out", default="", help="output folder (default ~/CERN-Flight_Simulator-Data/<interface>_<time>_ModelResponse)")
    args = parser.parse_args()

    like = os.path.expanduser(args.like) if args.like else ""
    state_file = os.path.expanduser(args.state or (os.path.join(like, "machine_status.pkl") if like else ""))
    actuators_file = os.path.expanduser(args.actuators or (os.path.join(like, "actuators.txt") if like else ""))
    bpms_file = os.path.expanduser(args.bpms or (os.path.join(like, "bpms.txt") if like else ""))
    if not os.path.isfile(state_file):
        parser.error(f"no machine snapshot: give --like SYSID_FOLDER or --state FILE ({state_file or 'none'})")
    if not os.path.isfile(actuators_file):
        parser.error(f"no actuator list: give --like SYSID_FOLDER or --actuators FILE ({actuators_file or 'none'})")

    with contextlib.redirect_stdout(io.StringIO()):
        state = State(filename=state_file)
    print("Building the RF-Track model and loading the snapshot (about 20 s)...")
    twin = twin_for(state)
    in_amperes = bool(getattr(twin, "corrector_gauss_m_per_A", None))
    unit = "A" if in_amperes else "gauss*m"
    kick = args.kick if args.kick is not None else (0.01 if in_amperes else 0.136)

    actuators = read_names(actuators_file)
    corrector_names = {str(name) for name in twin.get_correctors()["names"]}
    quads = twin.get_quadrupoles()
    mover_names = {str(name) for name, x in zip(quads["names"], np.ravel(np.asarray(quads["xdes"], float)))
                   if np.isfinite(x)}
    correctors = [name for name in actuators if name in corrector_names]
    movers = [name for name in actuators if name in mover_names and name not in corrector_names]
    unknown = [name for name in actuators if name not in corrector_names and name not in mover_names]
    bpms = read_names(bpms_file) if os.path.isfile(bpms_file) else [str(n) for n in twin.get_bpms()["names"]]

    interface_name = state.get_interface_id().rsplit(".", 1)[-1] if hasattr(state, "get_interface_id") else "Model"
    base = os.path.expanduser(args.out) if args.out else model_response_folder("~/CERN-Flight_Simulator-Data",
                                                                               interface_name.removesuffix("_RFTrack"))
    orbit = os.path.join(base, "orbit")
    print(f"Correctors: {len(correctors)} (+/-{kick:g} {unit}); movers: {len(movers)} (+/-{args.mover_step:g} um)"
          + (f"; not in the model, left out: {', '.join(unknown)}" if unknown else ""))
    with contextlib.redirect_stdout(io.StringIO()):
        written = write_model_response(twin, correctors, bpms, orbit, kick, log=print, movers=movers,
                                       mover_step_um=args.mover_step)
    if not written:
        raise SystemExit("None of the actuators exists in the model.")
    write_readme(base, interface_name, twin, kick, unit, written, movers=[m for m in movers if m in written],
                 mover_step_um=args.mover_step,
                 extra=[f"Machine snapshot: {os.path.abspath(state_file)}",
                        f"Actuators from: {os.path.abspath(actuators_file)}",
                        "Noise-free: one shot per state, no jitter, no BPM resolution; sextupoles off; elements aligned",
                        "Made by: beam-based-alignment/make_model_response.py"], noise="noise-free")
    print(f"Written: {orbit}  ({len(written)} actuators)")
    print("Load it as Trajectory data in the correctors + movers BBA. Compare it with a measured folder first: "
          "compare_response_folders.py")


if __name__ == "__main__":
    main()
