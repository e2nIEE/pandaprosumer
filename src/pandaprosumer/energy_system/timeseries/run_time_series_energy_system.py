import pandas as pd
import tqdm

from pandapipes import pandapipesNet
from pandapipes.multinet.timeseries.run_time_series_multinet import _call_output_writer
from pandapipes.timeseries.run_time_series import init_default_outputwriter as init_output_writer_pps
from pandapower import pandapowerNet
from pandapower.control import control_diagnostic
from pandapower.timeseries.run_time_series import init_default_outputwriter as init_output_writer_pp
from pandapower.timeseries.run_time_series import get_recycle_settings, init_output_writer

from pandaprosumer.energy_system.control.run_control_energy_system import prepare_run_ctrl, print_progress, \
    run_time_step, run_control
from pandaprosumer.run_time_series import time_series_initialization, time_series_finalization
from pandaprosumer.energy_system.timeseries.step_pipeflow import StepPipeflow

try:
    import pandaplan.core.pplog as logging
except ImportError:
    import logging

logger = logging.getLogger(__name__)
logger.setLevel(level=logging.WARNING)


def run_loop(energy_system, ts_variables, run_control_fct=run_control, output_writer_fct=_call_output_writer, **kwargs):
    """
    runs the time series loop which calls runpp (or another run function) in each iteration

    Parameters
    ----------
    energy_system - energy system
    ts_variables - settings for time series

    """
    for i, time_step in enumerate(ts_variables["time_steps"]):
        print_progress(i, time_step, ts_variables["time_steps"], ts_variables["verbose"], ts_variables=ts_variables, **kwargs)
        if "transient" in kwargs:
            kwargs["simulation_time_step"] = i
        run_time_step(energy_system, time_step, ts_variables, run_control_fct, output_writer_fct, **kwargs)


def _transient_options(energy_system, resolution_s, transient, kwargs):
    """
    The `transient` / `dt` keyword arguments of the run functions, or {} for a steady-state run.

    `transient=None` reads the nets: the run is transient when a pandapipes net was set up for it
    (``pandapipes.set_user_pf_options(net, transient=True, dt=...)``). `dt` only matters to a run without
    `StepPipeflow`: it defaults to the shortest `dt` of the nets, else to the period's resolution.
    """
    pipe_nets = [net for net in energy_system['nets'].values() if isinstance(net, pandapipesNet)]
    user_options = [net.get('user_pf_options') or {} for net in pipe_nets]
    if transient is None:
        transient = any(options.get('transient') for options in user_options)
    if not transient or not pipe_nets:
        return {}
    own_dts = [options['dt'] for options in user_options if options.get('dt')]
    return {'transient': True, 'dt': kwargs.pop('dt', None) or (min(own_dts) if own_dts else resolution_s)}


