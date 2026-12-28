# Framework-free calculation and simulation seams

Calculation and simulation behavior lives in framework-free modules
(`calculations/`, `simulation/`, `parameter_contract.py`), while Django forms,
DRF serializers, and views adapt HTTP and form input to those modules and map
their failures back to responses. When a refactor moves a helper or use case to
a new owner, the old owner imports the owning module instead of re-exporting
moved symbols, and seam-guard tests assert that the old owner does not expose
them.

We chose this over keeping parsing, validation, and orchestration inside forms
and views because the web and API paths share the same rules and must be
testable without Django requests. The cost is extra modules and seam-guard
tests, and the occasional need to update tests when a seam moves; that cost is
worth the single source of truth.
