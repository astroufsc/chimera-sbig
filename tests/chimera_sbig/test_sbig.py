# SPDX-FileCopyrightText: 2006-present Paulo Henrique Silva <ph.silva@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""SBIG camera + filter wheel in a real Manager, with the SBIGUDrv calls faked."""

import ctypes
import logging
import socket
import threading
import time
from types import SimpleNamespace

import pytest
from astropy.io import fits
from chimera.core.bus import Bus
from chimera.core.exceptions import ChimeraObjectException
from chimera.core.manager import Manager
from chimera.core.site import Site
from chimera.instruments.fakefocuser import FakeFocuser
from chimera.interfaces.camera import ReadoutMode

import chimera_sbig.instruments.sbig as sbig_module
from chimera_sbig.instruments import sbigdrv
from chimera_sbig.instruments.sbig import SBIG
from chimera_sbig.instruments.sbig_constants import CFW_STATUS
from chimera_sbig.instruments.sbigdrv import SBIGDrv

FILTERS = ["R", "G", "B", "RGB", "CLEAR"]


class FakeSBIGDrv(SBIGDrv):
    """SBIGDrv answering in memory: a 64x48 CCD and a CFW that records moves."""

    def __init__(self):
        super().__init__()
        self.readout_modes = {self.imaging: {}, self.tracking: {}}
        self.camera_names = {}
        self.moves = []
        self.exposures = []
        self.readouts = []
        self._polls = 0

    def open_driver(self):
        self._driver = object()
        return True

    def open_device(self, device):
        return True

    def establish_link(self):
        return True

    def query_ccd_info(self):
        for ccd in (self.imaging, self.tracking):
            for mode, binning in ((0, 1), (1, 2), (2, 3), (9, 9)):
                rm = ReadoutMode()
                rm.mode = mode
                rm.width, rm.height = 64 // binning, 48 // binning
                rm.pixel_width = rm.pixel_height = 9.0 * binning
                rm.gain = 2.3
                self.readout_modes[ccd][mode] = rm
            self.camera_names[ccd] = "Fake ST-7"
        return True

    def close_device(self):
        return True

    def close_driver(self):
        return True

    def set_temperature(self, regulation, setpoint, autofreeze=True):
        return True

    def get_temperature(self, ccd=True):
        return (1, 50.0, -10.0, -9.5)

    def start_fan(self):
        return True

    def stop_fan(self):
        return True

    def is_fanning(self):
        return True

    def set_filter_position(self, position):
        self.moves.append(int(position))
        return True

    def get_filter_status(self):
        return CFW_STATUS.CFWS_IDLE

    def start_exposure(self, ccd, exp_time, shutter):
        self.exposures.append((exp_time, int(shutter)))
        self._polls = 2
        return True

    def exposing(self, ccd):
        self._polls -= 1
        return self._polls > 0

    def end_exposure(self, ccd):
        return True

    def start_readout(self, ccd, mode=0, window=None):
        self.readouts.append((mode, tuple(window)))
        return True

    def readout_line(self, ccd, mode=0, line=None):
        return (ctypes.c_ushort * line[1])(*range(line[1]))

    def end_readout(self, ccd):
        return True


@pytest.fixture
def manager():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    bus = Bus(f"tcp://127.0.0.1:{port}")
    bus_thread = threading.Thread(target=bus.run_forever, daemon=True)
    bus_thread.start()
    assert bus._bus_started.wait(5)
    manager = Manager(bus, site=Site())
    yield manager
    manager.shutdown()
    bus.shutdown()
    bus_thread.join(timeout=10)


@pytest.fixture
def fake_sdk(monkeypatch):
    monkeypatch.setattr(sbig_module, "SBIGDrv", FakeSBIGDrv)


@pytest.fixture
def chimera_log(caplog):
    # chimera's logger does not propagate to the root logger caplog listens on
    logger = logging.getLogger("chimera")
    logger.addHandler(caplog.handler)
    yield caplog
    logger.removeHandler(caplog.handler)


def add_camera(manager, **config):
    proxy = manager.add_class(SBIG, "cam", config)
    return proxy, manager.resources.get("/SBIG/cam").instance


def add_focuser(manager):
    return manager.add_class(FakeFocuser, "focus")


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.05)
    return predicate()


def expose(camera, tmp_path):
    (url,) = camera.expose(
        exptime=0.5, binning="2x2", filename=str(tmp_path / "sbig-$DATE-$TIME.fits")
    )
    path = url.split(",")[0].removeprefix("file://")
    return fits.getheader(path), fits.getdata(path)


