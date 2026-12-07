.. _energy_systems:

=============
Energy System
=============

In pandaprosumer, energy systems allow to combine prosumers, pandapower electrical networks, and pandapipes
fluid network in one multi-energy system

Create Function
===============

An empty energy system is created with this function:

.. autofunction:: pandaprosumer.energy_system.create_energy_system.create_empty_energy_system

An existing pandapipes fluid net or pandapower net can be added with this function:

.. autofunction:: pandaprosumer.energy_system.create_energy_system.add_net_to_energy_system

The nets are stored with a unique key in a dictionary in energy_system['nets'].

An existing pandaprosumer prosumer can be added with this function:

.. autofunction:: pandaprosumer.energy_system.create_energy_system.add_pandaprosumer_to_energy_system

The prosumers are stored with a unique key in a dictionary in energy_system['prosumer'].

Run Function
============

An energy system is run over its period with this function. With one period and pandapipes nets set up for
a transient run (``pandapipes.set_user_pf_options(net, transient=True, dt=...)``), ``run_timeseries(energy_system)``
is enough:

.. autofunction:: pandaprosumer.energy_system.timeseries.run_time_series_energy_system.run_timeseries

Save and Load
=============

An energy system (its nets, its prosumers, their controllers, mappings and time series data) or a single
prosumer is saved to a JSON file and loaded back with these functions, like a pandapower or a pandapipes net:

.. autofunction:: pandaprosumer.io.file_io.to_json

.. autofunction:: pandaprosumer.io.file_io.from_json

A lambda cannot be written to a file. For the ``conversion_function`` of a mapping that must be saved, use a
module-level function or this class:

.. autoclass:: pandaprosumer.mapping.conversion.ScaleConversion
