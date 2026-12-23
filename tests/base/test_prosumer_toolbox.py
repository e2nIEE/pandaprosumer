"""
Tests for the time series lookup of prosumer_toolbox.
"""

import numpy as np
import pandas as pd

from pandaprosumer.prosumer_toolbox import check_data_frame


def _time_series_table():
    return pd.DataFrame({'element': ['load', 'sgen', 'load', 'load'],
                         'element_index': [3, 3, 7, 1]},
                        index=[10, 11, 12, 13])


def test_check_data_frame_matches_element_and_index():
    """
    The rows of the requested element whose element index is assigned, with the position of that index in the
    assigned ones. A row of another element with the same index is not taken.
    """
    df_idx, as_idx = check_data_frame(_time_series_table(), 'element', 'element_index', 'load', np.array([7, 3, 5]))
    assert df_idx == [10, 12]
    assert as_idx.tolist() == [1, 0]


def test_check_data_frame_without_match():
    df_idx, as_idx = check_data_frame(_time_series_table(), 'element', 'element_index', 'pv', np.array([7]))
    assert df_idx == []
    assert as_idx.tolist() == []
