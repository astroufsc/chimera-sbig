# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>

# CTYPES wrapper for SBIGUDrv library
# SBIGUDrv library documentation can be found at:
# http://archive.sbig.com/pdffiles/SBIGUDrv.pdf

import ctypes
import logging
import sys
from ctypes import POINTER, Structure, byref, c_char, c_ushort

from chimera.core.exceptions import ChimeraException
from chimera.interfaces.camera import ReadoutMode

from chimera_sbig.instruments import sbig_constants, sbig_structures

log = logging.getLogger(__name__)


class GetErrorStringResults(Structure):
    _fields_ = [("errorString", c_char * 64)]


class GetErrorStringParams(Structure):
    _fields_ = [("errorNo", ctypes.c_int)]


class SBIGException(ChimeraException):
    def __init__(self, code, msg=""):
        ChimeraException.__init__(self, msg)
        self.code = code
        self.msg = msg

    def __str__(self):
        return f"{self.msg} ({self.code})"


class SBIGReadoutMode(ReadoutMode):
    def __init__(self, mode):
        self.mode = mode.mode
        # gain and pixel sizes are BCD encoded (e.g. 0x0230 == 2.30)
        self.gain = float(hex(mode.gain).split("x")[1]) / 100.0
        self.width = mode.width
        self.height = mode.height

        self.pixel_width = float(hex(mode.pixel_width).split("x")[1]) / 100.0
        self.pixel_height = float(hex(mode.pixel_height).split("x")[1]) / 100.0


