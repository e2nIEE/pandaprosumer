[upcoming release]
------------------------------
- [ADDED] `to_json` / `from_json` / `from_json_string`: save and load an energy system (nets, prosumers, controllers, mappings, time series data) or a single prosumer as JSON
- [ADDED] `ScaleConversion`: a unit conversion for the `conversion_function` of a `GenericMapping` that can be saved (a lambda cannot)
- [CHANGED] Support Python 3.10 to 3.14 (was 3.10 and 3.11 only)
- [CHANGED] Require pandapower >= 3.3.3 and pandapipes >= 0.14.0 (tested up to pandapipes 0.16 and pandapower 3.5); numpy >= 2.2 and < 2.5, scipy >= 1.15, numba >= 0.61.2; CoolProp 8 supported
- [CHANGED] The ``test`` extra requires pytest >= 9.0.3 (security fix); the ``all`` extra is the union of ``docs``, ``plotting`` and ``test``
- [CHANGED] Element creation passes its entries to pandapower's ``_set_entries`` as a dictionary (pandapower 3 API)
- [CHANGED] Prosumer controllers no longer forward extra keyword arguments to the pandapower ``Controller`` (pandapower >= 3.3 rejects them; older versions ignored them)
- [CHANGED] energy system `run_timeseries`: `period_index` is optional with one period, and the run is transient by itself when a pandapipes net is set up for it (no `transient=True, dt=...` to pass)
- [FIXED] Controllers are looked up in the controller table by identity instead of ``==``, which compared all their attributes recursively (slow, and a deprecation warning on Python >= 3.13)
- [FIXED] Chiller with CoolProp 8: thermodynamic properties are evaluated at a single state point and returned as floats
- [REMOVED] Unused dependencies: astral, converter, pyomo, savReaderWriter, seaborn, simbench; openpyxl moved to the ``test`` extra
- [REMOVED] Unused ``HeatDemandEnergySystemController`` and ``PandapipesBalanceControl``


[0.1.3] 2025-11-20
------------------------------
- [ADDED] Solar thermal model
- [ADDED] PV model
- [ADDED] Rankine cycle CHP model
- [ADDED] `Converter` controller: for converting generic to fluid mix mapping as a functionality addition
- [FIXED] `Supervisor` controller
- [ADDED] Option to rerun time step with run_timeseries
- [ADDED] BHP parameters adapted and updated tutorials
- [ADDED] `NetworkCoupling` controller: Can be used to create a coupling between a prosumer and a pandapipes or pandapower network and a tutorial demonstrating building an energy system that couples multiple networks


[0.1.2] - 2025-05-16
-------------------------------
- [ADDED] `Supervisor` controller: allows dynamic attribute control based on input conditions and logical rules.
- [ADDED] `SupervisorData` class: handles input structure for the supervisor controller.
- [ADDED] `Rule` class: defines single-condition logic to modify prosumer attributes.
- [ADDED] `CombiningRules` class: supports logical combination (AND/OR) of multiple `Rule` instances.
- [DOCS] Added detailed documentation and usage examples for the supervisor.

[0.1.2] - 2025-05-07
-------------------------------
- [ADDED] `ConstProfileController` now supports automatic period detection from the DataFrame via a `period` column if no period is explicitly set.
- [CHANGED] Improved period handling logic to reduce user configuration burden and improve flexibility.
- [UPDATED] Tests and tutorials to reflect the new behavior in period detection and ensure compatibility with updated controller logic.
- [FIXED] Runtime Warning due to negative value inside np.log
- [CHANGED] merged duplicate code from dry cooler and heat exchanger


[0.1.2] - 2025-05-02
-------------------------------
- [ADDED] `check_levels` function: ensures that all controllers in a prosumer have the same execution level (with exceptions for ConstProfile and pandapower/pandapipes).
- [ADDED] `check_controllers_orders` function: validates that initiator controllers execute before responder controllers, based on level and order attributes.
- [ADDED] `check_mappings_orders` function: checks that controller mapping orders are continuous and start from zero.
- [ADDED] `check_order` argument to the prosumer constructor: allows enabling or disabling all order validation mechanisms.
- [UPDATED] Tests and tutorials to comply with new order checking mechanisms (minor fixes for compatibility).
- [FIXED] Incorrect reference to "pandapipes" in `CONTRIBUTING.rst` now correctly mentions "pandaprosumer".
- [CHANGED] Unit correction in `dry_cooler.rst` documentation.
- [ADDED] q_exchanged_kw in Heat Exchanger result columns.

[0.1.2] - 2025-04-22
-------------------------------
- [FIXED] ice chp documentation
- [FIXED] period handling in documentation
- [FIXED] compatible python version in pyproject.toml
- [CHANGED] directory of tests folder - so standard installation does not install tests
- [ADDED] Contributing.rst - contribution guidelines

[0.1.1] - 2025-04-21
-------------------------------
- [FIXED] image and text in chiller demand tutorial
- [ADDED] added known issues
- [ADDED] added link to tutorials in README
- [FIXED] missing images and formatting in documentation

[0.1.0] - 2025-04-17
-------------------------------
- first release of pandaprosumer



