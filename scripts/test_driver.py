#!/usr/bin/env python
# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: 2015-present Rodrigo Souza <rsouza01@gmail.com>

# Manual smoke test for the SBIGDrv ctypes wrapper.
# Requires the SBIGUDrv library and a connected SBIG USB camera.

import os
import time

import numpy as np
from astropy.io import fits

from chimera_sbig.instruments import sbig_constants, sbigdrv

test_exposure = False

if __name__ == "__main__":
    sbig = sbigdrv.SBIGDrv()

    try:
        print("=> Testing sbigdrv...")

        print(f" open_driver = {sbig.open_driver()}")

        # print(f"query_usb => {sbig.query_usb()}")

        print(f" open_device = {sbig.open_device(1)}")

        print(
            "query_driver_info = (version, name, max_request) -> "
            f"{tuple(sbig.query_driver_info())}"
        )

        print(f" establish_link = {sbig.establish_link()}")

        print(f" is_linked = {sbig.is_linked()}")

        # (cooling enabled, cooling power, ccd setpoint, ccd temperature)
        # print(f"get_temperature = {sbig.get_temperature()}")

        # print(f"start_fan = {sbig.start_fan()}")
        # print(f"is_fanning = {sbig.is_fanning()}")
        # print(f"stop_fan = {sbig.stop_fan()}")

        # print(
        #     "set_temperature = "
        #     f"{sbig.set_temperature(regulation=True, setpoint=-15, autofreeze=False)}"
        # )

        print(f" query_ccd_info = {sbig.query_ccd_info()}")

        print(f" get_filter_info = {sbig.get_filter_info()}")

        print(f" camera_names = {sbig.camera_names[sbig.imaging]}")

        print(f" filter_config_string = {sbig.get_filter_config_string()}")

        print(f"get_filter_status = {sbig.get_filter_status()}")

        # print(f"get_filter_position = {sbig.get_filter_position()}")

        print(
            "set_filter_position = "
            f"{sbig.set_filter_position(sbig_constants.CFW_POSITION.CFWP_1)}"
        )

        # Starting observation...

        if test_exposure:
            print(
                " start_exposure = "
                f"{sbig.start_exposure(sbig.imaging, 60 * 100, sbig_constants.SHUTTER_COMMAND.SC_OPEN_SHUTTER)}"
            )

            for _ in range(10):
                print(f"   exposing => {sbig.exposing(sbig.imaging)}")
                time.sleep(1)

            time.sleep(60)

            print(f" end_exposure = {sbig.end_exposure(sbig.imaging)}")

            print(f"   exposing => {sbig.exposing(sbig.imaging)}")

            print(f" start_readout = {sbig.start_readout(sbig.imaging)}")

            readout_mode = sbig.readout_modes[sbig.imaging][
                sbig_constants.READOUT_BINNING_MODE.RM_1X1
            ]

            img = np.zeros((readout_mode.height, readout_mode.width))

            for i_line in range(readout_mode.height):
                # CCD number of lines is the height.
                img[i_line] = sbig.readout_line(sbig.imaging)

            try:
                os.unlink("test.fits")
            except OSError:
                pass

            fits.writeto("test.fits", img)

            print(f" end_readout = {sbig.end_readout(sbig.imaging)}")

            print(f"   exposing => {sbig.exposing(sbig.imaging)}")

        print(" All tests performed.")

    except sbigdrv.SBIGException as e:
        print(f"SBIGException: {e}")
    finally:
        print("=> Finally block.")
        print(f" close_device = {sbig.close_device()}")
        print(f" close_driver = {sbig.close_driver()}")