@pytest.mark.parametrize("config", [{}, {"filters": []}], ids=["no-key", "empty"])
def test_starts_without_a_wheel(fake_sdk, manager, tmp_path, config):
    camera, cam = add_camera(manager, **config)

    assert camera.get_filters() == []
    assert camera.get_filter() is None
    assert cam.drv.moves == []

    header, data = expose(camera, tmp_path)
    assert data.shape == (24, 32)
    assert header["CCDSUM"] == "2 2"
    assert "FILTER" not in header and "FWHEEL" not in header


def test_list_filters_go_to_their_slots(fake_sdk, manager):
    camera, cam = add_camera(manager, filters=FILTERS)
    events = []
    camera.filter_change += lambda new, old: events.append((new, old))

    # start-up selects slot 1
    assert cam.drv.moves == [1]
    assert camera.get_filter() == "R"

    for name in ["CLEAR", "G", "RGB", "B", "R"]:
        camera.set_filter(name)
        assert camera.get_filter() == name

    assert cam.drv.moves == [1, 5, 2, 4, 3, 1]
    # the bus does not keep event order
    expected = {("CLEAR", "R"), ("G", "CLEAR"), ("RGB", "G"), ("B", "RGB"), ("R", "B")}
    assert wait_for(lambda: expected <= set(events))


@pytest.mark.parametrize(
    "filters", ["R G B RGB CLEAR", {"R": 1, "B": 3}], ids=["string", "dict"]
)
def test_non_list_filters_fail_start(fake_sdk, manager, chimera_log, filters):
    with pytest.raises(ChimeraObjectException):
        add_camera(manager, filters=filters)

    assert "'filters' must be a list" in chimera_log.text


def test_set_filter_applies_focus_offsets(fake_sdk, manager):
    focuser = add_focuser(manager)
    start = focuser.get_position()
    camera, _ = add_camera(
        manager,
        filters=FILTERS,
        focuser="/FakeFocuser/focus",
        focus_offsets={"G": 100, "B": -50},
    )
    # the start-up move to R applies no offset
    assert focuser.get_position() == start

    camera.set_filter("G")
    assert focuser.get_position() == start + 100

    camera.set_filter("B")
    assert focuser.get_position() == start - 50

    camera.set_filter("CLEAR")
    assert focuser.get_position() == start


def test_start_up_move_skips_the_first_offset(fake_sdk, manager, chimera_log):
    focuser = add_focuser(manager)
    start = focuser.get_position()
    camera, _ = add_camera(
        manager,
        filters=FILTERS,
        focuser="/FakeFocuser/focus",
        focus_offsets={"R": 30, "G": 100},
    )
    assert focuser.get_position() == start
    assert "First filter R has a non-zero focus offset" in chimera_log.text

    # later moves are relative to the filter that is in
    camera.set_filter("G")
    assert focuser.get_position() == start + 70


def test_focus_offsets_for_unknown_filters_fail_start(fake_sdk, manager, chimera_log):
    with pytest.raises(ChimeraObjectException):
        add_camera(manager, filters=FILTERS, focus_offsets={"HALPHA": 20})

    assert "not on this wheel" in chimera_log.text


def test_unknown_filter_is_an_invalid_position(fake_sdk, manager):
    camera, cam = add_camera(manager, filters=[*FILTERS, "EXTRA"])

    with pytest.raises(Exception, match="InvalidFilterPositionException"):
        camera.set_filter("NOPE")
    # the driver maps slots 1-5 only
    with pytest.raises(Exception, match="InvalidFilterPositionException"):
        camera.set_filter("EXTRA")

    assert camera.get_filter() == "R"
    assert cam.drv.moves == [1]


def test_image_carries_the_filter(fake_sdk, manager, tmp_path):
    add_focuser(manager)
    camera, cam = add_camera(
        manager,
        filters=FILTERS,
        focuser="/FakeFocuser/focus",
        focus_offsets={"G": 100},
    )
    camera.set_filter("G")

    header, data = expose(camera, tmp_path)

    assert header["FILTER"] == "G"
    assert header["FWHEEL"] == "unknown"
    assert header["FOCUSOFF"] == 100
    assert header["CCDSUM"] == "2 2"
    assert header["CCD-TEMP"] == -9.5
    assert data.shape == (24, 32)
    assert cam.drv.exposures == [(50, 1)]
    assert cam.drv.readouts == [(1, (0, 0, 32, 24))]


def test_missing_sdk_fails_start_clearly(manager, chimera_log, monkeypatch):
    def no_library(name):
        raise OSError(f"{name}: cannot open shared object file")

    monkeypatch.setattr(sbigdrv, "ctypes", SimpleNamespace(CDLL=no_library))
    monkeypatch.setattr(sbigdrv, "sys", SimpleNamespace(platform="linux"))

    with pytest.raises(ChimeraObjectException):
        add_camera(manager, filters=FILTERS)

    assert "SBIG Universal Driver library (libsbigudrv) not found" in chimera_log.text


def test_stop_before_the_sdk_loads():
    camera = SBIG()
    camera.__stop__()
