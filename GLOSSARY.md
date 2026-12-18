# ChemicAlly

ChemicAlly provides chemistry calculators and an HPLC chromatography simulator.

## HPLC simulator

**Column configuration**:
The column properties that affect a simulated separation: chemistry, length, internal diameter, and particle size.

**Simulation parameter contract**:
The single set of bounds, defaults, allowed column chemistries, standard column sizes, and cross-field rules for mobile phase, column, and operation inputs.
_Avoid_: parameter schema, validation layer

**Standard column size**:
A common commercial value for a numeric column property, used as a snap target in the simulator controls.
_Avoid_: fixed column enum, allowed column list

**Run**:
One simulation of a level's analytes with a chosen mobile phase, column configuration, and operation settings.
