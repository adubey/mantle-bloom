#!/usr/bin/env python3
"""Extract December/June NOAA OISST climatology for #1107's SST experiment.

Usage (isolated environment with netCDF4):
    python bin/debug/issue1107_prepare_sst.py INPUT.nc OUTPUT.npz

NOAA OISST 1991–2020 monthly means are already seasonal; no model offset is added.
Data provided by NOAA PSL, Boulder, Colorado, USA, https://psl.noaa.gov/.
"""
import argparse

from netCDF4 import Dataset
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('output')
    args = parser.parse_args()
    with Dataset(args.source) as data:
        np.savez_compressed(args.output, latitude=data['lat'][:], longitude=data['lon'][:],
                            sst_c=data['sst'][[11, 5], :, :].filled(np.nan))


if __name__ == '__main__':
    main()