class SBIGDrv:
    # Constants
    lpt1 = sbig_constants.SBIG_DEVICE_TYPE.DEV_LPT1
    lpt2 = sbig_constants.SBIG_DEVICE_TYPE.DEV_LPT2
    lpt3 = sbig_constants.SBIG_DEVICE_TYPE.DEV_LPT3
    usb = sbig_constants.SBIG_DEVICE_TYPE.DEV_USB
    usb1 = sbig_constants.SBIG_DEVICE_TYPE.DEV_USB1
    usb2 = sbig_constants.SBIG_DEVICE_TYPE.DEV_USB2
    usb3 = sbig_constants.SBIG_DEVICE_TYPE.DEV_USB3
    usb4 = sbig_constants.SBIG_DEVICE_TYPE.DEV_USB4

    imaging = sbig_constants.CCD_REQUEST.CCD_IMAGING
    tracking = sbig_constants.CCD_REQUEST.CCD_TRACKING

    open_shutter = sbig_constants.SHUTTER_COMMAND.SC_OPEN_SHUTTER
    close_shutter = sbig_constants.SHUTTER_COMMAND.SC_CLOSE_SHUTTER
    leave_shutter = sbig_constants.SHUTTER_COMMAND.SC_LEAVE_SHUTTER

    readout_modes = {imaging: {}, tracking: {}}

    camera_names = {}

    filters = {
        1: sbig_constants.CFW_POSITION.CFWP_1,
        2: sbig_constants.CFW_POSITION.CFWP_2,
        3: sbig_constants.CFW_POSITION.CFWP_3,
        4: sbig_constants.CFW_POSITION.CFWP_4,
        5: sbig_constants.CFW_POSITION.CFWP_5,
    }

    # From sbig_constants.CFW_POSITION
    filter_wheel_names = [
        "CFWP_UNKNOWN",
        "CFWP_1",
        "CFWP_2",
        "CFWP_3",
        "CFWP_4",
        "CFWP_5",
        "CFWP_6",
        "CFWP_7",
        "CFWP_8",
        "CFWP_9",
        "CFWP_10",
    ]

    filter_model = "unknown"
    ccd_model = "unknown"

    # private
    _img_idle = 0x0
    _img_in_progress = 0x2
    _img_complete = 0x3
    _trk_idle = 0x0
    _trk_in_progress = 0x8
    _trk_complete = 0xC

    def __init__(self):
        # The SBIGUDrv shared library is loaded lazily on open_driver() so
        # that this class can be instantiated on machines without the SDK.
        self._driver = None

    def _load_library(self):
        try:
            if sys.platform.startswith("linux"):
                return ctypes.CDLL("libsbigudrv.so")
            elif sys.platform.startswith("darwin"):
                return ctypes.CDLL("libsbigudrv.dylib")
            elif sys.platform.startswith("win"):
                import platform

                bits, linkage = platform.architecture()
                if bits.startswith("32"):
                    return ctypes.windll.LoadLibrary("sbigudrv.dll")
                else:
                    raise SBIGException(
                        -999, "Invalid Python distribution. Should be 32bits."
                    )
            else:
                raise SBIGException(-999, f"Platform not supported: {sys.platform}")
        except OSError as e:
            raise SBIGException(
                -999, f"SBIG Universal Driver library (libsbigudrv) not found: {e}"
            ) from e

    def open_driver(self):
        """
        Opens SBIG driver. Library command: CC_OPEN_DRIVER.
        See driver doc page 7.
        :return:
        """

        if self._driver is None:
            self._driver = self._load_library()

        try:
            return self._cmd(sbig_constants.PAR_COMMAND.CC_OPEN_DRIVER, None, None)

        except SBIGException as e:
            if e.code == sbig_constants.PAR_ERROR.CE_DRIVER_NOT_CLOSED:
                #   driver already open (are you trying to use the tracking ccd?)
                return True
            else:
                raise

    def close_driver(self):
        """
        Closes SBIG driver. Library command: CC_CLOSE_DRIVER.
        See driver doc page 7.
        :return:
        """

        cdp = None

        cdr = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(cdp),
            POINTER(cdr),
        ]

        try:
            ret = self._driver.SBIGUnivDrvCommand(
                sbig_constants.PAR_COMMAND.CC_CLOSE_DRIVER, None, None
            )

            if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
                return True
            else:
                raise self._error(ret)

        except SBIGException as e:
            if e.code == sbig_constants.PAR_ERROR.CE_DRIVER_NOT_OPEN:
                # driver not open, so there is no point in raising an exception.
                return True
            else:
                raise

    def open_device(self, device):
        """
        Opens SBIG camera device. Library command: CC_OPEN_DEVICE.
        See driver doc page 7.
        :param device: TODO: docme
        :return:
        """
        # FIXME: USB and ETHERNET?

        odp = sbig_structures.OpenDeviceParams

        odr = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(odp),
            POINTER(odr),
        ]

        try:
            odp = odp(deviceType=sbig_constants.SBIG_DEVICE_TYPE.DEV_USB)

            ret = self._driver.SBIGUnivDrvCommand(
                sbig_constants.PAR_COMMAND.CC_OPEN_DEVICE, byref(odp), None
            )

            if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
                return True
            else:
                raise self._error(ret)

        except SBIGException as e:
            if e.code == sbig_constants.PAR_ERROR.CE_DEVICE_NOT_CLOSED:
                # device already open (are you trying to use the tracking ccd?)
                return True
            else:
                raise

    def close_device(self):
        """
        Closes SBIG camera device. Library command: CC_CLOSE_DEVICE.
        See driver doc page 7.
        :return:
        """

        cdp = None

        cdr = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(cdp),
            POINTER(cdr),
        ]

        try:
            ret = self._driver.SBIGUnivDrvCommand(
                sbig_constants.PAR_COMMAND.CC_CLOSE_DEVICE, None, None
            )

            if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
                return True
            else:
                raise self._error(ret)

        except SBIGException as e:
            if e.code == sbig_constants.PAR_ERROR.CE_DEVICE_NOT_OPEN:
                # device not open, so there is no point in raising an exception.
                return True
            else:
                raise

    def establish_link(self):
        """
        Establishes a communications link with the camera.
        Library command: CC_ESTABLISH_LINK.
        See driver doc page 26.
        :return:
        """

        elp = sbig_structures.EstablishLinkParams
        elr = sbig_structures.EstablishLinkResults

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(elp),
            POINTER(elr),
        ]

        elp = elp(sbigUseOnly=0)
        elr = elr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_ESTABLISH_LINK, byref(elp), byref(elr)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            self.query_ccd_info()
            return True
        else:
            raise self._error(ret)

    def is_linked(self):
        """
        Returns True if camera link is up. Otherwise, returns False.
        Library command: CC_GET_LINK_STATUS.
        See driver doc page 32.
        :return:
        """
        # # FIXME: ask SBIG to get a better CC_GET_LINK_STATUS.. this one it too bogus

        glsp = None

        glsr = sbig_structures.GetLinkStatusResults

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(glsp),
            POINTER(glsr),
        ]

        glsr = glsr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_GET_LINK_STATUS, None, byref(glsr)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return bool(glsr.linkEstablished)
        else:
            raise self._error(ret)

    def start_exposure(self, ccd, exp_time, shutter):
        """
        Start camera exposure. Library command: CC_START_EXPOSURE2
        See driver doc page 9.
        :param ccd:
        :param exp_time: exposure time in hundredths of a second
        :param shutter:
        :return:
        """

        # No binning by default.
        readout_mode = self.readout_modes[self.imaging][
            sbig_constants.READOUT_BINNING_MODE.RM_1X1
        ]

        window = readout_mode.get_window()

        sep = sbig_structures.StartExposureParams2

        ser = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(sep),
            POINTER(ser),
        ]

        sep = sep(
            ccd=ccd,
            abgState=0,
            exposureTime=exp_time,
            openShutter=shutter,
            readoutMode=readout_mode.mode,
            top=window[0],
            left=window[1],
            width=window[2],
            height=window[3],
        )

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_START_EXPOSURE2, byref(sep), None
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return True
        else:
            raise self._error(ret)

    def end_exposure(self, ccd):
        """
        End Exposure command is used after the integration is complete to
        prepare the CCD for readout or to terminate an exposure prematurely.
        Library command: CC_END_EXPOSURE
        See driver doc page 12.
        :param ccd:
        :return:
        """

        eep = sbig_structures.EndExposureParams

        eer = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(eep),
            POINTER(eer),
        ]

        eep = eep(ccd=ccd)

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_END_EXPOSURE, byref(eep), None
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return True
        else:
            raise self._error(ret)

    def exposing(self, ccd):
        """
        Returns True if ccd is exposing.
        Library command: CC_QUERY_COMMAND_STATUS
        :param ccd:
        :return:
        """

        if ccd == self.imaging:
            return (
                self._status(sbig_constants.PAR_COMMAND.CC_START_EXPOSURE)
                & self._img_complete
            ) == self._img_in_progress

        if ccd == self.tracking:
            return (
                self._status(sbig_constants.PAR_COMMAND.CC_START_EXPOSURE)
                & self._trk_complete
            ) == self._trk_in_progress

    def start_readout(self, ccd, mode=0, window=None):
        """
        Inform the camera that we will readout it. It is optional, but
        recommended to increase the readout speed.
        Library command: CC_START_READOUT
        See driver doc page 12.
        :param ccd:
        :param mode:
        :param window:
        :return:
        """
        if mode not in self.readout_modes[ccd].keys():
            raise ValueError("Invalid readout mode")

        # # geometry checking
        readout_mode = self.readout_modes[ccd][mode]

        window = (window or []) or readout_mode.get_window()

        if window[0] < 0 or window[0] > readout_mode.height:
            raise ValueError("Invalid window top point")

        if window[1] < 0 or window[1] > readout_mode.width:
            raise ValueError("Invalid window left point")

        if window[2] < 0 or window[2] > readout_mode.width:
            raise ValueError("Invalid window width")

        if window[3] < 0 or window[3] > readout_mode.height:
            raise ValueError("Invalid window height")

        srp = sbig_structures.StartReadoutParams
        srr = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(srp),
            POINTER(srr),
        ]

        srp = srp(
            ccd=ccd,
            readoutMode=mode,
            top=window[0],
            left=window[1],
            width=window[2],
            height=window[3],
        )

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_START_READOUT, byref(srp), None
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return True
        else:
            raise self._error(ret)

    def end_readout(self, ccd):
        """
        Called after readout process to prepare the camera to the idle state.
        Library command: CC_END_READOUT
        See driver doc page 15.
        :param ccd:
        :return:
        """

        erp = sbig_structures.EndReadoutParams
        err = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(erp),
            POINTER(err),
        ]

        erp = erp(ccd=ccd)

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_END_READOUT, byref(erp), None
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return True
        else:
            raise self._error(ret)

    def readout_line(self, ccd, mode=0, line=None):
        """
        Reads out a CCD line. Library command: CC_READOUT_LINE
        See driver doc page 13.
        :param ccd:
        :param mode:
        :param line:
        :return:
        """

        if mode not in self.readout_modes[ccd].keys():
            raise ValueError("Invalid readout mode")

        # # geometry check
        readout_mode = self.readout_modes[ccd][mode]

        line = line or readout_mode.get_line()

        if line[0] < 0 or line[0] > readout_mode.width:
            raise ValueError("Invalid pixel start")

        if line[1] < 0 or line[1] > readout_mode.width:
            raise ValueError("Invalid pixel length")

        rolp = sbig_structures.ReadoutLineParams
        rolr = c_ushort * line[1]

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(rolp),
            POINTER(rolr),
        ]

        rolp = rolp(ccd=ccd, readoutMode=mode, pixelStart=line[0], pixelLength=line[1])
        rolr = rolr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_READOUT_LINE, byref(rolp), byref(rolr)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return rolr
        else:
            raise self._error(ret)

    # query and info functions

    def query_usb(self):
        """
        See driver doc page 35.
        :return:
        """

        cams = []

        qusbp = None

        qusbr = sbig_structures.QueryUSBResults

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(qusbp),
            POINTER(qusbr),
        ]

        qusbr = qusbr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_QUERY_USB, None, byref(qusbr)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            for camera in qusbr.QUERY_USB_INFO:
                if camera.cameraFound:
                    cams.append(camera.name.decode(errors="replace"))

            return cams
        else:
            raise self._error(ret)

    def query_driver_info(self):
        """
        The Get Driver Info command is used to determine the version and
        capabilities of the DLL/Driver. Library command: CC_GET_DRIVER_INFO
        See driver doc page 8.
        :return: (version, name, max_request)
        """

        gdip = sbig_structures.GetDriverInfoParams

        gdir = sbig_structures.GetDriverInfoResults0

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(gdip),
            POINTER(gdir),
        ]

        gdip = gdip(request=sbig_constants.DRIVER_REQUEST.DRIVER_STD)
        gdir = gdir()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_GET_DRIVER_INFO, byref(gdip), byref(gdir)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return gdir.version, gdir.name.decode(errors="replace"), gdir.maxRequest
        else:
            raise self._error(ret)

    def query_ccd_info_img(self):
        gcip = sbig_structures.GetCCDInfoParams
        info_img = sbig_structures.GetCCDInfoResults0

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(gcip),
            POINTER(info_img),
        ]

        gcip = gcip(request=sbig_constants.CCD_INFO_REQUEST.CCD_INFO_IMAGING)
        info_img = info_img()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_GET_CCD_INFO, byref(gcip), byref(info_img)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return info_img
        else:
            raise self._error(ret)

    def query_ccd_info_trk(self):
        gcip = sbig_structures.GetCCDInfoParams
        info_trk = sbig_structures.GetCCDInfoResults0

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(gcip),
            POINTER(info_trk),
        ]

        gcip = gcip(request=sbig_constants.CCD_INFO_REQUEST.CCD_INFO_TRACKING)
        info_trk = info_trk()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_GET_CCD_INFO, byref(gcip), byref(info_trk)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return info_trk
        else:
            raise self._error(ret)

    def query_ccd_info(self):
        """
        Updates CCD info for imaging and (if exists) tracking CCD.
        Library command: CCD_INFO_IMAGING
        See driver doc page 26.
        :return:
        """

        info_img = self.query_ccd_info_img()
        info_trk = self.query_ccd_info_trk()

        self.camera_names[self.imaging] = info_img.name.decode(errors="replace")
        self.camera_names[self.tracking] = info_trk.name.decode(errors="replace")

        # # imaging ccd readout modes
        for i in range(info_img.readoutModes):
            mode = info_img.readoutInfo[i]
            self.readout_modes[self.imaging][mode.mode] = SBIGReadoutMode(mode)

        for i in range(info_trk.readoutModes):
            mode = info_trk.readoutInfo[i]
            self.readout_modes[self.tracking][mode.mode] = SBIGReadoutMode(mode)

        return True

    # temperature
    def set_temperature(self, regulation, setpoint, autofreeze=True):
        """
        Sets the temperature regulation ON/OFF and its setpoint.
        Library command: CC_SET_TEMPERATURE_REGULATION2
        See driver doc page 18.
        :param regulation:
        :param setpoint:
        :param autofreeze:
        :return:
        """

        if regulation is True:
            temp_regulation = sbig_constants.TEMPERATURE_REGULATION.REGULATION_ON
        else:
            temp_regulation = sbig_constants.TEMPERATURE_REGULATION.REGULATION_OFF

        strp = sbig_structures.SetTemperatureRegulationParams2

        strr = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(strp),
            POINTER(strr),
        ]

        strp = strp(regulation=temp_regulation, ccdSetpoint=setpoint)

        # First call must set temperature parameters
        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_SET_TEMPERATURE_REGULATION2,
            byref(strp),
            None,
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR and autofreeze is False:
            return True
        elif ret == sbig_constants.PAR_ERROR.CE_NO_ERROR and autofreeze is True:
            strp = sbig_structures.SetTemperatureRegulationParams2

            strr = None

            self._driver.SBIGUnivDrvCommand.argtypes = [
                c_ushort,
                POINTER(strp),
                POINTER(strr),
            ]

            strp = strp(
                regulation=sbig_constants.TEMPERATURE_REGULATION.REGULATION_ENABLE_AUTOFREEZE
            )

            # Second call sets the Freezing
            ret = self._driver.SBIGUnivDrvCommand(
                sbig_constants.PAR_COMMAND.CC_SET_TEMPERATURE_REGULATION2,
                byref(strp),
                None,
            )

            if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
                return True
            else:
                raise self._error(ret)

        else:
            raise self._error(ret)

    def get_temperature(self, ccd=True):
        """
        Returns a tuple with (is cooling enabled, current cooling power
        (0-100), setpoint temperature, current ccd temperature).
        Library command: TEMP_STATUS_ADVANCED2
        See driver doc page 19.
        :param ccd:
        :return:
        """
        # # USB based cameras have only one thermistor on the top of the CCD
        # # Ambient thermistor value will be always 25.0 oC
        #
        # # ccdSetpoint value will be always equal to ambient thermistor
        # # when regulation not enabled (not documented)

        qsp = sbig_structures.QueryTemperatureStatusParams
        qtsr = sbig_structures.QueryTemperatureStatusResults2

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(qsp),
            POINTER(qtsr),
        ]

        qsp = qsp(
            request=sbig_constants.QUERY_TEMP_STATUS_REQUEST.TEMP_STATUS_ADVANCED2
        )

        qtsr = qtsr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_QUERY_TEMPERATURE_STATUS,
            byref(qsp),
            byref(qtsr),
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return (
                qtsr.coolingEnabled,
                (qtsr.fanPower / 255.0) * 100.0,
                qtsr.ccdSetpoint,
                qtsr.imagingCCDTemperature,
            )
        else:
            raise self._error(ret)

    def start_fan(self):
        """
        Starts Fan. Library command: MiscellaneousControl
        See driver doc page 30.
        :return:
        """

        mcp = sbig_structures.MiscellaneousControlParams

        mcr = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(mcp),
            POINTER(mcr),
        ]

        mcp = mcp(fanEnable=True)

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_MISCELLANEOUS_CONTROL, byref(mcp), None
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return True
        else:
            raise self._error(ret)

    def stop_fan(self):
        """
        Stops Fan. Library command: MiscellaneousControl
        See driver doc page 30.
        :return:
        """
        mcp = sbig_structures.MiscellaneousControlParams

        mcr = None

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(mcp),
            POINTER(mcr),
        ]

        mcp = mcp(fanEnable=False)

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_MISCELLANEOUS_CONTROL, byref(mcp), None
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return True
        else:
            raise self._error(ret)

    def is_fanning(self):
        """
        Returns True if fan is ON and False otherwise.
        Library command: CC_QUERY_TEMPERATURE_STATUS
        See driver doc page 19.
        :return:
        """

        qsp = sbig_structures.QueryTemperatureStatusParams
        qtsr = sbig_structures.QueryTemperatureStatusResults2

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(qsp),
            POINTER(qtsr),
        ]

        qsp = qsp(
            request=sbig_constants.QUERY_TEMP_STATUS_REQUEST.TEMP_STATUS_ADVANCED2
        )

        qtsr = qtsr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_QUERY_TEMPERATURE_STATUS,
            byref(qsp),
            byref(qtsr),
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return qtsr.fanEnabled == 1
        else:
            raise self._error(ret)

    def get_filter_info(self):
        """
        Returns Filter Wheel info. Library command: CFWC_GET_INFO
        See driver doc page 23.
        :return: Firmware version, number of filters
        """
        cfwp = sbig_structures.CFWParams
        cfwr = sbig_structures.CFWResults

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(cfwp),
            POINTER(cfwr),
        ]

        cfwp = cfwp(
            cfwModel=sbig_constants.CFW_MODEL_SELECT.CFWSEL_CFW8,
            cfwCommand=sbig_constants.CFW_COMMAND.CFWC_GET_INFO,
            cfwParam1=sbig_constants.CFW_GETINFO_SELECT.CFWG_FIRMWARE_VERSION,
        )

        cfwr = cfwr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_CFW, byref(cfwp), byref(cfwr)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return cfwr.cfwResult1, cfwr.cfwResult2
        else:
            raise self._error(ret)

    # filter wheel
    def get_filter_position(self):
        """
        Returns the actual Filter Wheel position. Library command: CFWC_QUERY
        See driver doc page 22.
        :return:
        """
        cfwp = sbig_structures.CFWParams
        cfwr = sbig_structures.CFWResults

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(cfwp),
            POINTER(cfwr),
        ]

        cfwp = cfwp(
            cfwModel=sbig_constants.CFW_MODEL_SELECT.CFWSEL_CFW8,
            cfwCommand=sbig_constants.CFW_COMMAND.CFWC_QUERY,
        )

        cfwr = cfwr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_CFW, byref(cfwp), byref(cfwr)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return cfwr.cfwPosition
        else:
            raise self._error(ret)

    def set_filter_position(self, position):
        """
        Moves the filter wheel. Library command: CFWC_GOTO
        See driver doc page 23.
        :param position:
        :return:
        """

        cfwp = sbig_structures.CFWParams
        cfwr = sbig_structures.CFWResults

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(cfwp),
            POINTER(cfwr),
        ]

        cfwp = cfwp(
            cfwModel=sbig_constants.CFW_MODEL_SELECT.CFWSEL_CFW8,
            cfwCommand=sbig_constants.CFW_COMMAND.CFWC_GOTO,
            cfwParam1=position,
            inPtr=None,
            inLength=0,
            outPtr=None,
        )

        cfwr = cfwr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_CFW, byref(cfwp), byref(cfwr)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return True
        else:
            raise self._error(ret)

    def get_filter_status(self):
        """
        Get the filter wheel status. Library command: CC_CFW
        See driver doc page 22.
        :return:
        """

        cfwp = sbig_structures.CFWParams
        cfwr = sbig_structures.CFWResults

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(cfwp),
            POINTER(cfwr),
        ]

        cfwp = cfwp(
            cfwModel=sbig_constants.CFW_MODEL_SELECT.CFWSEL_CFW8,
            cfwCommand=sbig_constants.CFW_COMMAND.CFWC_QUERY,
        )

        cfwr = cfwr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_CFW, byref(cfwp), byref(cfwr)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return cfwr.cfwStatus
        else:
            raise self._error(ret)

    def get_filter_config_string(self):
        firmware_version, number_filters = self.get_filter_info()

        return " ".join(self.filter_wheel_names[1 : number_filters + 1])

    def _cmd(self, ccc, cin, cout):
        if cin is not None:
            cin = cin()
            cin = byref(cin)
        if cout is not None:
            cout = cout()
            cout = byref(cout)

        err = self._driver.SBIGUnivDrvCommand(ccc, cin, cout)

        if err == 0:
            return True

        if (
            ccc == sbig_constants.PAR_COMMAND.CC_OPEN_DRIVER
            and err == sbig_constants.PAR_ERROR.CE_DRIVER_NOT_CLOSED
        ):
            log.info("Driver already open")
            return True
        elif (
            ccc == sbig_constants.PAR_COMMAND.CC_OPEN_DEVICE
            and err == sbig_constants.PAR_ERROR.CE_DEVICE_NOT_CLOSED
        ):
            log.info("Device already open")
            return True
        elif err:
            cin = GetErrorStringParams
            cout = GetErrorStringResults
            self._driver.SBIGUnivDrvCommand.argtypes = [
                c_ushort,
                POINTER(cin),
                POINTER(cout),
            ]
            cin = cin(errorNo=err)
            cout = cout()
            ret = self._driver.SBIGUnivDrvCommand(
                sbig_constants.PAR_COMMAND.CC_GET_ERROR_STRING, byref(cin), byref(cout)
            )
            return ret, cout.errorString.decode(errors="replace")

    def _error(self, error_no):
        gesp = sbig_structures.GetErrorStringParams
        gesr = sbig_structures.GetErrorStringResults

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(gesp),
            POINTER(gesr),
        ]

        gesp = gesp(errorNo=error_no)
        gesr = gesr()

        self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_GET_ERROR_STRING, byref(gesp), byref(gesr)
        )

        raise SBIGException(error_no, gesr.errorString.decode(errors="replace"))

    def _status(self, cmd):
        qcsp = sbig_structures.QueryCommandStatusParams
        qcsr = sbig_structures.QueryCommandStatusResults

        self._driver.SBIGUnivDrvCommand.argtypes = [
            c_ushort,
            POINTER(qcsp),
            POINTER(qcsr),
        ]

        qcsp = qcsp(command=cmd)
        qcsr = qcsr()

        ret = self._driver.SBIGUnivDrvCommand(
            sbig_constants.PAR_COMMAND.CC_QUERY_COMMAND_STATUS, byref(qcsp), byref(qcsr)
        )

        if ret == sbig_constants.PAR_ERROR.CE_NO_ERROR:
            return qcsr.status
        else:
            raise self._error(ret)
