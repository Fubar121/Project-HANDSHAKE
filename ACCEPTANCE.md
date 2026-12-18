# Command Centre 0.5.1-alpha acceptance checklist

Test on a locally controlled, authorized Windows system with the existing 0.4.4-alpha engine. Use a harmless environment, no active remote operation, and a cleared Calculator if demonstrating actions.

- [ ] Start with `-Inspect`; verify supported engine, VISION interlock resolved, audit log present.
- [ ] Launch and maximize. Verify three status cards spread across the window; minimize and restore.
- [ ] Test dark title bar if supported, dark audit header and readable event rows.
- [ ] Check audit filters: All events, Operator controls, Engine events, Warnings / stops.
- [ ] Arm once locally. Verify the engine reports armed true and disabled false.
- [ ] Disarm. Verify the engine reports armed false.
- [ ] Disable HANDS. Verify disabled true and arming unavailable.
- [ ] Reset HANDS. Verify disabled false, armed false.
- [ ] Disable and reset VISION; verify matching live status in each state.
- [ ] With no action running, assert emergency stop; verify HANDS disabled, armed false and VISION disabled through real engine status tools.
- [ ] Confirm local permission remains mandatory and stop reset does not automatically arm.
- [ ] Confirm existing engine source and tunnel settings are unchanged.
- [ ] Leave HANDS disarmed at the end of the session.

An in-flight cancellation test is a separate safety-validation exercise requiring a controlled test fixture; do not claim this checklist proves immediate cancellation.

0.5.1-alpha was statically reviewed in a Linux build environment. Windows PowerShell execution and rendering have not yet been tested.
