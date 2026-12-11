# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: 2006-present Paulo Henrique Silva <ph.silva@gmail.com>

import datetime as dt
import time

import numpy as np
from chimera.core.exceptions import ChimeraException
from chimera.core.lock import lock
from chimera.instruments.camera import CameraBase
from chimera.instruments.filterwheel import FilterWheelBase
from chimera.interfaces.camera import CameraFeature, CameraStatus, Shutter
from chimera.interfaces.filterwheel import InvalidFilterPositionException

from chimera_sbig.instruments.sbigdrv import SBIGDrv, SBIGException


class SBIG(CameraBase, FilterWheelBase):
    # which CCD to use: IMAGING or TRACKING
    __config__ = {"ccd": "IMAGING"}

    def __init__(self):
        CameraBase.__init__(self)
        FilterWheelBase.__init__(self)

        self.drv = SBIGDrv()
        self.ccd = SBIGDrv.imaging
        self.dev = SBIGDrv.usb
        self["device"] = "USB"

        self.last_temp = 0
        self.last_filter = None

        self.last_frame_start_time = 0
        self.last_frame_temp = None
        self.last_frame_filename = ""

        self.supported_features = {
            CameraFeature.TEMPERATURE_CONTROL: True,
            CameraFeature.PROGRAMMABLE_GAIN: False,
            CameraFeature.PROGRAMMABLE_OVERSCAN: False,
            CameraFeature.PROGRAMMABLE_FAN: True,
            CameraFeature.PROGRAMMABLE_LEDS: True,
            CameraFeature.PROGRAMMABLE_BIAS_LEVEL: False,
        }

        self._adcs = {"12 bits": 0}

        self._binnings = {"1x1": 0, "2x2": 1, "3x3": 2, "9x9": 9}

        self._binning_factors = {"1x1": 1, "2x2": 2, "3x3": 3, "9x9": 9}

    def __start__(self):
        filters = self["filters"]
        # a string here would be split into single characters, one per slot
        if filters is not None and not isinstance(filters, list | tuple):
            raise ChimeraException(
                f"'filters' must be a list in slot order, e.g. [R, G, B]; "
                f"got {filters!r}."
            )

        FilterWheelBase.__start__(self)  # validates focus_offsets

        if str(self["ccd"]).upper() == "TRACKING":
            self.ccd = SBIGDrv.tracking
            self["ccd_model"] = "TRACKING"
        else:
            self.ccd = SBIGDrv.imaging
            self["ccd_model"] = "IMAGING"

        self.open(self.dev)

        self["camera_model"] = self.drv.camera_names[self.ccd]
        self["filter_wheel_model"] = self.drv.filter_model

        # cameras without a wheel configure no filters
        if self.get_filters():
            self._select_first_filter()

    def _select_first_filter(self):
        # position is tracked by hand; no offset, focuser start-up is filter-agnostic
        first = self.get_filters()[0]
        if self._focus_offsets.get(first, 0):
            self.log.warning(
                f"First filter {first} has a non-zero focus offset; it is not "
                f"applied at start-up, so list a 0-offset filter first."
            )
        self._set_filter(first)
        self.filter_change(first, None)

    def __stop__(self):
        CameraBase.__stop__(self)

        # nothing to switch off if the SDK never loaded
        if self.drv._driver is None:
            return

        try:
            self.stop_fan()
            self.stop_cooling()
            self.close()
        except SBIGException:
            pass

    @lock
    def open(self, device):
        self.drv.open_driver()
        self.drv.open_device(device)
        self.drv.establish_link()
        self.drv.query_ccd_info()
        return True

    @lock
    def close(self):
        try:
            self.drv.close_device()
            self.drv.close_driver()
        except SBIGException:
            pass

    @lock
    def start_cooling(self, temp_c):
        self.drv.set_temperature(True, temp_c)
        return True

    @lock
    def stop_cooling(self):
        self.drv.set_temperature(False, self.get_set_point())
        return True

    @lock
    def is_cooling(self):
        return bool(self.drv.get_temperature()[0])

    @lock
    def get_temperature(self):
        return self.drv.get_temperature()[-1]

    @lock
    def get_set_point(self):
        return self.drv.get_temperature()[-2]

    @lock
    def start_fan(self, rate=None):
        self.drv.start_fan()

    @lock
    def stop_fan(self):
        self.drv.stop_fan()

    def is_fanning(self):
        return self.drv.is_fanning()

    def get_filter(self):
        # SBIG support for this is very poor, we just keep track manually
        return self.last_filter

    def _set_filter(self, filter_name):
        # chimera counts filters from 0, the CFW from 1
        slot = self._get_filter_position(filter_name) + 1
        position = self.drv.filters.get(slot)

        if position is None:
            raise InvalidFilterPositionException(
                f"Filter {filter_name} is in slot {slot}; the driver supports "
                f"slots 1-{len(self.drv.filters)}."
            )

        self.drv.set_filter_position(position)

        while self.drv.get_filter_status() != 1:  # while not idle
            time.sleep(0.5)

        self.last_filter = filter_name

    def get_metadata(self, request):
        md = self.get_metadata_override(request)
        if md is not None:
            return md

        # this one object answers for both /Camera/0 and /FilterWheel/0
        md = CameraBase.get_metadata(self, request)
        # without a wheel, don't overwrite another wheel's FILTER card
        if self.get_filters():
            md += FilterWheelBase.get_metadata(self, request)
        return md

    def get_binnings(self):
        return self._binnings

    def get_adcs(self):
        return self._adcs

    def get_physical_size(self):
        return self.drv.readout_modes[self.ccd][0].get_size()

    def get_pixel_size(self):
        return self.drv.readout_modes[self.ccd][0].get_pixel_size()

    def get_overscan_size(self):
        return (0, 0)

    def get_readout_modes(self):
        return self.drv.readout_modes[self.ccd]

    def _expose(self, image_request):
        shutter_request = image_request["shutter"]

        if shutter_request == Shutter.OPEN:
            shutter = SBIGDrv.open_shutter
        elif shutter_request == Shutter.CLOSE:
            shutter = SBIGDrv.close_shutter
        elif shutter_request == Shutter.LEAVE_AS_IS:
            shutter = SBIGDrv.leave_shutter
        else:
            self.log.warning(
                f"Incorrect shutter option ({shutter_request}). Leaving shutter intact"
            )
            shutter = SBIGDrv.leave_shutter

        # ok, start it
        self.expose_begin(image_request)

        # exposure time is given to the driver in hundredths of a second
        self.drv.start_exposure(self.ccd, int(image_request["exptime"] * 100), shutter)

        # save time exposure started
        self.last_frame_start_time = dt.datetime.now(dt.UTC)
        self.last_frame_temp = self.get_temperature()

        status = CameraStatus.OK

        while self.drv.exposing(self.ccd):
            # [ABORT POINT]
            if self.abort.is_set():
                status = CameraStatus.ABORTED
                break
            # this sleep is EXTREMELY important: without it, Python would stuck
            # on this thread and abort will not work.
            time.sleep(0.01)

        # end exposure and fire events
        self.drv.end_exposure(self.ccd)
        self.expose_complete(image_request, status)

    def _readout(self, image_request):
        (mode, binning, top, left, width, height) = self._get_readout_mode_info(
            image_request["binning"], image_request["window"]
        )

        # readout
        img = np.zeros((height, width), np.int32)

        self.readout_begin(image_request)

        self.drv.start_readout(self.ccd, mode.mode, (top, left, width, height))

        for line in range(height):
            # [ABORT POINT]
            if self.abort.is_set():
                self._end_readout(None, CameraStatus.ABORTED)
                return None

            img[line] = self.drv.readout_line(self.ccd, mode.mode, (left, width))

        image = self._save_image(
            image_request,
            img,
            {
                "frame_temperature": self.last_frame_temp,
                "frame_start_time": self.last_frame_start_time,
                "binning_factor": self._binning_factors[binning],
            },
        )

        return self._end_readout(image, CameraStatus.OK)

    def _end_readout(self, image, status):
        self.drv.end_readout(self.ccd)
        self.readout_complete(image.url() if image is not None else None, status)
        return image
