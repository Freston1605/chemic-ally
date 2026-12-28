# ChemicAlly

ChemicAlly provides chemistry calculators and a server-rendered HPLC chromatography simulator.

## Language

**Run**:
A single chromatographic simulation of one level, with its parameters and results.
_Avoid_: Attempt, score, submission

**Run recording**:
The act of accepting a server-signed Run and persisting it while updating the session's level progress.
_Avoid_: Score saving, score persistence

**Result token**:
A server-signed summary of a Run that is required to record it.
_Avoid_: Score token, signature token

**Score**:
The non-negative numeric outcome of Scoring a Run, computed from the Run's metrics and the level's limits.
_Avoid_: Points, final score, breakdown

**Scoring**:
The single policy module that evaluates a Run's metrics against a level's limits to produce its Score, success flag, overpressure flag, and display message.
_Avoid_: calculate_score, score breakdown

**Simulation parameter contract**:
The single set of bounds, defaults, allowed column chemistries, standard column sizes, and cross-field rules for mobile phase, column, and operation inputs.
_Avoid_: parameter schema, validation layer

**Standard column size**:
A common commercial value for a numeric column property, used as a snap target in the simulator controls.
_Avoid_: fixed column enum, allowed column list

**Run simulation**:
The act of turning validated simulation inputs for a **Level** into a **Run** response and its **Result token**.
_Avoid_: simulate flow, simulation endpoint

**Pressure estimate**:
A contract-validated prediction of column backpressure for a **Run**, returned as either a pressure value or contract issues.
_Avoid_: pressure preview, backpressure calculation

**Equilibrium input**:
The validated reactions and concentrations accepted by an equilibrium calculation.
_Avoid_: equations JSON, equilibrium form data
