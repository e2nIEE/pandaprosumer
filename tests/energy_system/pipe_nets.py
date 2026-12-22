"""Small pandapipes heating networks shared by the energy-system tests."""
import pandapipes


def line_net(length_km=0.5, n_consumers=1, transient=False):
    """
    A circulation pump (index 0) feeding ``n_consumers`` heat consumers (indices 0..n-1) of 300 kW each, every
    consumer on its own feed and return pipe of ``length_km``; solved in steady state at 10 kg/s in total.
    ``transient`` sets the user options of an hourly transient run (the initial solve stays steady).
    """
    net = pandapipes.create_empty_network(fluid="water", name="net_pipes")
    j0 = pandapipes.create_junction(net, pn_bar=6, tfluid_k=358.15)
    pairs = [tuple(pandapipes.create_junction(net, pn_bar=6, tfluid_k=358.15) for _ in range(2))
             for _ in range(n_consumers)]
    r0 = pandapipes.create_junction(net, pn_bar=6, tfluid_k=358.15)
    pandapipes.create_circ_pump_const_pressure(net, flow_junction=j0, return_junction=r0, p_flow_bar=6,
                                               plift_bar=1, t_flow_k=358.15, type="pt")
    for j1, r1 in pairs:
        for a, b in ((j0, j1), (r1, r0)):
            pandapipes.create_pipe_from_parameters(net, a, b, length_km=length_km, diameter_m=0.2, k_mm=0.01,
                                                   u_w_per_m2k=0.4, text_k=283.15)
        pandapipes.create_heat_consumer(net, j1, r1, qext_w=300e3, controlled_mdot_kg_per_s=10 / n_consumers)
    options = dict(transient=True, dt=3600) if transient else {}
    pandapipes.set_user_pf_options(net, mode="bidirectional", ambient_temperature=283.15, **options)
    pandapipes.pipeflow(net, transient=False)
    return net
