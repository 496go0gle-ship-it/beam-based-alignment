# Changes on branch `atf2-ext-orbit-analysis` (beam-based-alignment)

Base: `flight-simulator-framework/beam-based-alignment` `master` at `04cbf5c`.
Japanese version: [CHANGES_atf2-ext-orbit-analysis.ja.md](CHANGES_atf2-ext-orbit-analysis.ja.md)

| Commit | Summary |
|---|---|
| `b643faf` | Use palette colours in the BBA window (carried over from the working copy) |
| `5487617` | Add a BBA that corrects the orbit with correctors and quadrupole movers together |
| `9b66f50` | Combined BBA: mover fixes, response-matrix check window, selection files, logs in A / um |
| `d9b7acb` | Issues found on machine data: leave out BPMs without response, handle reversed encoders |
| `6a4b21f` | Max \|BPM\| orbit metric; select the SysID BPMs when none is selected |
| `4e2350c` | BBA stopped on the corrector readback check on the machine: round to 1 mA, wait a little before judging |
| `d5259a7` | Record settings and log; restore a session's settings |
| `927be5f` | When the code commit cannot be read, record git's reason |
| `5551edc` | Stop the correction when the orbit metric is at or below a threshold |
| `ba4d519` | Model response (design response matrix) in the corrector BBA |
| (this commit) | Combined BBA: up to 1000 solver iterations, and ask before applying a step that did not converge |
| (2026-12-10) | The response of the BPM mounted on a mover is kept in R |

New file: `BBA_corrector_and_mover_GUI.py`. `BBA_GUI.py` and `BBA_QM_GUI.py` are unchanged.

## Why
`SysID_corrector_and_mover_GUI.py` (system-identification, same branch) measures corrector and mover responses into one folder. The research correction uses both kinds of actuator at once (an under-determined system: more actuators than BPMs, minimum-norm solution), but BBA could use either correctors (`BBA_GUI.py`) or movers (`BBA_QM_GUI.py`), never both.

## What it does
- **Actuators:** one list with every corrector and the 22 final-focus quadrupole movers (`QM16FF` ... `QD0FF`, the same list as the combined SysID).
- **Response matrix:** from the trajectory data folder, the corrector matrix (as `BBA_GUI.py`) and the mover matrix (as `BBA_QM_GUI.py`) are computed, restricted to the BPMs they share and placed side by side: columns H correctors, V correctors, movers in x, movers in y; rows x then y at each BPM.
- **Units:** each column is divided by the actuator's maximum (Corrector max strength H/V, Mover max range X/Y in um) before solving, and the solution is scaled back. Without this, a corrector column (T*mm or A) and a mover column (um) differ by orders of magnitude and the SVD cut-off is meaningless. A maximum of 0 means "no limit": that column is not scaled and a warning is logged.
- **Objectives** (as the QM BBA): trajectory hold weight, BPMs to zero, one specific BPM to zero. DFS and WFS are not used.
- **Solver:** `_solve_correction()` of `BBA_GUI.py` (rcond cut-off or beta Tikhonov regularisation, bounds from the maxima, actuator weights).
- **Applying:** correctors with `set_correctors()`, movers with `apply_qmag_xyroll()`. If the transmission falls below the threshold, both are set back to the previous iteration.
- **Saved per session:** `BBA_states/ITER_*_nominal.pkl`, `kicks.txt` (every actuator, before / step / after), `machine_status_after_correction.pkl`, `combined_bba_settings.json`.

## Verification (RF-Track simulation, `ATF2_Ext_RFT`)
- Combined SysID of 6 correctors (`ZH9X`, `ZV10X`, `ZH10X`, `ZV11X`, `ZH1FF`, `ZV1FF`) and 5 movers (`QM15FF`, `QM13FF`, `QF9AFF`, `QD4BFF`, `QD0FF`), then the orbit distorted with `ZH7X` / `ZV8X` and a `QD8FF` offset, and 4 iterations with "BPMs to zero":

  | Actuators | BPM reading RMS, before → after |
  |---|---|
  | correctors only | 22.3 → 15.0 |
  | correctors + movers | 22.3 → 14.2 |

  Movers stayed within +/-1000 um. The simulated BPMs read in um; the nominal simulated orbit is not zero, so the residual does not reach zero.
