"""BBA application that corrects the orbit with correctors and quadrupole movers together.

The trajectory data folder is a SysID folder holding corrector pairs
(DATA_<corrector>_<p|m>...) and quadrupole-mover pairs (DATA_<quad>_<x|y>_<p|m>...), as
written by SysID_corrector_and_mover_GUI.py. Both response matrices are computed from it
(the corrector one as in BBA_GUI.py, the mover one as in BBA_QM_GUI.py), restricted to the
BPMs they share and placed side by side:

    columns: H correctors | V correctors | movers in x | movers in y
    rows:    x at each BPM, then y at each BPM

Correctors and movers have different units (corrector strength vs um), so each column is
divided by the actuator's maximum (Max strength for correctors, Max mover range for
movers) before solving, and the solution is scaled back. The objectives are those of the
QM BBA: hold the initial trajectory, BPMs to zero, and one specific BPM to zero. DFS and
WFS are not used. BBA_GUI.py and BBA_QM_GUI.py are unchanged.

Checking what was computed:
- after a trajectory folder is chosen, every actuator in the list shows whether the folder
  has data for it ("data", "data x,y", "no data", "x only");
- "Compute response matrix" opens a window with the actuators used (and why others are
  not), the combined matrix, its singular values, and the first step predicted from the
  current orbit without moving anything;
- every iteration prints each corrector change in its unit and each mover change in um,
  with the mover position read back after the move.
"""

import os
import sys
import time
from datetime import datetime
from traceback import print_exception

import numpy as np
from scipy.optimize import lsq_linear

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout,
                                 QLabel, QLineEdit, QMessageBox, QPushButton, QWidget)
except ImportError:
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout,
                                 QLabel, QLineEdit, QMessageBox, QPushButton, QWidget)

from BBA_GUI import BpmWeightsDelegate
from BBA_QM_GUI import MainWindow as QMBBAWindow
from beam_based_alignment.BBA_helpers.combined_actuators import (data_inventory, data_status, encoder_signs,
                                                                 ignored_text, match_selection,
                                                                 read_selection_file, selection_report)
from beam_based_alignment.BBA_helpers.combined_session import CombinedSessionRecord
from beam_based_alignment.BBA_helpers import response_snr
from beam_based_alignment.BBA_helpers import sextupoles as sx
from machine_interfaces.Backend.State import State

# Same list as SysID_corrector_and_mover_GUI.py: the final-focus quadrupoles of the ATF2
# extraction line, the ones whose mover read-backs are present in the 2026-11-19 machine
# data. The extraction-line quadrupoles QF1X ... QF21X have no mover.
ATF2_EXT_MOVERS = (
    "QM16FF", "QM15FF", "QM14FF", "QM13FF", "QM12FF", "QM11FF",
    "QD10BFF", "QD10AFF", "QF9BFF", "QF9AFF", "QD8FF", "QF7FF", "QD6FF",
    "QF5BFF", "QF5AFF", "QD4BFF", "QD4AFF", "QF3FF", "QD2BFF", "QD2AFF",
    "QF1FF", "QD0FF",
)
USABLE_MOVERS = {"ATF2_Ext": ATF2_EXT_MOVERS, "ATF2_Ext_RFT": ATF2_EXT_MOVERS}
DEFAULT_MOVER_RANGE_UM = 1000.0
MOVER_TOLERANCE_UM = 15.0  # same tolerance as apply_qmag_xyroll in the ATF2 interfaces
# Correctors in A (real ATF2 Ext). Their supplies read back in 1 mA steps (ZV9X: -0.00804 A written, -0.00800 A read),
# while InterfaceATF2_Ext.set_correctors wants the readback within 0.1 mA in 1 s. So the targets are rounded to 1 mA,
# and when the interface still gives up, BBA waits a little longer and accepts a readback within 1 mA.
CORRECTOR_STEP_A = 1e-3
CORRECTOR_TOLERANCE_A = 1e-3
CORRECTOR_SETTLE_S = 10.0
# How the orbit is judged in the plot, the log and the predicted step (the solver itself is unchanged).
ORBIT_METRICS = (("max", "Max |BPM|"), ("rms", "RMS"), ("norm", "Norm (as BBA_GUI)"))
# lsq_linear's own limit for method 'trf' is 100 iterations. With many actuators at their limits it needs more:
# on 2026-11-20 the 8th step stopped at 100 and converges in 147 (machine data rebuilt offline).
LSQ_MAX_ITER = 1000


class SolverNotConverged(RuntimeError):
    """lsq_linear stopped at LSQ_MAX_ITER. `x` is its last point, which is inside the bounds."""

    def __init__(self, message, x, nit):
        super().__init__(message)
        self.x = np.asarray(x, dtype=float)
        self.nit = int(nit)


def clean(value, digits=9):
    """Round away numerical noise (1e-17 steps) and -0 before printing."""
    value = float(value)
    return round(value, digits) + 0.0 if np.isfinite(value) else value


def fmt(value, unit):
    """Mover positions in um with 0.1 um, corrector strengths with 6 significant digits."""
    return f"{clean(value, 1):+.1f}" if unit == "um" else f"{clean(value):+.6g}"


def usable_movers(interface):
    """Quadrupole movers this interface can drive, in the interface's beamline order."""
    if not hasattr(interface, "apply_qmag_xyroll") or not hasattr(interface, "get_quadrupole_movers_names"):
        return []
    names = [str(name) for name in interface.get_quadrupole_movers_names()]
    allowed = USABLE_MOVERS.get(interface.get_name())
    return [name for name in names if allowed is None or name in allowed]