def run_timeseries(energy_system, period_index=None, continue_on_divergence=False, verbose=True, step_pipeflow=True,
                   transient=None, **kwargs):
    """
    Run the energy system over its period `period_index`.

    ``run_timeseries(energy_system)`` is enough for an energy system with one period: the run is transient when
    its pandapipes nets were set up for it, each net solved with its own `dt`.

    :param period_index: index of the period in `energy_system.period`. Left out, the energy system must hold
        exactly one period.
    :type period_index: int, default: None
    :param step_pipeflow: solve every pandapipes net with a `StepPipeflow` (one transient state per time step
        whatever the number of solves, unchanged inputs skip the solve; a net whose own `dt` is shorter than the
        period's resolution is solved in that many sub-steps per time step). A net that was already solved when the
        run starts also skips the initial pipeflow of each step: the controllers read the state at the end of the
        previous step and the levels solve the step. False restores pandapipes' plain `pipeflow` and the initial run.
    :type step_pipeflow: bool, default: True
    :param transient: True for a transient run of the pandapipes nets (the time step is the period's resolution;
        a net with a shorter own `dt`, ``pandapipes.set_user_pf_options(net, dt=...)``, is solved in sub-steps),
        False for a steady state at every step. None (default) follows the nets: transient when one of them has
        ``transient=True`` in its user pipeflow options.
    :type transient: bool, default: None
    :param kwargs: additional keyword arguments handed to each run function (`dt` is only needed with
        ``step_pipeflow=False``)
    """
    if period_index is None:
        if len(energy_system.period) != 1:
            raise ValueError(f"The energy system has {len(energy_system.period)} periods: "
                             "give the period_index of the one to run.")
        period_index = energy_system.period.index[0]
    start = energy_system.period.at[period_index, 'start']
    end = energy_system.period.at[period_index, 'end']
    resol = int(energy_system.period.at[period_index, 'resolution_s'])
    tz = energy_system.period.at[period_index, 'timezone']
    dur = pd.date_range(start, end, freq='%ss' % resol, tz=tz)

    kwargs.update(_transient_options(energy_system, resol, transient, kwargs))

    ts_variables = init_time_series(energy_system, dur, continue_on_divergence, verbose)

    for net_name, net in energy_system['nets'].items():
        if step_pipeflow and isinstance(net, pandapipesNet):
            ts_variables['nets'][net_name]['run'] = StepPipeflow(step_s=resol)
            if net.get('converged', False):
                ts_variables['nets'][net_name]['initial_run'] = False
        control_diagnostic(net)
    # for pros_name in energy_system['prosumer'].keys():
    #    control_diagnostic_pandaprosumer(energy_system['prosumer'][pros_name], start, end, resol)
    time_series_initialization(ts_variables['controller_order'])
    run_loop(energy_system, ts_variables, output_writer_fct=_call_output_writer, run_control_fct=run_control, **kwargs)
    time_series_finalization(ts_variables['controller_order'])


def init_time_series(energy_system, time_steps, continue_on_divergence=False, verbose=True, **kwargs):
    """
    Initializes the time series calculation.
    Besides it creates the dict ts_variables, which includes necessary variables for the time series / control loop.

    :param multinet: multinet with multinet controllers, net distinct controllers and several pandapipes/pandapower nets
    :type multinet: pandapipes.Multinet
    :param time_steps: the number of times a time series calculation shall be conducted
    :type time_steps: sequence of array_like
    :param continue_on_divergence: What to do if loadflow/pipeflow is not converging, fires control_repair
    :type continue_on_divergence: bool, default: False
    :param verbose: prints progess bar or logger debug messages
    :type verbose: bool, default: True
    :param kwargs: additional keyword arguments handed to each run function
    :type kwargs: dict
    :return: ts_variables which contains all relevant information and boundaries required for time series and
    control analyses
    :rtype: dict
    """
    run = kwargs.get('run', None)

    ts_variables = prepare_run_ctrl(energy_system, None, **kwargs)

    for net_name in energy_system['nets'].keys():
        net = energy_system['nets'][net_name]
        if isinstance(net, pandapowerNet):
            init_output_writer_pp(net, time_steps, **kwargs)
        elif isinstance(net, pandapipesNet):
            init_output_writer_pps(net, time_steps, **kwargs)
        else:
            raise ValueError('Some of the given nets are neither pandapipes nor pandapower nets')
        recycle_options = None
        if hasattr(run, "__name__") and run.__name__ == "runpp":
            # use faster runpp options if possible
            recycle_options = get_recycle_settings(net, **kwargs)
        ts_variables['nets'][net_name]['run'] = run[net_name] if run is not None else ts_variables['nets'][net_name][
            'run']
        ts_variables['nets'][net_name]['recycle_options'] = recycle_options
        init_output_writer(net, time_steps)

    # time steps to be calculated (list or range)
    ts_variables["time_steps"] = time_steps
    # If True, a diverged run is ignored and the next step is calculated
    ts_variables["continue_on_divergence"] = continue_on_divergence
    # print settings
    ts_variables["verbose"] = verbose

    if logger.level != 10 and verbose:
        # simple progress bar
        ts_variables['progress_bar'] = tqdm.tqdm(total=len(time_steps))

    return ts_variables