- The window opens with 51 actuators, the Mover max range row and the Corrector max strength box.
- Not checked on the real machine or by pressing START.

## Needs the response-matrix fix of the same branch
The mover matrix was all zeros with ATF2 data until the triangular cut was fixed in response-matrix (`_compute_qm_response_matrix`): the mover was looked up as `QM15FF`, which the recorded sequence does not contain. See the response-matrix change log.

## Combined BBA fixes and check window (`9b66f50`)
How to use it (Japanese): [USAGE_corrector_and_mover_BBA.ja.md](USAGE_corrector_and_mover_BBA.ja.md)

- **No mover data stopped the whole correction:** selecting any mover (or nothing, i.e. everything) on a folder without mover data stopped with `need at least one array to concatenate`, so only corrector-only selections ran. Actuators without data are now left out and the reason is logged.
- **Restore did not move the movers back:** "Restore initial settings" and the history Restore only restored correctors. Movers that moved since the start are restored too; no energy/intensity reset, since DFS/WFS are not used.
- **Data shown in the list:** after choosing the trajectory folder each item shows `data` / `mover · data x,y` / `x only` / `no data`, and a summary of the folder is shown.
- **Response-matrix check window:** "Check response matrix" (formerly Compute response matrix) shows the actuators used and not used (with the reason), the matrix (orbit change at each actuator's maximum), column strengths, singular values with rcond, and the first step predicted from the current orbit (reads BPMs, moves nothing). Saves CSV / NPZ.
- **Selection files:** one file with correctors and movers (same rules as the combined SysID): newline/space/comma separated, `#` comments; a mover may be written `QM15FF`, `qm15ff`, `QM15FF:x` or `MQM15FF`. Names not selected are reported with the reason.
- **Logs:** every iteration prints one line per actuator, correctors in their strength unit (A on the machine), movers in um, with the mover position read back (`WARNING` beyond 15 um). `kicks.txt` gains unit and read-back columns; the matrix used is saved as `combined_response_matrix.csv` / `.npz`.
- New files: `beam_based_alignment/BBA_helpers/combined_actuators.py`, `beam_based_alignment/BBA_helpers/CombinedResponseDialog.py`, `USAGE_corrector_and_mover_BBA.ja.md`.

Checked (RF-Track, `ATF2_Ext_RFT`): 6 correctors + 5 movers measured with the combined SysID, selection file loaded, 4 iterations: 76 x 16 matrix, movers moved every iteration in um with matching read-backs, orbit metric 269 -> 112, Restore brought the movers back to 0 um. With corrector-only data and movers selected the correction runs with the correctors and reports why. Run from the START button as well. Not checked on the machine.

## Issues found on machine data (`d9b7acb`)
Found with the 2026-11-19 16:54 machine SysID (20 correctors, 21 movers); details in the last section of [USAGE_corrector_and_mover_BBA.ja.md](USAGE_corrector_and_mover_BBA.ja.md).
- **BPMs without response are left out:** a BPM no actuator moves (`MFB2FF`, `MIPA`, `MIPB` read a constant 9.9999 mm, 12 FF BPMs are NaN, ...) is removed from the correction and the RMS metric and listed as `BPMs left out`. They made up most of the BPM->0 residual, so the correction looked ineffective (RMS 2.8 mm; 0.44 / 0.61 mm without them).
- **Reversed encoders:** the x encoders of `QF1FF` and `QD0FF` count opposite to the setpoint. The sign is taken from the SysID data, shown when the folder is loaded and in the check window, and used when checking the move after each step (it would otherwise warn every time). The matrix itself is now per setpoint (response-matrix).
- Mover log lines now read "setpoint <read back>, encoder moved <change>"; the last `kicks.txt` column is the setpoint read back.

## Orbit metric and BPM selection (`6a4b21f`)
- **Orbit metric (plot and log):** `Max |BPM|` (default), `RMS` or `Norm` (as BBA_GUI.py), used for the plot, the log and the predicted step; the solver is unchanged. Each iteration logs the largest deviation with its BPM, and the RMS.
- **BPM selection:** when the trajectory folder is chosen and no BPM is selected, the BPMs of the SysID (`bpms.txt`) are selected (with none selected, every BPM would be used).
- **Help texts:** the "?" help of the three objective weights and of Corrector max strength still described DFS / WFS (BBA_GUI.py); they now describe what they do here. "Reset reference orbit", which has no effect here (the reference is the orbit at each START), is hidden.
- **Remove coupling:** now applied in the combined BBA too (an x column acts only on x, a y column only on y); it was ignored before.
- The usage guide now explains the BBA flow, the interface calls, why each column is divided by its maximum, and the encoders.

## BBA stopping on the corrector readback check (`4e2350c`)
- **What happened:** on the machine, START stopped while setting the correctors, after `<corrector>:currentRead did not reach target … within 1.00s`. `InterfaceATF2_Ext.set_correctors` wants the readback within 0.1 mA of the written value in 1 s, writes again up to 3 times, then returns `False`, and BBA stops on that.
- **Likely cause:** the supplies seem to read back in 1 mA steps (in the machine SysID data, `ZV9X` was written -0.00804 A and read -0.00800 A). SysID setpoints are almost always whole mA, so they pass; BBA solutions such as 0.123457 A cannot come within 0.1 mA.
- **Change:**
  - Correctors in A are written in whole mA (rounded without passing the limit). The predicted step, the log and `kicks.txt` show the rounded value. The simulation (gauss*m) is not rounded.
  - If the interface still returns `False`, BBA waits up to 10 s and goes on when every readback is within 1 mA of its target (one log line). Otherwise it stops and shows target, setpoint and readback of each corrector that is off.
  - The interface (machine-interfaces) is unchanged.
- **Checked:** with the response matrix from the machine SysID data (62 columns) and a fake interface whose supplies read back in 1 mA steps against a 0.1 mA tolerance:
  - unrounded values are refused (`False`)
  - rounded values pass at once
  - a slow supply passes after 0.9 s
  - a stuck supply stops BBA with its name and values
  - gauss*m values are not rounded
  - Two iterations with 6 correctors and 5 movers and Restore also pass in the RF-Track simulation. Not yet checked on the machine.

## Settings and log record, restoring settings (`d5259a7`)
- **Why:** to know afterwards which settings a correction used, and to run again with the same ones. The settings file was written only at the end of a correction, so nothing was left when it stopped on an error. Some options and the log text were not saved, and "Restore desired session's settings" could not read a combined session.
- **Change** (new file `beam_based_alignment/BBA_helpers/combined_session.py`):
  - `combined_bba_settings.json` is written when START is pressed, then completed after each iteration and at the end.
    - `run`: start and end time, iterations done, and how the run ended (finished / stopped / error, with the reason). If it still says `running`, the program did not reach the end.
    - `settings`: every option of the window. These are now recorded too:
      - transmission threshold
      - Remove coupling, jitter subtraction and triangular check boxes
      - BPM samples
      - selected actuators and BPMs
      - how correctors are written
      - the commit of the code
    - `used`: the columns and BPMs actually used, and more.
  - Every log line is appended to `bba_log.txt`.
  - "Restore desired session's settings" on a combined session puts every setting back in the window. Files in the previous format are read too.
  - A failure to write the record never stops the correction (a warning is logged).
- **Checked (RF-Track, `ATF2_Ext_RFT`):**
  - Two iterations with unusual settings gave a record marked `finished` with 2 iterations, every setting and the commits, and a 39-line log.
  - A corrector write error was recorded as `error` with its reason.
  - Restoring into a new window gave identical settings (no difference when recorded again).
  - The previous-format file reselected its 11 actuators.

## Reason when the code commit cannot be read (`927be5f`)
- On the machine, the record said "not a git checkout" for every repository, most likely because git refused (e.g. the checkout belongs to another user). The record now holds git's own reason, as "unknown: git says '...' (folder)". No git configuration is changed.

## Stop at a threshold (`5551edc`)
- **Why:** the correction stopped only on the iteration count, STOP or the transmission threshold. The simulation studies stopped at "Max |BPM| below 0.1 mm", but BBA kept going after the orbit was small enough and could then move things for nothing (and run away).
- **Change:**
  - "Stop when orbit metric <= [mm]" in the Correction tab (0 = off, the default).
  - It is checked each time the orbit is measured, before a step. When the chosen metric (Max |BPM|, RMS or Norm; x and y together; against the objective) is at or below the threshold, nothing more is moved.
  - The log says "Stop threshold reached: …", and `run.reason` in `combined_bba_settings.json` says "target reached before iteration N: Max |BPM| … <= …" (status finished).
  - The threshold is recorded as `settings.stop_threshold` and restored.
- **Checked (RF-Track, `ATF2_Ext_RFT`, 6 iterations):**
  - Off: all 6 iterations ran.
  - At 60: the run stopped before iteration 3 at Max |BPM| 52.9 ≤ 60, and the record shows 2 iterations with the reason.
  - Restoring brought the threshold back.

---

## Design response matrix (Model response, `BBA_GUI.py`, `BBA_helpers/ModelResponse.py`, `ba4d519`)
- **What it does:** the corrector BBA (`BBA_GUI.py`) has a **Model response** button in the Trajectory data row. Instead of measuring the response, it kicks the selected correctors +/- in the RF-Track copy that Preview in simulation uses (the simulation loaded with the connected machine's magnet settings).
- **Saved and loaded:** the result is written in the SysID format (`DATA_<corrector>_p0000.pkl` / `_m0000.pkl`) to `~/CERN-Flight_Simulator-Data/<interface>_<time>_ModelResponse/orbit` and loaded as Trajectory data. When the dispersion weight is above 0, an `energy/` folder with the simulation's energy change is also written and loaded as DFS data (if it cannot be computed, a warning is shown and only the orbit data is used). `README_MODEL.txt` states that the data was computed, with the kick and dP/P. The matrix, the solver and the application of the correction are the same as for measured data.
- **Units:** when connected to the machine, the copy converts the correctors with the magnet calibration (mag_ki), so the matrix is per A like the machine. The kick is the interface's `sysid_corrector_kick` (0.01 for ATF2).
- **Sextupoles:** SysID measures and BBA corrects with the sextupoles off, so the model is computed with them off as well.
- **Nothing is sent to the machine.** Correctors only: the button is hidden in the QM BBA and the correctors + movers BBA.
- **Checked (RF-Track, `ATF2_Ext_RFT`, sextupoles off):**
  - 6 correctors (`ZH9X`, `ZV10X`, `ZH10X`, `ZV11X`, `ZH1FF`, `ZV1FF`): 6 orbit and 6 energy pairs written and both loaded (76x3 matrices with DFS).
  - `ZH7X` and `ZV8X` moved by +0.5 gauss*m, 4 iterations with the model matrix: RMS difference to the reference orbit x 0.417 -> 0.006 mm, y 0.818 -> 0.0007 mm. At +2.0: x 1.668 -> 0.025 mm, y 3.270 -> 0.003 mm.
  - From a saved ATF2 Ext (machine) status the copy works in A: largest `ZH1X` response -158.5 mm/A (MSF1FF). The ratio to plain RF-Track (-12.38 mm/(gauss*m)) is 12.80, close to the ZH calibration of 12.88 gauss*m/A.
  - All three BBA windows open; the button shows only in the corrector BBA.
- **Caution:** the 2026-11-19 measured response of `ZH1X` and `ZV1X` does not match the model (correlation 0.00 and 0.53). Compare with a measured response in the Response Matrix GUI before using it on the machine. Not run on the machine or from the START button.

---

## When the solver does not converge (`BBA_corrector_and_mover_GUI.py`, this commit)
- **Why:** the 2026-11-20 machine BBA stopped at the 8th step with "The maximum number of iterations is exceeded.". `scipy.optimize.lsq_linear` (method 'trf'), which solves for the step, stops after 100 iterations by default, and it needs more when many actuators sit at their limits. Rebuilt offline from that day's matrix, orbits and settings, the 8th step stops at 100 and converges in 147 (steps 1-6 match the recorded settings).
- **Change:**
  - The combined BBA's `_solve_correction()` now solves with `LSQ_MAX_ITER = 1000`. `BBA_GUI.py`'s `_solve_correction()` is unchanged (same method; only the iteration limit and what happens at it differ).
  - If the limit is still reached, during a correction a dialog asks whether to apply lsq_linear's last point (it is inside the limits). It shows max |orbit - objective| before and after, predicted with the response matrix, and how many actuators are at a limit. No (the default) stops without moving anything and records the reason in `run.reason`.
  - Preview (prediction only) uses the last point without asking, and says so in the log.
- **Check (2026-11-20 machine data, offline):**
  - 8th step: with 1000 it converges without a question.
  - With the limit set back to 100 the dialog appears (predicted 2.50 -> 1.48 mm, 14 at a limit); Yes uses the last point, No stops with "Stopped: the solver did not converge in 100 iterations; nothing was moved."; Preview does not ask.
  - The 100th point and the converged point predict almost the same orbit, but their settings differ by up to 39% of a limit: combinations that do not move any BPM in R (there are more actuators than BPM readings) are not fixed by the solve.
  - Not run on the machine or from the START button.

## R from jitter-subtracted readings; model response folder (2026-12-09, this commit)
- **Why:**
  - Experimenter's check list: "let BBA choose whether to use the jitter-subtracted readings, and record which".
  - Until now R was built from the raw readings ("bpms") even from a `_jitter_subtracted` folder. "Subtract jitter" acts on the orbit read during the correction, not on R.
  - Experimenter's proposal (12/2): try correcting with the design (model) R. The existing "Model response" button covers correctors only and is hidden in the combined BBA.
- **Changes:**
  - Combined BBA: new option "R from jitter-subtracted readings" (off by default, right of Force triangular). When ticked, R is built from `bpms_jitter_subtracted` of every pkl of the trajectory folder (made by `system-identification/jitter_subtract_sysid.py`). A file without them stops the build with the reason and the command.
  - The record `combined_bba_settings.json` gains `response_readings` (`raw` or `jitter_subtracted`) in settings; it is read back when restoring a run.
  - `BBA_helpers/ModelResponse.py`: quadrupole movers too, moved +/- in x and then y and saved with the SysID names (`DATA_<quad>_<x|y>_<p|m>0000.pkl`), plus `quadrupole_movers.txt` and `actuators.txt`. The corrector-only "Model response" button is unchanged.
  - New `make_model_response.py`: loads a machine snapshot (`machine_status.pkl` of a SysID folder) into the RF-Track model (lattice from the MAD-X twiss `Ext_ATF2/atf2_full_twiss.tfs`), moves the correctors (in A for a machine snapshot) and movers (um) +/-, and writes a folder the combined BBA loads as Trajectory data. Noise-free, sextupoles off, nothing sent to the machine.
  - New `compare_response_folders.py`: compares the R of two folders column by column with the code BBA uses (scale, cos of the shape, error).
- **Checks:**
  - Simulation (162112, model noise): R from the jitter-subtracted readings has a column error against the noise-free R of 6.6% (median) instead of 10.7%. After 10 BBA iterations in the window, starting from the orbit the SysID was taken on, the true orbit rms in y went from 14-15 to 9 um (three runs); in x, and from the misaligned start, the difference is inside the run-to-run spread (10-22 um). The record's `response_readings` followed the option.
  - Simulation: the model folder made from the 162112 snapshot matches the measured R (scale 0.99, cos 1.00).
  - **Machine data of 11/20 (`ATF2_Ext_20261120_110726_KickerQM_Orbit`): the model R has the opposite sign of the measured R in the corrector columns (20 of 21; median scale about -0.65). 11/19: 19 of 20 (ZH7X does not match in shape).** The mover columns agree in sign; measured/model is about 0.7 in x and 1.0 in y. Used as it is on the machine correctors, the model R would push the orbit the wrong way: not for the machine until the corrector sign convention (RF-Track vs the machine's current direction) is settled. The "Model response" button (ba4d519) uses the same conversion and has the same issue. (12/10: the cause was the model's conversion; see "Sign of the model R, and the scatter of the model" below.)
  - Not run on the machine, nor from the window's buttons.

## Sign of the model R, and the scatter of the model (2026-12-10, this commit)

- **Corrector sign:** the opposite sign of the model R in the corrector columns (found 12/9) came from the model (`InterfaceATF2_Ext_RFTrack` in machine-interfaces): RF-Track's corrector strength is a field, so electrons are kicked the other way. machine-interfaces now gives the model's correctors the machine polarity (-1 for ZH and ZV, `CORRECTOR_POLARITY`). No code of this repository changed for it.
- **Scatter of the model:** the model offsets its quadrupoles and BPMs by a random 0.1 mm when it is built (seed 5489), which gives an orbit of tens of mm in the FF and made the y columns depend on that orbit. `BBA_helpers/ModelResponse.align_model()` is new; `make_model_response.py` and the "Model response" button put every element on the design line before building R (the button does not when the model can load the machine's offsets, `machine_offsets`).
- **Verification (measured / model, median per group):**

| columns | 11/20: scale, cos | 11/19: scale, cos |
|---|---|---|
| ZH (x) | 0.57, 0.84 | 0.59, 0.80 |
| ZV (y) | 0.72, 0.99 | 0.68, 0.99 |
| movers x | 0.70, 0.99 | 0.67, 0.98 |
| movers y | 1.02, 0.99 | 0.99, 0.99 |

  - Columns of the opposite sign: 1 of 55 on 11/20 (ZV9X), 1 of 54 on 11/19 (ZH7X), both of another shape.
  - Without aligning, the cos of the y mover columns fell from 0.99 to 0.93; aligned, the mover columns do not change with the polarity.
- **Not for the machine yet:** the signs agree, but the scale differs (correctors 0.57-0.72, movers x 0.7). Solving with the model R gives steps smaller than needed.
- How to: `corrector-mover-bba-notes/bba-sim-howto.md`, appendices C and E.

## Window too tall for a small screen (2026-12-10, this commit)

- **Problem:** on a MacBook screen (1470 x 867 available) the bottom of the BBA window was off the screen: the options of the Correction tab needed 866 px, the window at least 913 px, and the .ui asks for 1512 x 928.
- **Change (`BBA_GUI.py`, so all three BBA windows):**
  - The options on the right of the Correction tab scroll (as in the SysID window).
  - When the window is first shown it is made no larger than its screen.
  - The combined BBA's "R from jitter-subtracted readings" is on its own row under "Force triangular matrix" (next to it the text was cut).
- **Verification:** the minimum window is 1036 x 782 (corrector BBA, QM BBA, combined BBA). The three tabs drawn at 1470 x 837 show START, STOP and the options. The simulated correction (`sim_bba_gui_launcher.py --selftest --misalign`) goes down as before.

## The response of the BPM mounted on a mover is kept in R (2026-12-10, this commit)
- **Change:** in the mover columns of the combined BBA and the QM BBA, the BPM mounted on the mover (`MQM15FF` on `QM15FF`) keeps its measured response instead of 0. The change itself is in response-matrix (`_compute_qm_response_matrix`, same day). That BPM moves with the quadrupole, so its response is about -1 (measured on 11/19-20: x -0.84, y -0.97).
- The commented-out `# + T_xx` in `QM_mode_helpers.py` (adding the ideal -1) is removed, with a note that the measured R already holds it.
- **Checked:** the R of the 11/20 BBA rebuilt with this code differs only at the mounted BPMs of the 24 mover columns. BBA on the RF-Track model (which moves the BPM with the mover since the same day): true orbit rms 66 / 358 -> 8 / 80 um in 3 iterations, 685 / 2470 -> 6 / 14 um in 10 iterations from movers offset by 100 um.

## R from the responses at S/N >= 3 only (2026-12-10, the method of 12/11)
- **Decision (2026-12-10):** on 12/11 the response matrix is built from the pairs accepted by the 1 mm SysID, keeping only the responses at S/N >= 3. If that does not work because the responses below S/N 3 were cut, 0 is put in instead of cutting.
- **Change:** the combined BBA has "R: only responses with S/N >= [3]" and a sigma-table field (on, 3 by default). New `beam_based_alignment/BBA_helpers/response_snr.py`.
  - S/N of each element = |dO| / sigma: dO = (O+ - O-) / 2 of the +/- pair of the column's actuator (`DATA_<actuator>[_x|_y]_p/m<iteration>.pkl`, the mean over iterations), sigma = the noise of the row's BPM and plane; the definition of the SysID window. With R from the jitter-subtracted readings, dO comes from those readings too.
  - Sigma table: when the field is empty, the folder record's `noise_table_file` (if it is on this computer), else the newest `bpm_noise_*.csv` in the folder (for a `_jitter_subtracted` folder also the original one). If none is found it stops with the reason.
  - Elements below S/N 3 (or without a sigma) are set to 0. In the least-squares correction an element that is not used is the same as 0 (the matrix already goes through `np.nan_to_num` before solving), so "cut" and "put 0" give the same correction. A BPM with no element left is left out like the BPMs no actuator moves, logged as "every response below S/N 3".
  - The log lists the elements kept per column; `combined_response_snr.csv` (S/N of every element, `*` on the ones cut) is written to the session folder (and to `BBA_combined_check/` by "Save matrix"). The session record has `response_snr_min` and `response_noise_table`, restored with the earlier session's settings.
- **Checked (RF-Track, system-identification `tests/sim_bba_gui_launcher.py --selftest --misalign --trajectory <1 mm folder>`, 10 iterations from movers offset 100 um rms, true orbit rms x / y 1638 / 5911 um):**
  - Folder with "keep below the target" on (this version, 71 planes, 71 columns): 17 / 53 um with S/N >= 3, 17 / 44 um with every response.
  - Folder with it on in the earlier version (62 planes, 57 columns in the BBA: movers with one plane only are not used, as before): 20 / 60 um with S/N >= 3, 35 / 64 um with every response.
  - Folder with it off (40 planes, ZV2X the only vertical corrector, 26 columns): 309 / 4691 um with S/N >= 3.
  - Noise-free model R (72 columns): 15 / 37 um.
  - Not yet tried on the machine.

## FF sextupoles on or off during BBA (2026-12-11)
- **Instruction (2026-12-11):** make the sextupoles selectable on/off for BBA.
- New option "FF sextupoles off during BBA (set back when BBA ends)" under the S/N row; default ticked (off during BBA, as before). Recorded as `sextupoles_off` in `combined_bba_settings.json` and restored with the session settings.
- **Ticked:** at START the 9 sextupoles are read and written to the run record (`used` -> `sextupoles`), set to 0 and waited for (all within 0.01 A, up to 60 s; otherwise BBA stops before anything moves). When BBA ends (finished, STOP, error) they are set back to the values read and waited for; if not reached the values are shown. Before, the values were kept in memory only and each magnet waited 1 s.
- **Unticked:** the sextupoles are not touched (read and recorded only).
- `beam_based_alignment/BBA_helpers/sextupoles.py` is the same as `system_identification/sextupoles.py` of system-identification.
- **Checked (simulation, the user's SysID folder of 12/10 21:34, S/N 3, Triangular, movers offset 100 um rms, 10 iterations):** true orbit rms x/y 668/3194 um -> ticked: 14.6/20.5 um before the sextupoles are set back, 51.2/20.5 um after (max x 57 -> 165 um); unticked (sextupoles on, R taken with them off): 12.0/20.1 um. The BBA simulations of 12/10 bypassed the window's sextupole switch, so they corrected with the sextupoles on.

## A sextupole without a value stops BBA before anything is switched (2026-12-11)
- With "FF sextupoles off during BBA" ticked, a sextupole that gives no value at START stops BBA before anything is switched or moved (there would be nothing to set back); `sextupoles.set_and_wait` never writes NaN. The interface read fix is change 8 of machine-interfaces.

## Sextupoles at 0 or with their supplies off no longer stop BBA (2026-12-11 evening)
- With "FF sextupoles off during BBA" ticked, only the sextupoles whose setpoint is not 0 are set to 0 and set back at the end; one already at 0, with its supply off, or without a value is left alone, and nothing stops BBA (a readback that does not reach 0 is a warning). Setting back waits for the readbacks of START. The stop on an unread value (added at noon) is removed. Code: `sextupoles.switch_off` / `set_back`, the same as system-identification.