class MainWindow(CombinedSessionRecord, QMBBAWindow):
    """BBA window offering correctors and quadrupole movers in one list."""

    def __init__(self, interface, dir_name, nominal_state=None, start_state=None):
        self.mover_names = usable_movers(interface)
        self._corrector_max = (0.0, 0.0)
        self._inventory_key = None
        self._inventory = None
        self._encoder_signs = {}
        self._mover_before = {}
        super().__init__(interface, dir_name, nominal_state, start_state)
        self._configure_combined_window()
        # Own handlers: the selection file may hold correctors and movers, and the folder
        # inventory is shown in the actuator list once a trajectory folder is chosen.
        for button, slot in ((self.load_correctors_button, self._load_actuators_clicked),
                             (self.pushButton_8, self._pick_trajectory_data)):
            button.clicked.disconnect()
            button.clicked.connect(slot)

    # --- window ------------------------------------------------------------------------
    def _setup_corrector_controls(self):
        super()._setup_corrector_controls()
        self._corrector_max = (self.max_horizontal_current_spinbox.value(), self.max_vertical_current_spinbox.value())

    def _quadrupole_movers(self):
        # BBA_QM_GUI fills the actuator list with this: correctors first, then the movers.
        correctors = [str(name) for name in self.initial_state.get_correctors()["names"]]
        return correctors + [name for name in self.mover_names if name not in correctors]

    def _configure_combined_window(self):
        self.setWindowTitle(f"BBA Correctors + QM - {self.interface.get_name()}")
        self.groupBox_5.setTitle("Correctors and quadrupole movers")
        self.specific_bpm_label.setText("Specific BPM")
        self.compute_response_matrix_button.setText("Check response matrix")

        # The QM window turned the max-strength fields into mover ranges; give them back to the correctors.
        unit = getattr(self, "corrs_unit", "")
        self.current_groupbox_right.setTitle(f"Corrector max strength ({unit})" if unit else "Corrector max strength")
        self.horizontal_current_label.setText("H:")
        self.vertical_current_label.setText("V:")
        for spinbox, value in zip((self.max_horizontal_current_spinbox, self.max_vertical_current_spinbox), self._corrector_max):
            spinbox.setMaximum(1e6)
            spinbox.setDecimals(4)
            spinbox.setSingleStep(0.01)
            spinbox.setValue(value)

        self.mover_range_row = QWidget(self)
        row = QHBoxLayout(self.mover_range_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.mover_range_x_spinbox = QDoubleSpinBox(self)
        self.mover_range_y_spinbox = QDoubleSpinBox(self)
        row.addWidget(QLabel("Mover max range [um]"))
        for label, spinbox in (("X:", self.mover_range_x_spinbox), ("Y:", self.mover_range_y_spinbox)):
            spinbox.setMaximum(1e6)
            spinbox.setDecimals(0)
            spinbox.setSingleStep(10.0)
            spinbox.setValue(DEFAULT_MOVER_RANGE_UM)
            row.addWidget(QLabel(label))
            row.addWidget(spinbox)
        self.verticalLayout_3.insertWidget(5, self.mover_range_row)
        self.mover_range_row.setVisible(bool(self.mover_names))

        self.metric_row = QWidget(self)
        row = QHBoxLayout(self.metric_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Orbit metric (plot and log)"))
        self.metric_combo = QComboBox(self)
        for key, text in ORBIT_METRICS:
            self.metric_combo.addItem(text, key)
        self.metric_combo.setToolTip("Max |BPM|: largest |orbit - objective| over the BPMs used. RMS: root mean square. "
                                     "Norm: the square root of the sum of squares, as in BBA_GUI.py. "
                                     "The correction itself (least squares) is the same for all three.")
        row.addWidget(self.metric_combo, 1)
        self.verticalLayout_3.insertWidget(6, self.metric_row)

        self.stop_row = QWidget(self)
        row = QHBoxLayout(self.stop_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(f"Stop when orbit metric <= [{getattr(self, 'bpm_unit', 'mm')}]"))
        self.stop_threshold_spinbox = QDoubleSpinBox(self)
        self.stop_threshold_spinbox.setDecimals(3)
        self.stop_threshold_spinbox.setMaximum(1e6)
        self.stop_threshold_spinbox.setSingleStep(0.01)
        self.stop_threshold_spinbox.setValue(0.0)
        self.stop_threshold_spinbox.setSpecialValueText("off")
        self.stop_threshold_spinbox.setToolTip(
            "Before each iteration the orbit is measured; when its metric (the one chosen above, x and y together, "
            "against the objective) is at or below this value, the correction stops there. 0 = off (run all iterations).")
        row.addWidget(self.stop_threshold_spinbox, 1)
        self.verticalLayout_3.insertWidget(7, self.stop_row)

        # The weights' help still described DFS/WFS (BBA_GUI.py); here they are the QM BBA's objectives.
        for button, text in (
                (self.orbit_weight_tooltip, "Trajectory hold weight: keep the orbit at the one measured at START "
                                            "(the first iteration). 0 = not used."),
                (self.dispersion_weight_tooltip, "BPM->0 weight: bring every BPM used to zero."),
                (self.wakefield_weight_tooltip, "Specific BPM->0 weight: bring the BPM chosen in 'Specific BPM' to zero, "
                                                "in addition to the other objectives. 0 = not used."),
                (self.max_strength_tooltip, "Maximum corrector strength (+/-) during the correction. Each corrector column "
                                            "is divided by it before solving, so it also sets how much correctors are used "
                                            "compared with the movers. 0 = no limit and no scaling.")):
            button.setToolTip(text)
        # Which readings of the trajectory folder build R (2026-12-09). "Subtract jitter" acts on the orbit read
        # during the correction; this one acts on the SysID snapshots the response matrix is built from.
        self.response_js_checkbox = QCheckBox("R from jitter-subtracted readings", self)
        self.response_js_checkbox.setChecked(False)
        self.response_js_checkbox.setToolTip(
            "Build the response matrix from the jitter-subtracted readings of the trajectory folder "
            "('bpms_jitter_subtracted') instead of the raw readings. Make them first with\n"
            "  system-identification/jitter_subtract_sysid.py <SysID folder>\n"
            "and load <SysID folder>_jitter_subtracted as Trajectory data. The raw readings stay in the files. "
            "The choice is written to the run record (response_readings). 'Subtract jitter' is a different "
            "option: it acts on the orbit read during the correction.")
        # its own row under "Force triangular matrix" (2026-12-10: next to it the text was cut on a 1470 px screen)
        parent = getattr(self, "verticalLayout_3", None)
        index = parent.indexOf(self.triangular_checkbox_layout) if parent is not None else -1
        if index >= 0:
            row = QHBoxLayout()
            row.addWidget(self.response_js_checkbox)
            row.addStretch(1)
            parent.insertLayout(index + 1, row)
        else:
            self.triangular_checkbox_layout.addWidget(self.response_js_checkbox)
        # Keep only the responses at S/N >= a lower value (2026-12-10, for 12/11): S/N = |dO| / sigma of each element
        self.snr_cut_checkbox = QCheckBox("R: only responses with S/N >=", self)
        self.snr_cut_checkbox.setChecked(True)
        self.snr_cut_checkbox.setToolTip(
            "S/N of each element = |dO| / sigma, dO = (O+ - O-) / 2 of the actuator's +/- pair in the trajectory folder, "
            "sigma = the BPM noise the SysID used. Elements below the value are not used (set to 0: in the "
            "least-squares correction an element that is not used is a response of 0). A BPM with nothing left is "
            "left out. The S/N of every element is written next to the matrix (combined_response_snr.csv).")
        self.snr_cut_spinbox = QDoubleSpinBox(self)
        self.snr_cut_spinbox.setDecimals(1)
        self.snr_cut_spinbox.setRange(0.1, 1000.0)
        self.snr_cut_spinbox.setSingleStep(0.5)
        self.snr_cut_spinbox.setValue(3.0)
        self.snr_noise_input = QLineEdit(self)
        self.snr_noise_input.setPlaceholderText("sigma table: empty = the one the SysID used (record or bpm_noise_*.csv)")
        self.snr_noise_button = QPushButton("Browse...", self)
        self.snr_noise_button.clicked.connect(self._pick_snr_noise_file)
        self.snr_cut_checkbox.toggled.connect(lambda on: [w.setEnabled(on) for w in (self.snr_cut_spinbox,
                                                                                     self.snr_noise_input,
                                                                                     self.snr_noise_button)])
        snr_row = QHBoxLayout()
        for widget in (self.snr_cut_checkbox, self.snr_cut_spinbox, self.snr_noise_input, self.snr_noise_button):
            snr_row.addWidget(widget, 1 if widget is self.snr_noise_input else 0)
        index = parent.indexOf(self.triangular_checkbox_layout) if parent is not None else -1
        if index >= 0:
            parent.insertLayout(index + 2, snr_row)
        else:
            self.triangular_checkbox_layout.addLayout(snr_row)
        # FF sextupoles on or off during the correction (2026-12-11; before: always off). SysID measures R with them off.
        self.sextupoles_off_checkbox = QCheckBox("FF sextupoles off during BBA (set back when BBA ends)", self)
        self.sextupoles_off_checkbox.setChecked(True)
        self.sextupoles_off_checkbox.setToolTip(
            "On: at START the sextupoles are read, written to the run record, set to 0 and waited for (up to "
            f"{sx.WAIT_S:g} s, BBA stops if they do not read 0); when BBA ends (finished, STOP or error) they are set "
            "back to the values read at START and waited for. SysID measures R with the sextupoles off, so this is "
            "the same machine as R.\nOff: the sextupoles are not touched (only read and recorded); the orbit through "
            "them adds responses R does not have.")
        sext_row = QHBoxLayout()
        sext_row.addWidget(self.sextupoles_off_checkbox)
        sext_row.addStretch(1)
        index = parent.indexOf(self.triangular_checkbox_layout) if parent is not None else -1
        if index >= 0:
            parent.insertLayout(index + 3, sext_row)
        else:
            self.triangular_checkbox_layout.addLayout(sext_row)
        # The trajectory-hold reference is the orbit at START of each run, so this button has no effect here.
        self.pushButton_reset_ref_orbit.setVisible(False)
        self._refresh_metric_plots_for_mode()
        self._refresh_actuator_labels()

    def _pick_snr_noise_file(self):
        start = self.snr_noise_input.text().strip() or (self._data_dirs.get("traj") or {}).get("dir") or os.getcwd()
        path, _ = QFileDialog.getOpenFileName(self, "BPM noise (sigma) table", os.path.expanduser(start), "CSV (*.csv)")
        if path:
            self.snr_noise_input.setText(path)

    def _snr_cut(self):
        box = getattr(self, "snr_cut_checkbox", None)
        return float(self.snr_cut_spinbox.value()) if box is not None and box.isChecked() else None

    def _cut_below_snr(self, Rx, Ry, columns, bpms, pairs, snr_min):
        """Rx, Ry with the elements below S/N snr_min set to 0 (response_snr), and what was done."""
        folder = self._data_dirs["traj"]["dir"]
        given = os.path.expanduser(self.snr_noise_input.text().strip()) if hasattr(self, "snr_noise_input") else ""
        noise_file = given or response_snr.find_noise_table(folder)
        if not noise_file or not os.path.isfile(noise_file):
            raise RuntimeError(
                f"'R: only responses with S/N >= {snr_min:g}' needs the BPM noise (sigma) of the SysID, and none was "
                f"found for\n{folder}\n(no noise_table_file in its sysid_settings.json and no bpm_noise_*.csv in it).\n\n"
                "Choose the sigma table next to the option (for 11/20: corrector-mover-bba-notes/bpm-noise/"
                "bpm-1450-1500.csv), or untick the option.")
        sigma_x, sigma_y = response_snr.read_noise_table(noise_file, getattr(self, "bpm_unit", "mm"))
        heads = [(kind, name, plane) for kind, name, plane, *_ in columns]
        tags = [response_snr.column_tag(*head) for head in heads]
        changes = response_snr.pair_changes(pairs, bpms, tags, self._response_state)
        snr_x, snr_y, _dx, _dy = response_snr.snr_matrices(heads, bpms, changes, sigma_x, sigma_y)
        before = (Rx.copy(), Ry.copy())
        Rx, Ry, keep_x, keep_y = response_snr.keep_above(Rx, Ry, snr_x, snr_y, snr_min)
        labels = [f"{name}:{plane}" if kind == "mover" else name for kind, name, plane in heads]
        had = (np.max(np.abs(before[0]), axis=1) > 0) | (np.max(np.abs(before[1]), axis=1) > 0)
        left = (np.max(np.abs(Rx), axis=1) > 0) | (np.max(np.abs(Ry), axis=1) > 0)
        info = {"snr_min": snr_min, "noise_file": noise_file, "labels": labels, "snr_x": snr_x, "snr_y": snr_y,
                "keep_x": keep_x, "keep_y": keep_y, "bpms": list(bpms),
                "emptied_bpms": [b for b, h, l in zip(bpms, had, left) if h and not l],
                "lines": response_snr.summary_lines(labels, bpms, before[0], before[1], keep_x, keep_y, snr_min)}
        columns = [(kind, name, plane, Rx[:, j], Ry[:, j]) for j, (kind, name, plane, *_rest) in enumerate(columns)]
        return Rx, Ry, columns, info

    def _refresh_metric_plots_for_mode(self):
        super()._refresh_metric_plots_for_mode()
        self._plot_series(self.traj_ax, self.traj_canvas, [], [], [], title="Correctors + QM - orbit")

    def _is_mover(self, name):
        return name in getattr(self, "mover_names", ())

    def _update_corrector_weights(self, item):
        # Shown right of the name: mover or not, whether the loaded folder has data for it, and the weight.
        name = item.text()
        is_mover = self._is_mover(name)
        _usable, status = data_status(name, is_mover, getattr(self, "_inventory", None))
        parts = (["mover"] if is_mover else []) + ([status] if status else []) + [f"[w = {self.corrector_weights.get(name, 1.0):g}]"]
        item.setData(BpmWeightsDelegate.WEIGHTS_ROLE, " · ".join(parts))

    def _refresh_actuator_labels(self):
        for i in range(self.correctors_list.count()):
            self._update_corrector_weights(self.correctors_list.item(i))
        self.correctors_list.viewport().update()

    # --- orbit metric -------------------------------------------------------------------
    def _metric(self):
        combo = getattr(self, "metric_combo", None)
        return combo.currentData() if combo is not None else "norm"

    def _metric_label(self):
        return dict(ORBIT_METRICS)[self._metric()]

    def _calc_error(self, x_meas, y_meas, ref_x, ref_y, disp_x=None, disp_y=None):
        metric = self._metric()
        if metric == "norm":
            return super()._calc_error(x_meas, y_meas, ref_x, ref_y, disp_x, disp_y)
        x = np.atleast_2d(np.asarray(x_meas, dtype=float)).copy()
        y = np.atleast_2d(np.asarray(y_meas, dtype=float)).copy()
        faulty = (np.nanmean(x, axis=0) == 0.0) & (np.nanmean(y, axis=0) == 0.0)  # as BBA_GUI: a BPM reading exactly 0
        x[:, faulty] = np.nan
        y[:, faulty] = np.nan
        dx = x - np.asarray(ref_x, dtype=float).reshape(1, -1) - np.asarray(0 if disp_x is None else disp_x, dtype=float).reshape(1, -1)
        dy = y - np.asarray(ref_y, dtype=float).reshape(1, -1) - np.asarray(0 if disp_y is None else disp_y, dtype=float).reshape(1, -1)
        fx, fy, fall = (np.array([self._metric_value(*rows) for rows in zip(*args)]) for args in ((dx,), (dy,), (dx, dy)))

        def mean_std(values):
            values = values[np.isfinite(values)]
            if values.size == 0:
                return float("nan"), float("nan")
            return float(np.mean(values)), (float(np.std(values, ddof=1)) if values.size > 1 else 0.0)

        (mx, sx), (my, sy), (ma, sa) = mean_std(fx), mean_std(fy), mean_std(fall)
        return mx, my, sx, sy, ma, sa

    def _metric_value(self, *deviations):
        values = np.concatenate([np.asarray(d, dtype=float).ravel() for d in deviations])
        values = values[np.isfinite(values)]
        if values.size == 0:
            return float("nan")
        if self._metric() == "max":
            return float(np.max(np.abs(values)))
        if self._metric() == "rms":
            return float(np.sqrt(np.mean(values ** 2)))
        return float(np.sqrt(np.sum(values ** 2)))

    def _orbit_summary(self, bpms, dx, dy):
        """'max|x| 0.83 mm at MQF6X, max|y| ... ; RMS x ..., y ...' for the log."""
        unit = getattr(self, "bpm_unit", "mm")
        parts = []
        for plane, d in (("x", np.asarray(dx, dtype=float)), ("y", np.asarray(dy, dtype=float))):
            if np.isfinite(d).any():
                i = int(np.nanargmax(np.abs(d)))
                parts.append(f"max|{plane}| {abs(d[i]):.4g} {unit} at {bpms[i]}")
        rms = [np.sqrt(np.nanmean(np.asarray(d, dtype=float) ** 2)) if np.isfinite(d).any() else np.nan for d in (dx, dy)]
        return ", ".join(parts) + f"; RMS x {rms[0]:.4g}, y {rms[1]:.4g} {unit}"

    # --- trajectory data and its inventory ----------------------------------------------
    def _current_inventory(self):
        info = self._data_dirs.get("traj")
        if not (info and info.get("ok") and info.get("pairs")):
            return None
        key = (info.get("dir"), len(info["pairs"]))
        if key != self._inventory_key:
            self._inventory_key, self._inventory = key, data_inventory(info["pairs"])
            self._encoder_signs = encoder_signs(info["pairs"])
        return self._inventory

    def _flipped_encoders(self):
        return [f"{name}:{axis}" for (name, axis), ratio in sorted(self._encoder_signs.items()) if ratio < 0]

    def _pick_trajectory_data(self):
        self._pick_and_load_traj_data()
        inventory = self._current_inventory()
        self._refresh_actuator_labels()
        if inventory is None:
            return
        message = self._inventory_report(inventory) + "\n" + self._select_sysid_bpms()
        self.log(message.replace("\n", " | "))
        QMessageBox.information(self, "Trajectory data", message)

    def _select_sysid_bpms(self):
        """With no BPM selected (= every BPM), select the BPMs the SysID used (its bpms.txt)."""
        selected = [self.bpms_list.item(i) for i in range(self.bpms_list.count()) if self.bpms_list.item(i).isSelected()]
        if selected:
            return f"BPMs: your selection of {len(selected)} is kept."
        path = os.path.join(self._data_dirs["traj"]["dir"], "bpms.txt")
        if not os.path.isfile(path):
            return "BPMs: none selected, so every BPM is used (the folder has no bpms.txt)."
        names = set(read_selection_file(path))
        items = [self.bpms_list.item(i) for i in range(self.bpms_list.count())]
        chosen = [item for item in items if str(item.data(Qt.ItemDataRole.UserRole)) in names]
        for item in chosen:
            item.setSelected(True)
        return (f"BPMs: none were selected, so the {len(chosen)} BPMs of the SysID (bpms.txt) are now selected. "
                "Change the selection in the BPM list if needed.")

    def _inventory_report(self, inventory):
        correctors, movers = inventory
        complete = [name for name, planes in movers.items() if planes["x"] and planes["y"]]
        partial = [name for name in movers if name not in complete]
        lines = [f"Folder: {self._data_dirs['traj']['dir']}",
                 f"Correctors measured ({len(correctors)}): {', '.join(correctors) or 'none'}",
                 f"Quadrupole movers measured in x and y ({len(complete)}): {', '.join(complete) or 'none'}"]
        if partial:
            lines.append(f"Movers with only one plane (not usable): {', '.join(partial)}")
        flipped = self._flipped_encoders()
        if flipped:
            lines.append(f"Encoder counts opposite to the setpoint (handled, response is per setpoint): {', '.join(flipped)}")
        if not movers:
            lines.append("\nThis folder has no quadrupole-mover measurement, so only correctors can be used. "
                         "Measure the movers with SysID_corrector_and_mover_GUI.py (select them in its list, "
                         "or load a selection file that names them).")
        unknown = [name for name in correctors if name not in self._quadrupole_movers()]
        if unknown:
            lines.append(f"Not in this window's list (ignored): {', '.join(unknown)}")
        return "\n".join(lines)

    # --- loading a selection file -----------------------------------------------------------
    def _load_actuators_clicked(self):
        try:
            info = self._data_dirs.get("traj") or {}
            start_dir = info.get("dir") or self.dir_name or os.path.expanduser("~/CERN-Flight_Simulator-Data")
            filename, _ = QFileDialog.getOpenFileName(self, "Load actuators (correctors and movers)",
                                                      os.path.join(os.path.expanduser(start_dir), "actuators.txt"), "Text (*.txt)")
            if not filename:
                return
            names = read_selection_file(filename)
            if os.path.basename(filename) in ("correctors.txt", "quadrupole_movers.txt"):
                # correctors.txt and quadrupole_movers.txt of one SysID folder are loaded together
                for other in ("correctors.txt", "quadrupole_movers.txt"):
                    path = os.path.join(os.path.dirname(filename), other)
                    if other != os.path.basename(filename) and os.path.isfile(path):
                        names += read_selection_file(path)
            names = list(dict.fromkeys(names))
            items = {self.correctors_list.item(i).text(): self.correctors_list.item(i) for i in range(self.correctors_list.count())}
            quadrupoles = getattr(self.interface, "quadrupoles", None) or getattr(self.interface, "Qmagnames", None) or []
            found, ignored = match_selection(names, items, self.mover_names, quadrupoles)
            report = selection_report(filename, found, ignored, self.mover_names)
            self.log(report.replace("\n", " | "))
            if not found:
                QMessageBox.warning(self, "Load actuators", f"No actuator of this window is listed in\n{filename}\n\n" + ignored_text(ignored))
                return
            self.correctors_list.clearSelection()
            for name in found:
                items[name].setSelected(True)
            QMessageBox.information(self, "Load actuators", report)
        except Exception as exc:
            QMessageBox.critical(self, "Load actuators", f"Could not load the selection:\n{exc}")

    # --- the combined response matrix ---------------------------------------------------
    def _specific_bpm_weight(self):
        try:
            return float(self.lineEdit_3.text().strip())
        except ValueError:
            return 0.0

    def _selected_actuators(self):
        actuators, bpms_selected = self._get_selection()
        return [name for name in actuators if self.corrector_weights.get(name, 1.0) > 0], list(bpms_selected)

    def _unit(self, kind):
        return "um" if kind == "mover" else (getattr(self, "corrs_unit", "") or "")

    def _response_readings(self):
        box = getattr(self, "response_js_checkbox", None)
        return "jitter_subtracted" if box is not None and box.isChecked() else "raw"

    def _build_model(self, actuators, bpms_selected, use_jitter=False):
        """Combined response matrix for the selected actuators, with the reason each unused actuator is left out."""
        inventory = self._current_inventory()
        if inventory is None:
            raise RuntimeError("Please select a trajectory data directory (a SysID folder with corrector and/or mover data).")
        if not actuators:
            raise RuntimeError("No actuator selected (or all weights are zero).")

        self.response_readings = self._response_readings()
        if self.response_readings != "raw":
            self.log("Response matrix from the jitter-subtracted readings of the trajectory folder")
        notes = {}
        usable = []
        for name in actuators:
            ok, status = data_status(name, self._is_mover(name), inventory)
            if ok:
                usable.append(name)
            else:
                notes[name] = f"{status} in the trajectory folder" + (" (a mover needs x and y)" if self._is_mover(name) else "")
        correctors = [name for name in usable if not self._is_mover(name)]
        movers = [name for name in usable if self._is_mover(name)]
        if not usable:
            raise RuntimeError("None of the selected actuators has data in the trajectory folder.\n\n"
                               + self._inventory_report(inventory))

        if use_jitter:
            self._build_jitter_model_for_correction(actuators=usable, bpms=bpms_selected)
        bpms = self._qm_control_bpms(usable, bpms_selected)
        if use_jitter and self.jitter_model is not None:
            refs = set(self.jitter_model["reference_bpms"])
            bpms = [bpm for bpm in bpms if bpm not in refs]
            self.log("Removed jitter reference BPMs from correction targets")
        if not bpms:
            raise RuntimeError("No BPMs selected downstream of the first actuator.")

        pairs = self._data_dirs["traj"]["pairs"]
        parts = []
        if correctors:
            Rxx, Ryy, Rxy, Ryx, _B0x, _B0y, hcorrs, vcorrs, bpms_c = self._compute_response_matrix(
                pairs=pairs, correctors=correctors, bpms=bpms, triangular=self._force_triangular())
            for name in correctors:
                if name not in hcorrs and name not in vcorrs:
                    notes[name] = ("left out by the corrector fit: downstream of the last BPM, not in the recorded "
                                   "sequence, or its excitation was not executed (see the terminal)")
            columns = [("corr", name, "x", Rxx[:, j], Ryx[:, j]) for j, name in enumerate(hcorrs)]
            columns += [("corr", name, "y", Rxy[:, j], Ryy[:, j]) for j, name in enumerate(vcorrs)]
            parts.append((list(bpms_c), columns))
        if movers:
            response = self._creating_qm_response_matrices(selected_corrs=movers, selected_bpms=bpms, triangular=True)
            q = list(response["qcorrs"])
            for name in movers:
                if name not in q:
                    notes[name] = "left out by the mover fit (no valid x and y pair)"
            columns = [("mover", name, "x", response["R_xx"][:, j], response["R_yx"][:, j]) for j, name in enumerate(q)]
            columns += [("mover", name, "y", response["R_xy"][:, j], response["R_yy"][:, j]) for j, name in enumerate(q)]
            parts.append((list(response["bpms"]), columns))

        common = [bpm for bpm in bpms if all(bpm in part_bpms for part_bpms, _ in parts)]
        if not common:
            raise RuntimeError("No BPM is shared by the corrector and quadrupole-mover response matrices.")
        columns = []
        for part_bpms, part_columns in parts:
            rows = [part_bpms.index(bpm) for bpm in common]
            columns += [(kind, name, plane, np.asarray(rx, float)[rows], np.asarray(ry, float)[rows])
                        for kind, name, plane, rx, ry in part_columns]
        if not columns:
            raise RuntimeError("No actuator has measured response data.")

        Rx = np.nan_to_num(np.column_stack([rx for *_, rx, _ry in columns]))
        Ry = np.nan_to_num(np.column_stack([ry for *_, _rx, ry in columns]))
        if self.remove_coupling_checkbox.isChecked():
            # "Remove coupling": an x column moves only x, a y column only y (as Rxy = Ryx = 0 in BBA_GUI.py)
            for j, (_kind, _name, plane, *_rest) in enumerate(columns):
                (Ry if plane == "x" else Rx)[:, j] = 0.0
            columns = [(kind, name, plane, Rx[:, j], Ry[:, j]) for j, (kind, name, plane, *_rest) in enumerate(columns)]
        snr_cut = None
        if self._snr_cut() is not None:
            Rx, Ry, columns, snr_cut = self._cut_below_snr(Rx, Ry, columns, common, pairs, self._snr_cut())
        # A BPM no actuator moves (no beam, saturated or broken reading, e.g. a constant 9.9999 mm)
        # cannot be corrected: it would only add a constant to the objective and the plotted RMS.
        peak = max(float(np.max(np.abs(Rx))), float(np.max(np.abs(Ry))), 0.0)
        live = (np.max(np.abs(Rx), axis=1) > 1e-9 * peak) | (np.max(np.abs(Ry), axis=1) > 1e-9 * peak)
        dead_bpms = [bpm for bpm, ok in zip(common, live) if not ok]
        if dead_bpms and live.any():
            common = [bpm for bpm, ok in zip(common, live) if ok]
            Rx, Ry = Rx[live], Ry[live]
            columns = [(kind, name, plane, rx[live], ry[live]) for kind, name, plane, rx, ry in columns]
        max_h, max_v = self.max_horizontal_current_spinbox.value(), self.max_vertical_current_spinbox.value()
        range_x, range_y = self.mover_range_x_spinbox.value(), self.mover_range_y_spinbox.value()
        limits = np.array([(max_h if plane == "x" else max_v) if kind == "corr" else (range_x if plane == "x" else range_y)
                           for kind, _name, plane, *_ in columns], dtype=float)
        limits = np.where(limits > 0, limits, np.inf)
        scale = np.where(np.isfinite(limits), limits, 1.0)  # column scale: the actuator's practical maximum
        labels = [f"{name}:{plane}" if kind == "mover" else name for kind, name, plane, *_ in columns]
        zero = [label for label, norm in zip(labels, np.linalg.norm(np.vstack([Rx, Ry]), axis=0)) if norm == 0]
        for label in zero:
            notes.setdefault(label.split(":")[0], "")
            notes[label.split(":")[0]] = (notes[label.split(":")[0]] + f" {label}: response is all zero (no selected BPM downstream).").strip()
        scaled = np.vstack([Rx, Ry]) * scale
        singular = np.linalg.svd(scaled, compute_uv=False) if scaled.size else np.zeros(0)
        _w1, _w2, _w3, rcond, *_ = self._read_params()

        used = {name for _kind, name, *_ in columns}
        rows = []
        for name in actuators:
            kind = "mover" if self._is_mover(name) else "corrector"
            note = notes.get(name, "")
            flipped = [axis for axis in "xy" if self._encoder_signs.get((name, axis), 1.0) < 0]
            if flipped:
                note = (note + f" Encoder counts opposite to the setpoint in {','.join(flipped)} (response is per setpoint).").strip()
            rows.append((name, kind, data_status(name, kind == "mover", inventory)[1], name in used, note))
        return {
            "folder": self._data_dirs["traj"]["dir"], "bpms": list(common),
            "columns": [(kind, name, plane) for kind, name, plane, *_ in columns],
            "labels": labels, "units": [self._unit(kind) for kind, *_ in columns],
            "Rx": Rx, "Ry": Ry, "limits": limits, "scale": scale,
            "weights": np.array([self.corrector_weights.get(name, 1.0) for _kind, name, *_ in columns], dtype=float),
            "singular": singular, "rcond": rcond,
            "kept": int(np.sum(singular > rcond * singular.max())) if singular.size else 0,
            "actuator_rows": rows, "notes": notes, "bpm_unit": getattr(self, "bpm_unit", "mm"),
            "zero_columns": zero, "dead_bpms": dead_bpms, "limits_set": {"corrector": (max_h, max_v), "mover_um": (range_x, range_y)},
            "snr_cut": snr_cut,
        }

    def _log_model(self, model):
        n_corr = sum(kind == "corr" for kind, *_ in model["columns"])
        n_mover = sum(kind == "mover" for kind, *_ in model["columns"])
        self.log(f"Combined matrix: {2 * len(model['bpms'])} rows ({len(model['bpms'])} BPMs) x {len(model['columns'])} columns "
                 f"({n_corr} corrector, {n_mover} mover): {', '.join(model['labels'])}")
        for name, note in model["notes"].items():
            self.log(f"  {name}: {note}")
        cut = model.get("snr_cut")
        if cut:
            self.log(f"Responses kept only at S/N >= {cut['snr_min']:g} (sigma from {cut['noise_file']}):")
            for line in cut["lines"]:
                self.log(line)
        else:
            self.log("All responses used (the S/N option is off)")
        emptied = set(cut["emptied_bpms"]) if cut else set()
        if model["dead_bpms"]:
            dead = [b for b in model["dead_bpms"] if b not in emptied]
            if dead:
                self.log(f"  BPMs left out (no actuator moves them: no beam or a constant reading): {', '.join(dead)}")
            gone = [b for b in model["dead_bpms"] if b in emptied]
            if gone:
                self.log(f"  BPMs left out (every response below S/N {cut['snr_min']:g}): {', '.join(gone)}")
        flipped = self._flipped_encoders()
        if flipped:
            self.log(f"  Encoder counts opposite to the setpoint: {', '.join(flipped)} (the matrix is per setpoint, as the movers are commanded)")
        unscaled = sorted({f"{'corrector' if kind == 'corr' else 'mover'} {plane}"
                           for (kind, _n, plane), lim in zip(model["columns"], model["limits"]) if not np.isfinite(lim)})
        if unscaled:
            self.log(f"WARNING: no maximum set for {', '.join(unscaled)}: those columns are not scaled and not limited. "
                     "Set Corrector max strength / Mover max range so correctors and movers are weighed in comparable units.")
        s = model["singular"]
        if s.size:
            self.log(f"Combined A (scaled): smax={s.max():.6g}, smin={s.min():.6g}, kept={model['kept']}/{s.size} with rcond={model['rcond']:g}")

    def _save_model(self, model, folder=None):
        folder = folder or self._session_dir
        os.makedirs(folder, exist_ok=True)
        base = os.path.join(folder, "combined_response_matrix")
        rows = [f"{bpm}:x" for bpm in model["bpms"]] + [f"{bpm}:y" for bpm in model["bpms"]]
        matrix = np.vstack([model["Rx"], model["Ry"]])
        with open(base + ".csv", "w") as file:
            file.write("# orbit change per unit of each actuator: "
                       f"{model['bpm_unit']} per corrector unit ({self._unit('corr')}) or per um of a mover\n")
            file.write("row," + ",".join(f"{label} [{unit}]" for label, unit in zip(model["labels"], model["units"])) + "\n")
            for name, values in zip(rows, matrix):
                file.write(name + "," + ",".join(f"{v:.9g}" for v in values) + "\n")
        np.savez(base + ".npz", R=matrix, rows=np.array(rows), columns=np.array(model["labels"]), units=np.array(model["units"]),
                 limits=model["limits"], singular_values=model["singular"], bpms=np.array(model["bpms"]))
        cut = model.get("snr_cut")
        if cut:  # all the BPMs the cut looked at (also the ones left out afterwards)
            response_snr.write_snr_csv(os.path.join(folder, "combined_response_snr.csv"), cut["labels"], cut["bpms"],
                                       cut["snr_x"], cut["snr_y"], cut["keep_x"], cut["keep_y"], cut["snr_min"],
                                       cut["noise_file"])
        return base + ".csv"

    def _display_response_matrix(self):
        from beam_based_alignment.BBA_helpers.CombinedResponseDialog import CombinedResponseDialog

        try:
            actuators, bpms_selected = self._selected_actuators()
            model = self._build_model(actuators, bpms_selected)
        except Exception as exc:
            QMessageBox.critical(self, "Check response matrix", str(exc))
            print_exception(exc)
            return
        self._log_model(model)
        folder = self._data_dirs["traj"]["dir"]
        dialog = CombinedResponseDialog(model, predict=lambda: self._predict_first_step(model),
                                        save=lambda: self._save_model(model, folder=os.path.join(folder, "BBA_combined_check")),
                                        parent=self)
        self._response_dialog = dialog
        dialog.show()

    # --- one correction step ---------------------------------------------------------------
    def _objective(self):
        w1, w2, _w3, rcond, iters, gain, beta, transmission = self._read_params()
        return {"w1": w1, "w2": w2, "w3": self._specific_bpm_weight(), "spec_bpm": self.specific_bpm_combo.currentText().strip(),
                "rcond": rcond, "iters": iters, "gain": gain, "beta": beta, "transmission": transmission}

    def _solve_correction(self, A_weighted, B_weighted, corrector_weights, gain, beta, rcond, lower_bounds, upper_bounds):
        """BBA_GUI._solve_correction with LSQ_MAX_ITER iterations. When lsq_linear stops at that limit,
        SolverNotConverged carries its last point instead of a plain error, so the caller can offer it."""
        A_solver = A_weighted.copy()
        b_solver = -gain * B_weighted.ravel()
        if beta > 0:
            L = np.diag(np.sqrt(corrector_weights * beta))
            A_solver = np.vstack((A_solver, L))
            b_solver = np.concatenate((b_solver, np.zeros(len(corrector_weights))))
        else:
            U, s, Vt = np.linalg.svd(A_solver, full_matrices=False)
            keep = s > rcond * s.max()
            if not keep.any():
                raise RuntimeError("No response matrix directions remain after applying rcond.")
            A_solver = np.vstack((np.diag(s[keep]) @ Vt[keep, :], s.max() * Vt[~keep, :]))
            b_solver = np.concatenate((U[:, keep].T @ b_solver, np.zeros(int((~keep).sum()))))
        result = lsq_linear(A_solver, b_solver, (lower_bounds, upper_bounds), max_iter=LSQ_MAX_ITER)
        if result.status == 0:
            raise SolverNotConverged(f"lsq_linear did not converge in {result.nit} iterations ({result.message})",
                                     result.x, result.nit)
        if not result.success:
            raise RuntimeError(result.message)
        return result.x

    def _confirm_unconverged_step(self, exc, before, after, n_at_limit):
        """Ask whether to apply the last point of a solver that did not converge. True = apply."""
        unit = getattr(self, "bpm_unit", "mm")
        answer = QMessageBox.question(
            self, "Solver did not converge",
            f"The solver (lsq_linear) did not converge in {exc.nit} iterations.\n\n"
            f"Its last point is inside the limits but may not be the best step.\n"
            f"Predicted with the response matrix: max |orbit - objective| {before:.3g} -> {after:.3g} {unit}; "
            f"{n_at_limit} actuator(s) at a limit.\n\n"
            "Apply this step? No stops the correction and moves nothing.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _compute_targets(self, model, objective, O0x, O0y, B0x, B0y, current, confirm=True):
        """Targets for one step. When the solver does not converge, its last point is used: during a correction
        only if the operator agrees (confirm=True), in a preview (confirm=False) with a note in the log."""
        Rx, Ry, bpms = model["Rx"], model["Ry"], model["bpms"]
        w1, w2, w3, spec_bpm = objective["w1"], objective["w2"], objective["w3"], objective["spec_bpm"]
        blocks_A, blocks_B = [], []
        if w1 > 0:
            blocks_A += [w1 * Rx, w1 * Ry]
            blocks_B += [w1 * (O0x - B0x), w1 * (O0y - B0y)]
        if w2 > 0:
            blocks_A += [w2 * Rx, w2 * Ry]
            blocks_B += [w2 * O0x, w2 * O0y]
        if w3 > 0 and spec_bpm in bpms:
            i = bpms.index(spec_bpm)
            blocks_A += [w3 * Rx[i:i + 1], w3 * Ry[i:i + 1]]
            blocks_B += [w3 * O0x[i:i + 1], w3 * O0y[i:i + 1]]
        if not blocks_A:
            raise RuntimeError("All objective weights are zero.")
        A = np.vstack(blocks_A)
        B = np.concatenate(blocks_B).astype(float)
        missing = ~np.isfinite(B)
        A[missing, :] = 0.0
        B[missing] = 0.0
        limits, scale = model["limits"], model["scale"]
        lower = (-limits - current) / scale
        upper = (limits - current) / scale
        try:
            z = self._solve_correction(A * scale, B.reshape(-1, 1), model["weights"], objective["gain"], objective["beta"],
                                       objective["rcond"], lower, upper)
        except SolverNotConverged as exc:
            z = exc.x
            before = float(np.max(np.abs(B))) if B.size else float("nan")
            after = float(np.max(np.abs(B + (A * scale) @ z))) if B.size else float("nan")
            n_at_limit = int(np.sum(np.isclose(z, lower, rtol=0, atol=1e-6) | np.isclose(z, upper, rtol=0, atol=1e-6)))
            self.log(f"{exc}. Its last point predicts max |orbit - objective| {before:.4g} -> {after:.4g}; "
                     f"{n_at_limit} actuator(s) at a limit.")
            if confirm and not self._confirm_unconverged_step(exc, before, after, n_at_limit):
                raise RuntimeError(f"Stopped: the solver did not converge in {exc.nit} iterations; nothing was moved.") from exc
            self.log("The last point of the solver is used" + (" (accepted by the operator)." if confirm else " for this prediction."))
        step = z * scale
        targets = np.clip(current + step, -limits, limits)
        in_amps = np.array([kind == "corr" and unit == "A" for (kind, *_), unit in zip(model["columns"], model["units"])])
        if in_amps.any():  # what the supply can actually be set to (see CORRECTOR_STEP_A)
            rounded = np.round(targets / CORRECTOR_STEP_A) * CORRECTOR_STEP_A
            rounded = np.where(np.abs(rounded) > limits, np.trunc(targets / CORRECTOR_STEP_A) * CORRECTOR_STEP_A, rounded)
            targets = np.where(in_amps, rounded + 0.0, targets)
        return targets, B

    def _centering(self, model, objective):
        return objective["w2"] > 0 or (objective["w3"] > 0 and objective["spec_bpm"] in model["bpms"])

    def _predict_first_step(self, model):
        """First step from the current orbit; reads the BPMs and the actuators, moves nothing."""
        objective = self._objective()
        state = self._apply_jitter_subtraction_to_state(self.interface.get_state())
        orbit = state.get_orbit(model["bpms"])
        O0x = np.asarray(orbit["x"], dtype=float).reshape(-1)
        O0y = np.asarray(orbit["y"], dtype=float).reshape(-1)
        current, _corr_now, _mover_now = self._actuator_settings(model["columns"])
        targets, _B = self._compute_targets(model, objective, O0x, O0y, O0x, O0y, current, confirm=False)
        step = targets - current
        Px = O0x + model["Rx"] @ step
        Py = O0y + model["Ry"] @ step
        reference = (np.zeros_like(O0x), np.zeros_like(O0y)) if self._centering(model, objective) else (O0x, O0y)

        def rms(values):
            values = values[np.isfinite(values)]
            return float(np.sqrt(np.mean(values ** 2))) if values.size else float("nan")

        at_limit = [label for label, target, limit in zip(model["labels"], targets, model["limits"])
                    if np.isfinite(limit) and abs(abs(target) - limit) <= 1e-9 * max(limit, 1.0)]
        rows = [(label, unit, fmt(now, unit), fmt(delta, unit), fmt(target, unit), fmt(limit, unit) if np.isfinite(limit) else "none",
                 "at limit" if label in at_limit else "")
                for label, unit, now, delta, target, limit in zip(model["labels"], model["units"], current, step, targets, model["limits"])]
        def peak(values):
            finite = np.where(np.isfinite(values), np.abs(values), -1.0)
            i = int(np.argmax(finite))
            return (float(finite[i]), model["bpms"][i]) if finite[i] >= 0 else (float("nan"), "-")

        result = {"rows": rows, "gain": objective["gain"], "bpms": model["bpms"], "at_limit": ", ".join(at_limit),
                  "metric": self._metric_label(),
                  "max_before": (peak(O0x - reference[0]), peak(O0y - reference[1])),
                  "max_after": (peak(Px - reference[0]), peak(Py - reference[1])),
                  "rms_before": (rms(O0x - reference[0]), rms(O0y - reference[1])),
                  "rms_after": (rms(Px - reference[0]), rms(Py - reference[1])),
                  "orbit_x": (O0x, Px), "orbit_y": (O0y, Py)}
        self.log("Predicted first step (nothing moved): " + "; ".join(
            f"{label} {fmt(delta, unit)} {unit}" for label, unit, delta in zip(model["labels"], model["units"], step)))
        return result

    # --- reading and setting the actuators ----------------------------------------------
    def _mover_positions(self, names):
        """{name: (x, y, roll, x read back, y read back)}; read back = encoder (xact/yact) if present, else setpoint."""
        if not names:
            return {}
        q = self.interface.get_quadrupoles(list(names))
        out = {}
        for i, name in enumerate(q["names"]):
            def value(key, fallback=np.nan):
                arr = np.asarray(q.get(key, []), dtype=float).ravel()
                return float(arr[i]) if arr.size > i else fallback
            x, y, roll = value("xdes"), value("ydes"), value("rolldes", 0.0)
            xr, yr = value("xact", x), value("yact", y)
            out[str(name)] = (x, y, roll, xr if np.isfinite(xr) else x, yr if np.isfinite(yr) else y)
        return out

    def _actuator_settings(self, columns):
        """Current setting of every column (corrector bdes or mover position in um), and the mover rolls."""
        corr_names = list(dict.fromkeys(name for kind, name, *_ in columns if kind == "corr"))
        mover_names = list(dict.fromkeys(name for kind, name, *_ in columns if kind == "mover"))
        corr_now = {}
        if corr_names:
            bdes, bact = self._corrector_readings(corr_names)
            mismatch = ~np.isclose(bact, bdes, rtol=0.0, atol=0.05)
            if mismatch.any():
                raise RuntimeError("Corrector readback differs from its setpoint before correction: " + ", ".join(
                    f"{n} (bdes={d:.6g}, bact={a:.6g})" for n, d, a, bad in zip(corr_names, bdes, bact, mismatch) if bad))
            corr_now = dict(zip(corr_names, bdes))
        positions = self._mover_positions(mover_names)
        self._mover_before = positions
        mover_now = {name: pos[:3] for name, pos in positions.items()}
        missing = [name for name in mover_names if name not in mover_now or not np.all(np.isfinite(mover_now[name][:2]))]
        if missing:
            raise RuntimeError(f"No mover position read back for: {', '.join(missing)}")
        current = np.array([corr_now[name] if kind == "corr" else mover_now[name][0 if plane == "x" else 1]
                            for kind, name, plane, *_ in columns], dtype=float)
        return current, corr_now, mover_now

    def _apply_settings(self, columns, targets, mover_now):
        corr = {name: value for (kind, name, *_), value in zip(columns, targets) if kind == "corr"}
        if corr and self.interface.set_correctors(list(corr), np.array(list(corr.values()), dtype=float)) is False:
            self._settle_correctors(corr)
        moved = {name: list(mover_now[name]) for kind, name, *_ in columns if kind == "mover"}
        for (kind, name, plane, *_), value in zip(columns, targets):
            if kind == "mover":
                moved[name][0 if plane == "x" else 1] = float(value)
        if moved:
            names = list(moved)
            self.interface.apply_qmag_xyroll(names, np.array([moved[n][0] for n in names]),
                                             np.array([moved[n][1] for n in names]),
                                             np.array([moved[n][2] for n in names]), wait=True)

    def _settle_correctors(self, corr):
        """The interface gave up on the readback: wait up to CORRECTOR_SETTLE_S for every corrector to be within
        CORRECTOR_TOLERANCE_A of its target (correctors in A only); stop BBA if one is still off."""
        names = list(corr)
        target = np.array([corr[name] for name in names], dtype=float)
        in_amps = (getattr(self, "corrs_unit", "") or "") == "A"
        t0 = time.monotonic()
        while True:
            bdes, bact = self._corrector_readings(names)
            off = ~(np.abs(bact - target) <= CORRECTOR_TOLERANCE_A)
            if in_amps and not off.any():
                self.log(f"Correctors read back within {CORRECTOR_TOLERANCE_A * 1e3:g} mA of their targets after "
                         f"{time.monotonic() - t0 + 0.0:.1f} s more (the interface wants {1e-4 * 1e3:g} mA): continuing.")
                return
            if not in_amps or time.monotonic() - t0 >= CORRECTOR_SETTLE_S:
                break
            QApplication.processEvents()
            time.sleep(0.2)
        detail = ", ".join(f"{n} target {t:+.4f}, setpoint {d:+.4f}, readback {a:+.4f}"
                           for n, t, d, a, bad in zip(names, target, bdes, bact, off) if bad)
        self.log(f"Correctors not at their targets: {detail}")
        raise RuntimeError("BBA stopped: correctors did not reach their requested currents "
                           f"(the correction is not reliable).\n\n{detail}")

    def _log_step(self, model, current, targets):
        """One line per actuator: corrector in its unit, mover in um with what the mover reports after the move.

        A mover is flagged when its setpoint read back is not the request, or when its encoder moved by a
        different amount than requested (the encoder sign is taken from the SysID data, so QF1FF/QD0FF in x,
        whose encoders count the other way, are not flagged for that).
        """
        movers = list(dict.fromkeys(name for kind, name, *_ in model["columns"] if kind == "mover"))
        after_pos = self._mover_positions(movers) if movers else {}
        width = max(len(label) for label in model["labels"])
        off = []
        for (kind, name, plane), label, unit, before, after in zip(model["columns"], model["labels"], model["units"], current, targets):
            text = (f"  {label:<{width}}  {'corrector' if kind == 'corr' else 'mover    '}  {fmt(before, unit)} -> {fmt(after, unit)} {unit}"
                    f"  (step {fmt(after - before, unit)} {unit})")
            if kind == "mover" and name in after_pos:
                k = 0 if plane == "x" else 1
                setpoint = after_pos[name][k]
                sign = 1.0 if self._encoder_signs.get((name, plane), 1.0) >= 0 else -1.0
                moved = after_pos[name][3 + k] - self._mover_before.get(name, after_pos[name])[3 + k]
                text += f"  setpoint {fmt(setpoint, 'um')}, encoder moved {fmt(moved, 'um')} um"
                problems = []
                if abs(setpoint - after) > MOVER_TOLERANCE_UM:
                    problems.append(f"setpoint {fmt(setpoint - after, 'um')} um from the request")
                if abs(sign * moved - (after - before)) > MOVER_TOLERANCE_UM:
                    problems.append(f"encoder moved {fmt(sign * moved, 'um')} um instead of {fmt(after - before, 'um')} um"
                                    + (" (sign corrected: encoder counts opposite to the setpoint)" if sign < 0 else ""))
                if problems:
                    text += "  WARNING: " + "; ".join(problems)
                    off.append(label)
            self.log(text)
        if off:
            self.log(f"WARNING: movers not where requested (> {MOVER_TOLERANCE_UM:g} um): {', '.join(off)}. "
                     "Check them on the machine; the next iteration starts from the setpoint read back.")
        return {name: (pos[0], pos[1], pos[2], pos[0], pos[1]) for name, pos in after_pos.items()}

    def _restore_movers(self, state, names):
        q = state.get_quadrupoles()
        index = {str(name): i for i, name in enumerate(q["names"])}
        names = [name for name in names if name in index]
        if not names:
            return
        pick = lambda key: np.array([np.asarray(q[key], dtype=float)[index[n]] for n in names])
        x, y, roll = pick("xdes"), pick("ydes"), pick("rolldes")
        ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(roll)
        now = self._mover_positions(names)
        moved = [n for n, keep, a, b in zip(names, ok, x, y)
                 if keep and (n not in now or abs(now[n][0] - a) > 1.0 or abs(now[n][1] - b) > 1.0)]
        ok = np.array([n in moved for n in names])
        names = moved
        if names:
            self.log(f"Setting movers back: {', '.join(f'{n} x={a:+.1f} y={b:+.1f} um' for n, a, b in zip(names, x[ok], y[ok]))}")
            self.interface.apply_qmag_xyroll(names, x[ok], y[ok], roll[ok], wait=True)

    def _restore_initial_settings(self):
        # Correctors and movers; no energy/intensity reset, since DFS and WFS are not used here.
        self.log("Restoring initial settings (correctors and quadrupole movers)...")
        self._cancel = True
        self._running = False
        if self.interface.restore_correctors_state(self.restore_state) is False:
            self.log("Warning: not every corrector was confirmed back at its saved current.")
            QMessageBox.warning(self, "Restore initial settings",
                                "Some correctors were not confirmed back at their saved current within the "
                                "readback tolerance. Check them on the machine before the next correction.")
        self._restore_movers(self.restore_state, self.mover_names)
        self.reset_ref_orb = True
        self._hist_abs_rms_x.clear(), self._hist_abs_rms_y.clear(), self._hist_abs_rms_xy.clear()
        self._clear_graphs()
        self.log("Machine initial settings restored (correctors and movers).")

    def _restore_history_iteration(self):
        if self._running or not self._history_files:
            return
        index = self.history_iteration_slider.value()
        state = State(filename=self._history_files[index])
        question = (f"Set the correctors and quadrupole movers to iteration {index} "
                    f"({state.get_timestamp():%H:%M:%S}) of {os.path.basename(self._history_folder)}?")
        if QMessageBox.question(self, "Iteration history", question) != QMessageBox.StandardButton.Yes:
            return
        if self.interface.restore_correctors_state(state) is False:
            QMessageBox.warning(self, "Iteration history", "Not every corrector was confirmed at its saved value. Check them on the machine.")
        self._restore_movers(state, self.mover_names)
        self.log(f"Machine set to iteration {index} of {self._history_folder}")

    # --- correction ----------------------------------------------------------------------
    def _corrector_writing(self, unit):
        if unit != "A":
            return {}
        return {"rounded_to_A": CORRECTOR_STEP_A, "readback_tolerance_A": CORRECTOR_TOLERANCE_A,
                "readback_wait_s": CORRECTOR_SETTLE_S, "mover_tolerance_um": MOVER_TOLERANCE_UM}

    def _start_correction(self, preview=False):
        status, reason = "error", ""
        self._sextupoles_to_restore = None
        try:
            self._run_end_reason = ""
            self._begin_run_record()
            self._switch_off_sextupoles_checked()
            self._start_combined_correction()
            status = "stopped" if self._cancel else "finished"
            reason = self._run_end_reason or ("STOP pressed" if self._cancel else "")
        except Exception as exc:
            reason = str(exc)
            QMessageBox.critical(self, "Correction error", str(exc))
            self.log(f"Correction error: {exc}")
            print_exception(exc)
        finally:
            self._set_back_sextupoles()
            self._end_run_record(status, reason)
            self._running = False
            self.beam_change_group.setEnabled(True)
            self.setWindowTitle(f"BBA Correctors + QM - {self.interface.get_name()}")

    # --- FF sextupoles (2026-12-11) ----------------------------------------------------------
    def _sextupoles_off_wanted(self):
        box = getattr(self, "sextupoles_off_checkbox", None)
        return True if box is None else bool(box.isChecked())

    def _wait_events(self, seconds):
        QApplication.processEvents()
        time.sleep(seconds)

    def _switch_off_sextupoles_checked(self):
        """START: read and record the sextupoles; with the option on, set them to 0 and wait (BBA stops if they do
        not get there; the finally of _start_correction sets them back)."""
        names = sx.names_of(self.interface)
        if not names:
            self.log("Sextupoles: this interface has none")
            return
        now = sx.read(self.interface, names)
        setpoints = {n: v[0] for n, v in now.items()}
        self.log(f"Sextupoles at START: {sx.text(setpoints)}")
        missing = sx.unread(setpoints) + [n for n in names if n not in setpoints]
        if missing and self._sextupoles_off_wanted():  # 2026-12-11: they could not be set back: switch nothing
            raise RuntimeError(f"BBA stopped before moving anything: the sextupoles {', '.join(missing)} gave no "
                               f"value at START, so they could not be set back; nothing switched off")
        self._sextupole_record = {"switched_off": self._sextupoles_off_wanted(), "at_start": setpoints}
        if not self._sextupoles_off_wanted():
            self.log("Sextupoles: left as they are ('FF sextupoles off during BBA' is unticked)")
            self._update_run_record(sextupoles=dict(self._sextupole_record))
            return
        if sx.all_zero(setpoints.values()):
            self.log("WARNING: every sextupole is already 0 at START: nothing to set back when BBA ends")
        self._sextupoles_to_restore = dict(setpoints)
        self._sextupole_record.update(before=dict(setpoints), restored_at=None)
        self._update_run_record(sextupoles=dict(self._sextupole_record))
        ok, _now, waited, off = sx.set_and_wait(self.interface, {n: 0.0 for n in names}, sleep=self._wait_events)
        if not ok:
            raise RuntimeError(f"BBA stopped before moving anything: the sextupoles did not read 0 within "
                               f"{sx.WAIT_S:g} s ({sx.off_text({n: 0.0 for n in names}, off)}). They are set back.")
        self.log(f"Sextupoles switched off (all within {sx.TOLERANCE:g} of 0 after {waited:.1f} s)")

    def _set_back_sextupoles(self):
        """BBA ended: the sextupoles back to the values read at START, waited for; a message when not reached."""
        targets = getattr(self, "_sextupoles_to_restore", None)
        self._sextupoles_to_restore = None
        if not targets:
            return
        try:
            ok, _now, waited, off = sx.set_and_wait(self.interface, targets, sleep=self._wait_events)
            problem = "" if ok else sx.off_text(targets, off)
        except Exception as exc:
            ok, waited, problem = False, 0.0, str(exc)
        record = getattr(self, "_sextupole_record", None) or {}
        if ok:
            self.log(f"Sextupoles set back (all within {sx.TOLERANCE:g} after {waited:.1f} s): {sx.text(targets)}")
            record["restored_at"] = datetime.now().isoformat(timespec="seconds")
            self._update_run_record(sextupoles=dict(record))
            return
        self.log(f"WARNING: the sextupoles were not confirmed back at their values: {problem}")
        record["not_set_back"] = problem
        self._update_run_record(sextupoles=dict(record))
        QMessageBox.warning(self, "Sextupoles",
                            f"The FF sextupoles were not confirmed back at the values they had at START "
                            f"({sx.WAIT_S:g} s):\n{problem}\n\nSet them by hand to:\n{sx.text(targets)}\n\n"
                            "(The values are also in combined_bba_settings.json of the session folder, under 'used' / 'sextupoles'.)")

    def _target_reached(self, it, dx, dy):
        """True when the stop threshold is on and the orbit metric (x and y together) is at or below it."""
        threshold = self.stop_threshold_spinbox.value()
        if threshold <= 0:
            return False
        if self._metric() == "norm":  # as BBA_GUI: square root of the sum of squares
            values = np.concatenate([np.asarray(dx, float).ravel(), np.asarray(dy, float).ravel()])
            value = float(np.sqrt(np.nansum(values ** 2)))
        else:
            value = self._metric_value(dx, dy)
        if not (np.isfinite(value) and value <= threshold):
            return False
        unit = getattr(self, "bpm_unit", "mm")
        self._run_end_reason = (f"target reached before iteration {it + 1}: {self._metric_label()} {value:.4g} {unit} "
                                f"<= {threshold:g} {unit}")
        self.log(f"Stop threshold reached: {self._run_end_reason}. No further step.")
        return True

    def _plot_orbit_history(self, center):
        self._plot_series(ax=self.traj_ax, canvas=self.traj_canvas, values_x=self._hist_orbit_x, values_y=self._hist_orbit_y,
                          vals=self._hist_orbit, error_x=self._hist_orbit_x_err, error_y=self._hist_orbit_y_err,
                          error_all=self._hist_orbit_err,
                          title="Correctors + QM - " + ("orbit (BPMs to zero)" if center else "distance from initial trajectory"))
        self.traj_ax.set_ylabel(f"{self._metric_label()} [{getattr(self, 'bpm_unit', 'mm')}]", fontsize=10)
        self.traj_canvas.draw_idle()

    def _start_combined_correction(self, silent=False):
        self._cancel = False
        objective = self._objective()
        actuators, bpms_selected = self._selected_actuators()
        model = self._build_model(actuators, bpms_selected, use_jitter=True)
        self._log_model(model)
        if not any(kind == "mover" for kind, *_ in model["columns"]) and any(self._is_mover(name) for name in actuators):
            self.log("WARNING: movers are selected but none is in the matrix; only correctors will move (see the reasons above).")
        self._save_model(model)
        self._update_run_record(columns=model["labels"], units=model["units"], bpms=list(model["bpms"]),
                                bpms_left_out=model["dead_bpms"], not_used=model["notes"],
                                singular_values_kept=f"{model['kept']}/{len(model['singular'])}" if "kept" in model else None)

        bpms, columns, labels = model["bpms"], model["columns"], model["labels"]
        center = self._centering(model, objective)
        samples_dir = os.path.join(self._session_dir, "BBA_states")
        os.makedirs(samples_dir, exist_ok=True)
        for series in (self._hist_orbit_x, self._hist_orbit_y, self._hist_orbit,
                       self._hist_orbit_x_err, self._hist_orbit_y_err, self._hist_orbit_err):
            series.clear()

        B0x = B0y = None
        previous = None  # (columns, settings, mover state) before the last step, to undo it
        iters = objective["iters"]
        for it in range(iters):
            if self._cancel:
                break
            QApplication.processEvents()
            state0 = self._measure_state(os.path.join(samples_dir, f"ITER_{it:04d}_nominal.pkl"))
            if hasattr(self.interface, "chosen_ict"):
                charge = np.asarray(state0.get_icts(self.interface.chosen_ict)["charge"], dtype=float).ravel()
                if charge.size and np.isfinite(charge[0]):
                    if self.initial_charge_value is None:
                        if charge[0] == 0:
                            raise RuntimeError("Cannot establish a transmission reference from zero charge.")
                        self.initial_charge_value = charge[0]
                    self._hist_transmission.append(100.0 * charge[0] / float(self.initial_charge_value))
                    if self._hist_transmission[-1] <= objective["transmission"]:
                        if previous is not None:
                            self._apply_settings(*previous)
                            self.log("Transmission below threshold: correctors and movers set back to the previous iteration.")
                        self._run_end_reason = (f"transmission {self._hist_transmission[-1]:.1f} % <= threshold "
                                                f"{objective['transmission']:.1f} %")
                        QMessageBox.warning(self, "Transmission below level!", "Transmission has reached the threshold. Correction stopped.")
                        break

            orbit = state0.get_orbit(bpms)
            O0x = np.asarray(orbit["x"], dtype=float).reshape(-1)
            O0y = np.asarray(orbit["y"], dtype=float).reshape(-1)
            if B0x is None:
                B0x, B0y = O0x.copy(), O0y.copy()
            readings = state0.get_bpms(bpms)
            reference = (np.zeros_like(O0x), np.zeros_like(O0y)) if center else (B0x, B0y)
            self._append_history("orbit", self._calc_error(np.asarray(readings["x"], dtype=float), np.asarray(readings["y"], dtype=float),
                                                           ref_x=reference[0], ref_y=reference[1]))
            self._plot_orbit_history(center)
            if self._target_reached(it, O0x - reference[0], O0y - reference[1]):
                break

            current, _corr_now, mover_now = self._actuator_settings(columns)
            targets, B = self._compute_targets(model, objective, O0x, O0y, B0x, B0y, current)
            previous = (columns, current, mover_now)
            self.log(f"Iteration {it + 1}/{iters}: ||B||={np.linalg.norm(B):.6g}; orbit - objective: "
                     + self._orbit_summary(bpms, O0x - reference[0], O0y - reference[1]))
            self._apply_settings(columns, targets, mover_now)
            readback = self._log_step(model, current, targets)
            with open(os.path.join(self._session_dir, "kicks.txt"), "a") as file:
                now = datetime.now().isoformat(timespec="seconds")
                for (kind, name, plane), label, unit, before, after in zip(columns, labels, model["units"], current, targets):
                    back = readback.get(name, (np.nan,) * 5)[3 if plane == "x" else 4] if kind == "mover" else after
                    file.write(f"{now}\t{it + 1}\t{label}\t{clean(before, 12):.12g}\t{clean(after - before, 12):.12g}\t{clean(after, 12):.12g}\t{unit}\t{clean(back, 12):.12g}\n")
            self._count_iteration()
            QApplication.processEvents()

        final_state = self.interface.get_state()
        final_state.save(filename=os.path.join(self._session_dir, "machine_status_after_correction.pkl"))
        final = final_state.get_bpms(bpms)
        reference = (np.zeros(len(bpms)), np.zeros(len(bpms))) if center else (B0x, B0y)
        if reference[0] is not None:
            self._append_history("orbit", self._calc_error(np.asarray(final["x"], dtype=float), np.asarray(final["y"], dtype=float),
                                                           ref_x=reference[0], ref_y=reference[1]))
            self._plot_orbit_history(center)
            self.log("After the correction, orbit - objective: " + self._orbit_summary(
                bpms, np.asarray(final_state.get_orbit(bpms)["x"], dtype=float) - reference[0],
                np.asarray(final_state.get_orbit(bpms)["y"], dtype=float) - reference[1]))
        self._update_run_record(orbit_metric=self._metric_label())
        message = ("Correction stopped" if self._cancel else "Correction finished") + (
            " in the simulated interface." if getattr(self.interface, "is_simulation", False) else ".")
        self.log(message)
        if not silent:
            QMessageBox.information(self, "Correction", message)


def main():
    app = QApplication(sys.argv)
    from machine_interfaces.Backend import SelectInterface

    interface = SelectInterface.choose_acc_and_interface()
    if interface is None:
        return 1

    time_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    dir_name = os.path.expanduser(
        f"~/CERN-Flight_Simulator-Data/BBA_KickerQM_{interface.get_name()}_{time_str}_session_settings")
    window = MainWindow(interface, dir_name, start_state=interface.get_state())
    if hasattr(interface, "log_messages"):
        interface.log_messages(window.log)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
